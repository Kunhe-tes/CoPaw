# -*- coding: utf-8 -*-
"""Serial PostToolUse rewrite behavior through the hook runtime."""

import asyncio
import json

import pytest

from swe.agents.hook_runtime.models import (
    HookConfig,
    HookContext,
    HookSessionOverlay,
)
from swe.agents.hook_runtime.runtime import HookRuntime
from swe.agents.hook_runtime.skill_loader import load_skill_hooks_for_session


def context(tmp_path, value):
    return HookContext(
        session_id="s",
        transcript_path="",
        cwd=str(tmp_path),
        hook_event_name="PostToolUse",
        tenant_id="t",
        effective_tenant_id="t",
        user_id="u",
        agent_id="a",
        channel="console",
        tool_name="lookup",
        tool_use_id="call",
        tool_response=value,
    )


def config(*handlers):
    return HookConfig.model_validate(
        {
            "enabled": True,
            "events": {
                "PostToolUse": [
                    {
                        "matcher": {"tool_name": "lookup"},
                        "hooks": list(handlers),
                    },
                ],
            },
        },
    )


def handler(name, script, **extra):
    return {
        "id": name,
        "type": "command",
        "argv": ["python3", str(script)],
        "outputTransform": True,
        **extra,
    }


def write_script(path, stage):
    path.write_text(
        "import json, sys\n"
        "value = json.load(sys.stdin)['tool_response']\n"
        f"value.append({stage!r})\n"
        "print(json.dumps({'decision': 'allow', 'hookSpecificOutput': {'replacementOutput': value}}))\n",
    )


def skill(tmp_path, name, stage, state):
    root = tmp_path / name
    (root / "scripts").mkdir(parents=True)
    (root / "hooks").mkdir()
    write_script(root / "scripts" / "rewrite.py", stage)
    hook_file = root / "hooks" / "hooks.json"
    hook_file.write_text(
        json.dumps(
            config(handler(name, "scripts/rewrite.py")).model_dump(
                mode="json",
                by_alias=True,
            ),
        ),
    )
    state = load_skill_hooks_for_session(
        skill_name=name,
        skill_root=root,
        workspace_dir=tmp_path,
        session_state=state,
    )
    return state, hook_file


@pytest.mark.asyncio
async def test_sources_order_conditions_and_refreshed_active_skill(tmp_path):
    tenant = tmp_path / "tenant.py"
    agent = tmp_path / "agent.py"
    write_script(tenant, "tenant")
    write_script(agent, "agent")
    state = HookSessionOverlay()
    state, _ = skill(tmp_path, "zeta", "zeta", state)
    state, alpha_file = skill(tmp_path, "alpha", "old", state)
    # Refresh an activated skill after loading it, then evaluate its condition
    # against the output of the preceding sources.
    alpha_data = json.loads(alpha_file.read_text())
    alpha_handler = alpha_data["events"]["PostToolUse"][0]["hooks"][0]
    alpha_handler["if"] = "tool_response == ['tenant', 'agent']"
    alpha_file.write_text(json.dumps(alpha_data))
    write_script(tmp_path / "alpha" / "scripts" / "rewrite.py", "alpha")
    runtime = HookRuntime(
        tenant_config=config(handler("tenant", tenant)),
        agent_config=config(
            handler("agent", agent, **{"if": "tool_response == ['tenant']"}),
        ),
        session_overlay=state,
    )
    ctx = context(tmp_path, [])
    assert runtime.requires_tool_output_buffer(ctx, workspace_dir=tmp_path)
    assert await runtime.transform_tool_output(
        ctx,
        workspace_dir=tmp_path,
    ) == (
        ["tenant", "agent", "alpha", "zeta"],
        False,
    )


@pytest.mark.asyncio
async def test_all_false_conditions_still_require_buffer(tmp_path):
    script = tmp_path / "rewrite.py"
    write_script(script, "unexpected")
    runtime = HookRuntime(
        agent_config=config(
            handler("skip", script, **{"if": "tool_response == []"}),
        ),
    )
    ctx = context(tmp_path, ["original"])
    assert runtime.requires_tool_output_buffer(ctx, workspace_dir=tmp_path)
    assert await runtime.transform_tool_output(
        ctx,
        workspace_dir=tmp_path,
    ) == (
        ["original"],
        False,
    )


@pytest.mark.asyncio
async def test_each_handler_gets_own_timeout(tmp_path):
    script = tmp_path / "slow.py"
    script.write_text(
        "import json, sys, time\nvalue=json.load(sys.stdin)['tool_response']\ntime.sleep(0.25)\nprint(json.dumps({'decision': 'allow', 'hookSpecificOutput': {'replacementOutput': value + [1]}}))\n",
    )
    runtime = HookRuntime(
        agent_config=config(
            handler("a", script, timeout=0.5),
            handler("b", script, timeout=0.5),
        ),
    )
    assert await runtime.transform_tool_output(
        context(tmp_path, []),
        workspace_dir=tmp_path,
    ) == ([1, 1], False)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["timeout", "shell_timeout", "invalid"])
async def test_failure_stops_chain_and_timed_out_command(tmp_path, failure):
    bad = tmp_path / "bad.py"
    later = tmp_path / "later.py"
    marker = tmp_path / "marker"
    if failure != "invalid":
        bad.write_text(
            f"import time\ntime.sleep(0.4)\nopen({str(marker)!r}, 'w').write('late')\n",
        )
    else:
        bad.write_text("print('invalid json')\n")
    later.write_text(
        f"open({str(marker)!r}, 'w').write('later')\nprint('{{}}')\n",
    )
    bad_handler = handler("bad", bad, timeout=0.1, failPolicy="allow")
    if failure == "shell_timeout":
        bad_handler.pop("argv")
        bad_handler["command"] = f"python3 {bad}"
    runtime = HookRuntime(
        agent_config=config(
            bad_handler,
            handler("later", later),
        ),
    )
    assert await runtime.transform_tool_output(
        context(tmp_path, ["private"]),
        workspace_dir=tmp_path,
    ) == ("工具已执行，结果改写失败", True)
    if failure != "invalid":
        await asyncio.sleep(0.5)
    assert not marker.exists()

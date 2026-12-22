# -*- coding: utf-8 -*-

import sys
import types
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.modules.setdefault("segno", types.ModuleType("segno"))

from swe.config.config import (
    AgentProfileConfig,
    ChannelConfig,
    ConsoleConfig,
    ZhaohuConfig,
)
from swe.app.routers.config import (
    ChannelDistributionRequest,
    distribute_channel_config,
    get_channel,
    list_channels,
    list_channel_types,
    put_channel,
    put_channels,
)


@asynccontextmanager
async def _agent_config_update_scope(agent, agent_config):
    yield agent, agent_config


async def test_list_channels_materializes_console_when_channels_missing():
    request = Mock()
    agent_config = SimpleNamespace(channels=None)

    with (
        patch(
            "swe.app.agent_context.get_agent_and_config_for_request",
            return_value=(SimpleNamespace(), agent_config),
        ),
        patch(
            "swe.app.routers.config.get_available_channels",
            return_value=["console"],
        ),
    ):
        result = await list_channels(request)

    assert result["console"]["enabled"] is True
    assert result["console"]["isBuiltin"] is True
    assert result["console"]["_constraints"]["enabled"]["readOnly"] is True


async def test_list_channels_keeps_console_visible_when_env_filter_excludes_it():
    request = Mock()
    agent_config = SimpleNamespace(channels=None)

    with (
        patch(
            "swe.app.agent_context.get_agent_and_config_for_request",
            return_value=(SimpleNamespace(), agent_config),
        ),
        patch(
            "swe.app.routers.config.get_available_channels",
            return_value=["zhaohu"],
        ),
    ):
        result = await list_channels(request)

    assert set(result) == {"console", "zhaohu"}
    assert result["console"]["enabled"] is True


async def test_list_channels_masks_secret_fields_recursively():
    request = Mock()
    channel = SimpleNamespace(
        enabled=True,
        bot_prefix="",
        bot_token="bot-secret",
        http_proxy_auth="proxy-secret",
        clientSecret="camel-secret",
        card_template_key="template-id",
        robot_open_id="robot-id",
        nested={
            "client_secret": "client-secret",
            "credentials": {
                "accessToken": "nested-token",
                "expires_at": "tomorrow",
            },
            "label": "visible",
        },
        password="",
    )
    agent_config = SimpleNamespace(channels=SimpleNamespace(custom=channel))

    with (
        patch(
            "swe.app.agent_context.get_agent_and_config_for_request",
            return_value=(SimpleNamespace(), agent_config),
        ),
        patch(
            "swe.app.routers.config.get_available_channels",
            return_value=["custom"],
        ),
    ):
        result = await list_channels(request)

    assert result["custom"]["bot_token"] == "******"
    assert result["custom"]["http_proxy_auth"] == "******"
    assert result["custom"]["clientSecret"] == "******"
    assert result["custom"]["robot_open_id"] == "robot-id"
    assert result["custom"]["card_template_key"] == "template-id"
    assert result["custom"]["nested"] == {
        "client_secret": "******",
        "credentials": {
            "accessToken": "******",
            "expires_at": "tomorrow",
        },
        "label": "visible",
    }
    assert result["custom"]["password"] == ""


async def test_list_channel_types_keeps_console_visible_when_env_filter_excludes_it():
    with patch(
        "swe.app.routers.config.get_available_channels",
        return_value=["zhaohu"],
    ):
        result = await list_channel_types()

    assert result == ["console", "zhaohu"]


async def test_get_channel_returns_synthesized_console_payload_when_missing():
    request = Mock()
    agent_config = SimpleNamespace(channels=None)

    with (
        patch(
            "swe.app.agent_context.get_agent_and_config_for_request",
            return_value=(SimpleNamespace(), agent_config),
        ),
        patch(
            "swe.app.routers.config.get_available_channels",
            return_value=["console"],
        ),
    ):
        result = await get_channel(request, "console")

    assert result["enabled"] is True
    assert result["_constraints"]["enabled"]["enforcedValue"] is True


async def test_get_channel_keeps_console_accessible_when_env_filter_excludes_it():
    request = Mock()
    agent_config = SimpleNamespace(channels=None)

    with (
        patch(
            "swe.app.agent_context.get_agent_and_config_for_request",
            return_value=(SimpleNamespace(), agent_config),
        ),
        patch(
            "swe.app.routers.config.get_available_channels",
            return_value=["zhaohu"],
        ),
    ):
        result = await get_channel(request, "console")

    assert result["enabled"] is True


async def test_get_channel_redacts_secret_fields():
    request = Mock()
    agent_config = SimpleNamespace(
        channels=SimpleNamespace(
            custom=SimpleNamespace(client_secret="visible-only-in-storage"),
        ),
    )

    with (
        patch(
            "swe.app.agent_context.get_agent_and_config_for_request",
            return_value=(SimpleNamespace(), agent_config),
        ),
        patch(
            "swe.app.routers.config.get_available_channels",
            return_value=["custom"],
        ),
    ):
        result = await get_channel(request, "custom")

    assert result["client_secret"] == "******"


async def test_put_channel_restores_masked_secrets_before_persisting():
    request = Mock()
    agent = SimpleNamespace(agent_id="default", tenant_id="tenant-a")
    original = ZhaohuConfig(
        robot_open_id="robot-original",
        client_id="client-original",
        client_secret="secret-original",
    )
    agent_config = SimpleNamespace(channels=ChannelConfig(zhaohu=original))

    with (
        patch(
            "swe.app.agent_context.agent_config_update_scope",
            lambda _request: _agent_config_update_scope(agent, agent_config),
        ),
        patch(
            "swe.app.routers.config.get_available_channels",
            return_value=["zhaohu"],
        ),
        patch("swe.app.routers.config.schedule_agent_reload"),
        patch(
            "swe.app.routers.config._persist_zhaohu_binding",
        ) as persist_binding,
        patch("swe.config.config.save_agent_config"),
    ):
        result = await put_channel(
            request,
            "zhaohu",
            {
                "enabled": False,
                "robot_open_id": "******",
                "client_id": "client-original",
                "client_secret": "******",
            },
        )

    assert agent_config.channels.zhaohu.robot_open_id == "robot-original"
    assert agent_config.channels.zhaohu.client_secret == "secret-original"
    assert result["client_secret"] == "******"
    assert result["robot_open_id"] == "robot-original"
    assert persist_binding.await_args.args[1].robot_open_id == "robot-original"


async def test_put_channels_restores_masked_secrets_and_redacts_response():
    request = Mock()
    agent = SimpleNamespace(agent_id="default", tenant_id="tenant-a")
    agent_config = SimpleNamespace(
        channels=ChannelConfig(
            console=ConsoleConfig(),
            zhaohu=ZhaohuConfig(
                robot_open_id="robot-original",
                client_id="client-original",
                client_secret="secret-original",
            ),
        ),
    )
    submitted = ChannelConfig(
        console=ConsoleConfig(),
        zhaohu=ZhaohuConfig(
            robot_open_id="******",
            client_id="client-updated",
            client_secret="******",
        ),
    )

    with (
        patch(
            "swe.app.agent_context.agent_config_update_scope",
            lambda _request: _agent_config_update_scope(agent, agent_config),
        ),
        patch(
            "swe.app.routers.config.get_available_channels",
            return_value=["zhaohu"],
        ),
        patch("swe.app.routers.config.schedule_agent_reload"),
        patch("swe.config.config.save_agent_config"),
    ):
        result = await put_channels(request, submitted)

    assert agent_config.channels.zhaohu.robot_open_id == "robot-original"
    assert agent_config.channels.zhaohu.client_secret == "secret-original"
    assert agent_config.channels.zhaohu.client_id == "client-updated"
    assert result["zhaohu"]["client_secret"] == "******"
    assert result["zhaohu"]["robot_open_id"] == "robot-original"


async def test_put_channel_ignores_constraints_and_forces_console_enabled():
    request = Mock()
    agent = SimpleNamespace(agent_id="default", tenant_id="tenant-a")
    agent_config = SimpleNamespace(
        channels=ChannelConfig(console=ConsoleConfig(enabled=True)),
    )

    with (
        patch(
            "swe.app.agent_context.agent_config_update_scope",
            lambda _request: _agent_config_update_scope(agent, agent_config),
        ),
        patch(
            "swe.app.routers.config.get_available_channels",
            return_value=["console"],
        ),
        patch(
            "swe.app.routers.config.schedule_agent_reload",
        ),
        patch(
            "swe.config.config.save_agent_config",
        ),
    ):
        result = await put_channel(
            request,
            "console",
            {
                "enabled": False,
                "bot_prefix": "[BOT]",
                "_constraints": {
                    "enabled": {"readOnly": False, "enforcedValue": False},
                },
            },
        )

    assert agent_config.channels.console.enabled is True
    assert result["enabled"] is True
    assert result["bot_prefix"] == "[BOT]"
    assert result["_constraints"]["enabled"]["reasonKey"] == (
        "channels.constraints.console_enabled_mandatory"
    )


async def test_put_channel_keeps_console_accessible_when_env_filter_excludes_it():
    request = Mock()
    agent = SimpleNamespace(agent_id="default", tenant_id="tenant-a")
    agent_config = SimpleNamespace(channels=None)

    with (
        patch(
            "swe.app.agent_context.agent_config_update_scope",
            lambda _request: _agent_config_update_scope(agent, agent_config),
        ),
        patch(
            "swe.app.routers.config.get_available_channels",
            return_value=["zhaohu"],
        ),
        patch("swe.app.routers.config.schedule_agent_reload"),
        patch("swe.config.config.save_agent_config"),
    ):
        result = await put_channel(
            request,
            "console",
            {
                "enabled": False,
                "bot_prefix": "[CLI]",
            },
        )

    assert result["enabled"] is True
    assert result["bot_prefix"] == "[CLI]"
    assert agent_config.channels.zhaohu.enabled is False


async def test_distribute_channel_config_materializes_console_when_missing():
    request = Mock()
    source_agent = SimpleNamespace(
        agent_id="source-agent",
        tenant_id="tenant-source",
    )
    source_config = AgentProfileConfig(
        id="source-agent",
        name="Source Agent",
        channels=None,
    )
    target_config = AgentProfileConfig(
        id="default",
        name="Default Agent",
        channels=None,
    )

    with (
        patch(
            "swe.app.agent_context.get_agent_for_request",
            return_value=source_agent,
        ),
        patch(
            "swe.app.routers.config.get_available_channels",
            return_value=["console"],
        ),
        patch(
            "swe.config.config.load_agent_config",
            side_effect=[source_config, target_config],
        ),
        patch(
            "swe.app.routers.config._prepare_target_tenant",
            return_value=("tenant-target", "tenant-target", True),
        ),
        patch("swe.app.routers.config.schedule_agent_reload"),
        patch("swe.config.config.save_agent_config") as mock_save,
    ):
        result = await distribute_channel_config(
            request,
            "console",
            ChannelDistributionRequest(
                target_tenant_ids=["tenant-target"],
                overwrite=True,
            ),
        )

    assert [item.success for item in result.results] == [True]
    saved_config = mock_save.call_args.args[1]
    assert saved_config.channels.console.enabled is True


async def test_distribute_channel_config_keeps_console_accessible_when_env_filter_excludes_it():
    request = Mock()
    source_agent = SimpleNamespace(
        agent_id="source-agent",
        tenant_id="tenant-source",
    )
    source_config = AgentProfileConfig(
        id="source-agent",
        name="Source Agent",
        channels=None,
    )
    target_config = AgentProfileConfig(
        id="default",
        name="Default Agent",
        channels=None,
    )

    with (
        patch(
            "swe.app.agent_context.get_agent_for_request",
            return_value=source_agent,
        ),
        patch(
            "swe.app.routers.config.get_available_channels",
            return_value=["zhaohu"],
        ),
        patch(
            "swe.config.config.load_agent_config",
            side_effect=[source_config, target_config],
        ),
        patch(
            "swe.app.routers.config._prepare_target_tenant",
            return_value=("tenant-target", "tenant-target", True),
        ),
        patch("swe.app.routers.config.schedule_agent_reload"),
        patch("swe.config.config.save_agent_config") as mock_save,
    ):
        result = await distribute_channel_config(
            request,
            "console",
            ChannelDistributionRequest(
                target_tenant_ids=["tenant-target"],
                overwrite=True,
            ),
        )

    assert [item.success for item in result.results] == [True]
    saved_config = mock_save.call_args.args[1]
    assert saved_config.channels.console.enabled is True


async def test_distribute_channel_config_writes_default_target_to_source_template():
    request = Mock()
    source_agent = SimpleNamespace(
        agent_id="source-agent",
        tenant_id="default_ruice",
    )
    source_config = AgentProfileConfig(
        id="source-agent",
        name="Source Agent",
        channels=None,
    )
    target_config = AgentProfileConfig(
        id="default",
        name="Default Agent",
        channels=None,
    )

    with (
        patch(
            "swe.app.agent_context.get_agent_for_request",
            return_value=source_agent,
        ),
        patch(
            "swe.app.routers.config.get_available_channels",
            return_value=["console"],
        ),
        patch(
            "swe.config.config.load_agent_config",
            side_effect=[source_config, target_config],
        ),
        patch(
            "swe.app.routers.config._prepare_target_tenant",
            return_value=("default", "default_ruice", True),
        ),
        patch("swe.app.routers.config.schedule_agent_reload"),
        patch("swe.config.config.save_agent_config") as mock_save,
    ):
        result = await distribute_channel_config(
            request,
            "console",
            ChannelDistributionRequest(
                target_tenant_ids=["default"],
                overwrite=True,
            ),
        )

    assert [item.success for item in result.results] == [True]
    assert mock_save.call_args.kwargs["tenant_id"] == "default_ruice"
    saved_config = mock_save.call_args.args[1]
    assert saved_config.channels.zhaohu.enabled is False

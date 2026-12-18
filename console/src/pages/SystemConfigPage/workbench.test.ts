import { describe, expect, it } from "vitest";

import {
  addPromptSegment,
  buildCapabilitySummaries,
  filterCapabilitySummaries,
  movePromptSegment,
  removePromptSegment,
} from "./workbench";

describe("source-system configuration workbench", () => {
  it("tracks expert main drafts and saved overrides under conversation", () => {
    const config = {
      feature_switches: { expert_as_main_enabled: true },
    };
    const summaries = buildCapabilitySummaries({
      savedConfig: {},
      draftConfig: config,
      effectiveConfig: {},
    });
    expect(
      filterCapabilitySummaries(summaries, "unsaved").map(({ id }) => id),
    ).toEqual(["conversation"]);
    const saved = buildCapabilitySummaries({
      savedConfig: config,
      draftConfig: config,
      effectiveConfig: config,
    });
    expect(saved.find(({ id }) => id === "conversation")).toMatchObject({
      state: "custom",
      sourceLabel: "已自定义",
    });
  });

  it("marks only the changed capability as unsaved", () => {
    const summaries = buildCapabilitySummaries({
      savedConfig: {},
      draftConfig: { query_retry: { enabled: true } },
      effectiveConfig: { query_retry: { enabled: false, max_retries: 3 } },
    });

    expect(summaries.find((item) => item.id === "model")).toMatchObject({
      state: "unsaved",
      sourceLabel: "继承 Agent 配置",
    });
  });

  it("returns only changed cards for the unsaved filter", () => {
    const summaries = buildCapabilitySummaries({
      savedConfig: {},
      draftConfig: { system_prompt_injections: ["keep replies concise"] },
      effectiveConfig: {},
    });

    expect(
      filterCapabilitySummaries(summaries, "unsaved").map(({ id }) => id),
    ).toEqual(["conversation"]);
  });

  it("keeps shared feature switches scoped to their own capability", () => {
    const summaries = buildCapabilitySummaries({
      savedConfig: {},
      draftConfig: {
        feature_switches: { chat_task_progress_enabled: false },
      },
      effectiveConfig: {},
    });

    expect(summaries.find((item) => item.id === "conversation")?.state).toBe(
      "unsaved",
    );
    expect(summaries.find((item) => item.id === "safety")?.state).toBe(
      "default",
    );
  });

  it("includes normal-mode plan interaction tools in conversation drafts", () => {
    const summaries = buildCapabilitySummaries({
      savedConfig: {},
      draftConfig: {
        feature_switches: {
          normal_mode_plan_interaction_tools_enabled: true,
        },
      },
      effectiveConfig: {},
    });

    expect(summaries.find((item) => item.id === "conversation")?.state).toBe(
      "unsaved",
    );
  });

  it("reflects enabled Jev checks in the conversation summary", () => {
    const summaries = buildCapabilitySummaries({
      savedConfig: {},
      draftConfig: {
        feature_switches: {
          jev_user_input_check_enabled: true,
          jev_shell_check_enabled: true,
        },
      },
      effectiveConfig: {},
    });
    expect(summaries.find((item) => item.id === "conversation")).toMatchObject(
      {
        state: "unsaved",
        summary: "Jev 2 项检查开启",
      },
    );
  });

  it("preserves prompt order while adding, moving, and removing", () => {
    expect(addPromptSegment(["first"])).toEqual(["first", ""]);
    expect(movePromptSegment(["first", "second"], 1, -1)).toEqual([
      "second",
      "first",
    ]);
    expect(removePromptSegment(["first", "second"], 0)).toEqual(["second"]);
  });
});

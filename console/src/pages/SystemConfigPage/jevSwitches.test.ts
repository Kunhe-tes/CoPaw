import { describe, expect, it } from "vitest";
import { CURRENT_SOURCE_SYSTEM_CONFIG_SWITCHES } from "./registry";
import { buildCapabilitySummaries } from "./workbench";

describe("Jev system config switches", () => {
  it("registers two independent default-off switches", () => {
    const input = CURRENT_SOURCE_SYSTEM_CONFIG_SWITCHES.find(
      (item) => item.key === "feature_switches.jev_user_input_check_enabled",
    );
    const shell = CURRENT_SOURCE_SYSTEM_CONFIG_SWITCHES.find(
      (item) => item.key === "feature_switches.jev_shell_check_enabled",
    );
    expect(input).toMatchObject({
      defaultValue: false,
      title: "用户输入检查",
      path: ["feature_switches", "jev_user_input_check_enabled"],
    });
    expect(shell).toMatchObject({
      defaultValue: false,
      title: "Shell 调用检查",
      path: ["feature_switches", "jev_shell_check_enabled"],
    });
    expect(input).not.toBe(shell);
  });

  it("marks the conversation capability unsaved when a Jev switch changes", () => {
    const summaries = buildCapabilitySummaries({
      savedConfig: {},
      draftConfig: {
        feature_switches: { jev_user_input_check_enabled: true },
      },
      effectiveConfig: {},
    });
    expect(summaries.find((item) => item.id === "conversation")?.state).toBe(
      "unsaved",
    );
  });
});

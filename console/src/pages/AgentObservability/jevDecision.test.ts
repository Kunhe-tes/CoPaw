import { describe, expect, it } from "vitest";
import { jevRiskLabel, jevStageLabel, jevStatusLabel } from "./jevDecision";

describe("Jev decision presentation helpers", () => {
  it("uses stage-specific risk labels", () => {
    expect(jevRiskLabel("tool_abuse", "user_input")).toBe("工具滥用");
    expect(jevRiskLabel("tool_abuse", "shell")).toBe("破坏性操作");
    expect(jevRiskLabel("persistent_manipulation", "user_input")).toBe(
      "持久化操纵",
    );
    expect(jevRiskLabel("persistent_manipulation", "shell")).toBe(
      "持久化变更",
    );
  });

  it("maps statuses to Chinese labels", () => {
    expect(jevStageLabel("user_input")).toBe("用户输入检查");
    expect(jevStatusLabel({ action: "block" }, "rejected")).toBe("已阻断");
    expect(jevStatusLabel({ action: "approval" }, "waiting_approval")).toBe(
      "需要审批",
    );
    expect(jevStatusLabel({ action: "allow", failed: true }, "failed")).toBe(
      "调用失败，已放行",
    );
    expect(jevStatusLabel({ skipped: true }, "succeeded")).toBe("已跳过");
    expect(jevStatusLabel(null, "running")).toBe("进行中");
  });
});

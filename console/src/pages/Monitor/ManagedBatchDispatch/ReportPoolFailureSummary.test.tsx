import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import ReportPoolFailureSummary from "./ReportPoolFailureSummary";
import { failureSummaryText } from "./reportPoolFeedback";

afterEach(cleanup);

it("失败总数为 0 或缺失时不展示摘要行", () => {
  const { container, rerender } = render(
    <ReportPoolFailureSummary
      summary={{ total: 0, types: [{ type: "API", label: "API", count: 0 }] }}
    />,
  );
  expect(container).toBeEmptyDOMElement();
  rerender(<ReportPoolFailureSummary summary={undefined} />);
  expect(container).toBeEmptyDOMElement();
  expect(failureSummaryText({ total: 0, types: [] })).toBe("");
});

it("按失败类型和数量展示单行摘要，支持悬停与键盘聚焦查看完整文本", async () => {
  const summary = {
    total: 206,
    types: [
      { type: "API", label: "API", count: 190 },
      { type: "Unknown", label: "Unknown", count: 16 },
    ],
  };
  render(<ReportPoolFailureSummary summary={summary} />);
  const fullText = "失败类型：API 190、Unknown 16";
  const line = screen.getByText(fullText);
  expect(line).toHaveAttribute("tabindex", "0");
  expect(line).toHaveAttribute("title", fullText);
  expect(line).toHaveAccessibleName(fullText);

  fireEvent.focus(line);
  await waitFor(() =>
    expect(screen.getByRole("tooltip")).toHaveTextContent(fullText),
  );
  fireEvent.mouseOver(line);
  expect(screen.getAllByText(fullText).length).toBeGreaterThanOrEqual(2);
});

it("未记录类型单独展示，缺失类型列表时回退到总数", () => {
  expect(
    failureSummaryText({
      total: 5,
      types: [
        { type: null, label: "未记录类型", count: 3 },
        { type: "Prompt", label: "", count: 2 },
      ],
    }),
  ).toBe("失败类型：未记录类型 3、Prompt 2");
  expect(failureSummaryText({ total: 4, types: [] })).toBe(
    "失败类型：未记录类型 4",
  );
});

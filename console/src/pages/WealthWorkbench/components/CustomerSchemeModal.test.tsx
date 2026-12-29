import { StrictMode } from "react";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { dynamicRenderApi } from "@/api/modules/dynamicRender";
import { htmlPreviewEventsApi } from "@/api/modules/htmlPreviewEvents";
import * as stream from "@/api/modules/moduleStreamGenerate";
import CustomerSchemeModal from "./CustomerSchemeModal";
import { getSchemeTemplateId } from "../schemeTemplate";

const skills = [
  {
    skillId: "a",
    skillName: "资产配置",
    resultId: "ra",
    jobId: "job",
    traceId: "trace",
  },
  { skillId: "b", skillName: "保险方案", resultId: "rb" },
];
const customer = { custUid: "c", name: "客户甲", skillList: skills };
const empty = { code: "BEE10001", result: false, data: null };
const ready = { code: "200", data: { name: "示例报告" } };
const onClose = vi.fn();
const query = vi.fn();
const tab = (name: string) =>
  fireEvent.click(screen.getByRole("tab", { name }));
const button = (name: string) => screen.findByRole("button", { name });
function loadReport(element: HTMLElement) {
  // jsdom 不解析 srcDoc，使用独立文档，避免空白页异步加载覆盖模板。
  const frame = element as HTMLIFrameElement;
  const doc = new DOMParser().parseFromString(frame.srcdoc, "text/html");
  Object.defineProperty(frame, "contentDocument", {
    value: doc,
    configurable: true,
  });
  fireEvent.load(frame);
}

function open(initialSkillId?: string) {
  return render(
    <StrictMode>
      <CustomerSchemeModal
        customer={customer}
        initialSkillId={initialSkillId}
        onClose={onClose}
      />
    </StrictMode>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  query.mockReset().mockResolvedValue(empty);
  vi.stubGlobal("VITE_API_BASE_URL", "");
  vi.stubGlobal("__env__", {});
  vi.stubGlobal("fetch", async (path: string, options: RequestInit) => {
    if (!path.endsWith("/template/result")) throw new Error(path);
    return Response.json(await query(JSON.parse(String(options.body))));
  });
  vi.spyOn(dynamicRenderApi, "getTemplateList").mockResolvedValue({
    data: [{ templateId: 337, templateName: "scheme" }],
  });
  vi.spyOn(dynamicRenderApi, "getTemplateContent").mockResolvedValue({
    file_name: "scheme",
    content: '<p>{{name}}</p><div data-target-id="m">等待生成</div>',
  });
  vi.spyOn(htmlPreviewEventsApi, "recordClick").mockResolvedValue({
    success: true,
  });
  vi.spyOn(htmlPreviewEventsApi, "generateHtml").mockResolvedValue({
    needsGeneration: true,
    moduleResultList: [
      { moduleId: "m", needRerun: true, params: { ref: "a" } },
    ],
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("无技能或缺少报告编号不请求也不生成", async () => {
  const { rerender } = render(
    <CustomerSchemeModal
      customer={{ ...customer, skillList: [] }}
      onClose={onClose}
    />,
  );
  expect(screen.getByText("当前技能暂无经营方案")).toBeInTheDocument();
  rerender(
    <CustomerSchemeModal
      customer={{
        ...customer,
        skillList: [{ skillId: "x", skillName: "缺失" }],
      }}
      onClose={onClose}
    />,
  );
  expect(screen.getByText("当前技能缺少报告编号")).toBeInTheDocument();
  expect(query).not.toHaveBeenCalled();
  expect(htmlPreviewEventsApi.generateHtml).not.toHaveBeenCalled();
});

it("组合场景默认选首个子技能，使用运行时配置，空数据等待点击", async () => {
  vi.stubGlobal("__env__", { wealthSchemeTemplateId: 505 });
  open("insurance-merge-755");
  expect(await button("立即生成方案")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "全屏查看" })).toBeNull();
  expect(query).toHaveBeenCalledOnce();
  expect(query).toHaveBeenCalledWith({ resultId: "ra", templateId: 505 });
  expect(htmlPreviewEventsApi.generateHtml).not.toHaveBeenCalled();
  expect(htmlPreviewEventsApi.recordClick).not.toHaveBeenCalled();
  expect(dynamicRenderApi.getTemplateList).not.toHaveBeenCalled();
});

it("切换技能后仍展示手动生成提示", async () => {
  open();
  await screen.findByText("首次查看时，请先生成方案。生成后可在此查看。");
  tab("保险方案");
  await screen.findByText("首次查看时，请先生成方案。生成后可在此查看。");
  expect(htmlPreviewEventsApi.generateHtml).not.toHaveBeenCalled();
});

it.each(["123", 0, -1, 1.2, undefined])("非法配置 %s 时使用 337", (value) => {
  vi.stubGlobal("__env__", { wealthSchemeTemplateId: value });
  expect(getSchemeTemplateId()).toBe(337);
});

it("全屏和还原保留当前方案，不重复查询或记查看", async () => {
  query.mockResolvedValue(ready);
  open("b");
  const frame = await screen.findByTitle("经营方案内容");
  loadReport(frame);
  fireEvent.click(await button("全屏查看"));
  expect(screen.queryByRole("tablist")).toBeNull();
  expect(screen.getByTitle("经营方案内容")).toBe(frame);
  fireEvent.click(await button("退出全屏"));
  expect(screen.getByRole("tab", { name: "保险方案" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  fireEvent.click(await button("全屏查看"));
  act(() => {
    const doc = (frame as HTMLIFrameElement).contentDocument!;
    doc.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
  });
  expect(await button("全屏查看")).toBeInTheDocument();
  expect(screen.getByTitle("经营方案内容")).toBe(frame);
  expect(query).toHaveBeenCalledOnce();
  expect(htmlPreviewEventsApi.recordClick).toHaveBeenCalledOnce();
  expect(onClose).not.toHaveBeenCalled();
});

it("已有报告渲染成功后只统计实际查看的技能，同一会话去重", async () => {
  query.mockResolvedValue(ready);
  open("b");
  const frame = await screen.findByTitle("经营方案内容");
  expect(frame).toHaveAttribute("srcdoc", expect.stringContaining("示例报告"));
  loadReport(frame);
  expect(query).toHaveBeenCalledWith({ resultId: "rb", templateId: 337 });
  expect(htmlPreviewEventsApi.recordClick).toHaveBeenCalledOnce();
  tab("资产配置");
  loadReport(await screen.findByTitle("经营方案内容"));
  expect(htmlPreviewEventsApi.recordClick).toHaveBeenLastCalledWith(
    expect.objectContaining({
      button_id: "plan",
      customer_id: "c",
      result_id: "ra",
      template_id: 337,
      cron_task_id: "job",
      trace_id: "trace",
    }),
  );
  tab("保险方案");
  loadReport(await screen.findByTitle("经营方案内容"));
  expect(htmlPreviewEventsApi.recordClick).toHaveBeenCalledTimes(2);
  expect(dynamicRenderApi.getTemplateList).toHaveBeenCalledOnce();
  expect(dynamicRenderApi.getTemplateContent).toHaveBeenCalledOnce();
  expect(htmlPreviewEventsApi.generateHtml).not.toHaveBeenCalled();
});

it("旧标签页迟到响应不会覆盖当前方案", async () => {
  let finish!: () => void;
  query.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = () => resolve(ready);
      }),
  );
  open();
  await waitFor(() => expect(query).toHaveBeenCalledOnce());
  tab("保险方案");
  expect(await button("立即生成方案")).toBeInTheDocument();
  await act(async () => finish());
  expect(screen.queryByTitle("经营方案内容")).toBeNull();
  expect(htmlPreviewEventsApi.recordClick).not.toHaveBeenCalled();
});

it.each(["", "200", "403", "500"])(
  "首次查询 code=%s 且 data 为 null 时只能重新查询",
  async (code) => {
    query.mockResolvedValueOnce({ code, data: null });
    open();
    expect(await button("重新查询")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "立即生成方案" })).toBeNull();
    expect(query).toHaveBeenCalledTimes(1);
    expect(htmlPreviewEventsApi.generateHtml).not.toHaveBeenCalled();
  },
);

it("BEE10001 优先于 data 判断，生成后仍无方案可再次手动生成", async () => {
  query
    .mockResolvedValueOnce({ code: "BEE10001", data: {} })
    .mockResolvedValueOnce({ code: "BEE10001", data: null });
  vi.mocked(htmlPreviewEventsApi.generateHtml)
    .mockResolvedValueOnce({ needsGeneration: false })
    .mockResolvedValueOnce({ needsGeneration: true });
  open();
  await screen.findByRole("heading", { name: "该客户尚未生成经营方案" });
  expect(htmlPreviewEventsApi.generateHtml).not.toHaveBeenCalled();
  fireEvent.click(await button("立即生成方案"));
  await waitFor(() => expect(query).toHaveBeenCalledTimes(2));
  await screen.findByRole("heading", { name: "该客户尚未生成经营方案" });
  fireEvent.click(await button("立即生成方案"));
  await screen.findByText("方案正在后台生成");
  expect(htmlPreviewEventsApi.generateHtml).toHaveBeenCalledTimes(2);
  expect(htmlPreviewEventsApi.generateHtml).toHaveBeenLastCalledWith(
    { resultId: "ra" },
    expect.any(Function),
  );
  expect(htmlPreviewEventsApi.recordClick).not.toHaveBeenCalled();
});

it("查询请求失败后可重新查询", async () => {
  query.mockRejectedValueOnce(new Error("network error"));
  open();
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "暂时无法加载当前技能的方案，请稍后重试。",
  );
  fireEvent.click(await button("重新查询"));
  expect(await button("立即生成方案")).toBeInTheDocument();
  expect(query).toHaveBeenCalledTimes(2);
  expect(htmlPreviewEventsApi.generateHtml).not.toHaveBeenCalled();
});

it("主动生成后只查询对应报告，骨架回填完成后记查看并发起保存", async () => {
  query.mockResolvedValueOnce(empty).mockResolvedValue(ready);
  const generate = vi
    .spyOn(stream, "streamModuleGenerate")
    .mockResolvedValue("已生成内容");
  const save = vi
    .spyOn(stream, "reportModuleHtml")
    .mockResolvedValue({ returnCode: "SUC0000" });
  open();
  fireEvent.click(await button("立即生成方案"));
  await waitFor(() =>
    expect(htmlPreviewEventsApi.generateHtml).toHaveBeenCalledWith(
      { resultId: "ra" },
      expect.any(Function),
    ),
  );
  expect(query).toHaveBeenCalledOnce();
  expect(htmlPreviewEventsApi.recordClick).not.toHaveBeenCalled();
  const frame = (await screen.findByTitle(
    "经营方案内容",
    {},
    { timeout: 5000 },
  )) as HTMLIFrameElement;
  loadReport(frame);
  await waitFor(() =>
    expect(save).toHaveBeenCalledWith({ ref: "a" }, "已生成内容", "ra"),
  );
  expect(generate).toHaveBeenCalledOnce();
  expect(frame.contentDocument!.body.textContent).toContain("已生成内容");
  await waitFor(() =>
    expect(htmlPreviewEventsApi.recordClick).toHaveBeenCalledOnce(),
  );
  expect(query).toHaveBeenLastCalledWith({ resultId: "ra", templateId: 337 });
});

it("生成中切换需确认，取消保留当前技能，确认后忽略旧请求", async () => {
  let finish!: () => void;
  vi.mocked(htmlPreviewEventsApi.generateHtml).mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = () => resolve({ needsGeneration: false });
      }),
  );
  open();
  fireEvent.click(await button("立即生成方案"));
  await waitFor(() =>
    expect(htmlPreviewEventsApi.generateHtml).toHaveBeenCalledOnce(),
  );
  tab("保险方案");
  fireEvent.click(await button("继续生成"));
  expect(query).toHaveBeenCalledOnce();
  tab("保险方案");
  fireEvent.click(await button("中断并切换"));
  expect(await button("立即生成方案")).toBeInTheDocument();
  await act(async () => finish());
  expect(query).toHaveBeenCalledTimes(2);
  expect(query).toHaveBeenLastCalledWith({ resultId: "rb", templateId: 337 });
});

it("后台生成不重复触发，重新查询只读取报告", async () => {
  vi.mocked(htmlPreviewEventsApi.generateHtml).mockResolvedValue({
    needsGeneration: true,
  });
  open();
  fireEvent.click(await button("立即生成方案"));
  expect(await screen.findByText("方案正在后台生成")).toBeInTheDocument();
  fireEvent.click(await button("重新查询"));
  expect(await button("立即生成方案")).toBeInTheDocument();
  expect(htmlPreviewEventsApi.generateHtml).toHaveBeenCalledOnce();
});

it("模块请求失败时允许重新查询，不记成功查看", async () => {
  query.mockResolvedValueOnce(empty).mockResolvedValue(ready);
  vi.spyOn(stream, "streamModuleGenerate").mockRejectedValue(
    new Error("offline"),
  );
  open();
  fireEvent.click(await button("立即生成方案"));
  loadReport(await screen.findByTitle("经营方案内容", {}, { timeout: 5000 }));
  expect(await screen.findByText("报告模块加载失败")).toBeInTheDocument();
  expect(htmlPreviewEventsApi.recordClick).not.toHaveBeenCalled();
});

it("同一技能按报告编号去重并能切换至不同报告", async () => {
  const skill = skills[0];
  render(
    <CustomerSchemeModal
      customer={{
        ...customer,
        skillList: [skill, { ...skill }, { ...skill, resultId: "ra2" }],
      }}
      onClose={onClose}
    />,
  );
  await button("立即生成方案");
  const tabs = screen.getAllByRole("tab");
  expect(tabs).toHaveLength(2);
  fireEvent.click(tabs[1]);
  await waitFor(() =>
    expect(query).toHaveBeenLastCalledWith({
      resultId: "ra2",
      templateId: 337,
    }),
  );
});

it("切换技能时等待进行中的模板请求，不重复初始化", async () => {
  query.mockResolvedValue(ready);
  let finish!: () => void;
  vi.mocked(dynamicRenderApi.getTemplateList).mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = () =>
          resolve({ data: [{ templateId: 337, templateName: "scheme" }] });
      }),
  );
  open();
  await waitFor(() =>
    expect(dynamicRenderApi.getTemplateList).toHaveBeenCalledOnce(),
  );
  tab("保险方案");
  await waitFor(() => expect(query).toHaveBeenCalledTimes(2));
  await act(async () => finish());
  loadReport(await screen.findByTitle("经营方案内容"));
  expect(dynamicRenderApi.getTemplateList).toHaveBeenCalledOnce();
  expect(htmlPreviewEventsApi.recordClick).toHaveBeenCalledWith(
    expect.objectContaining({ result_id: "rb" }),
  );
});

it("模板初始化失败后可重试", async () => {
  query.mockResolvedValue(ready);
  vi.mocked(dynamicRenderApi.getTemplateList).mockResolvedValueOnce({
    data: [],
  });
  open();
  await screen.findByRole("heading", { name: "报告模板不可用" });
  expect(screen.getByRole("alert")).toHaveTextContent(
    "暂时无法加载方案模板，请稍后重试。",
  );
  expect(htmlPreviewEventsApi.recordClick).not.toHaveBeenCalled();
  fireEvent.click(await button("重新查询"));
  expect(await screen.findByTitle("经营方案内容")).toBeInTheDocument();
  expect(dynamicRenderApi.getTemplateList).toHaveBeenCalledTimes(2);
});

it("骨架查询异常后切换再返回，保留模块且只生成一次", async () => {
  query
    .mockResolvedValueOnce(empty)
    .mockResolvedValueOnce({ code: "500", data: null })
    .mockResolvedValueOnce(ready)
    .mockResolvedValueOnce({ code: "200", data: null })
    .mockResolvedValue(ready);
  const fill = vi
    .spyOn(stream, "streamModuleGenerate")
    .mockResolvedValue("已恢复");
  vi.spyOn(stream, "reportModuleHtml").mockResolvedValue({
    returnCode: "SUC0000",
  });
  open();
  fireEvent.click(await button("立即生成方案"));
  await screen.findByText("方案加载失败", {}, { timeout: 5000 });
  tab("保险方案");
  loadReport(await screen.findByTitle("经营方案内容"));
  expect(fill).not.toHaveBeenCalled();
  tab("资产配置");
  expect(await screen.findByText("方案正在后台生成")).toBeInTheDocument();
  fireEvent.click(await button("重新查询"));
  loadReport(await screen.findByTitle("经营方案内容"));
  await waitFor(() =>
    expect(htmlPreviewEventsApi.recordClick).toHaveBeenCalledTimes(2),
  );
  tab("保险方案");
  loadReport(await screen.findByTitle("经营方案内容"));
  tab("资产配置");
  loadReport(await screen.findByTitle("经营方案内容"));
  expect(fill).toHaveBeenCalledOnce();
  expect(dynamicRenderApi.getTemplateContent).toHaveBeenCalledOnce();
  expect(dynamicRenderApi.getTemplateList).toHaveBeenCalledOnce();
  expect(htmlPreviewEventsApi.generateHtml).toHaveBeenCalledOnce();
});

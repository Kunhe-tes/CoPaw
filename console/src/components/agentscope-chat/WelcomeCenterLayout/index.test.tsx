import React from "react";
import {
  cleanup,
  createEvent,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import WelcomeCenterLayout from "./index";
import { DESIGN_TOKENS } from "@/config/designTokens";
import { chatApi } from "@/api/modules/chat";
import { scenarioPresetApi } from "@/api/modules/scenarioPreset";
import {
  CHAT_INPUT_APPEND_TEXT_EVENT,
  CHAT_INPUT_REPLACE_TEXT_EVENT,
} from "../chatInputDraft";
import quickMenuStyles from "../ComposerQuickMenu/index.module.less";

const quickMenuItemSpy = vi.fn();

vi.mock("@agentscope-ai/icons", () => ({
  SparkAttachmentLine: () => <span data-testid="attachment-icon" />,
}));

vi.mock("@agentscope-ai/design", () => ({
  IconButton: () => <button type="button">upload</button>,
}));

vi.mock("@/components/agentscope-chat", () => ({
  Attachments: ({ items }: { items: Array<{ name?: string }> }) => (
    <div>
      {items.map((item) => (
        <span key={item.name}>{item.name}</span>
      ))}
    </div>
  ),
  useChatAnywhereInput: (selector: (value: { disabled: boolean }) => unknown) =>
    selector({ disabled: false }),
}));

vi.mock("@/components/agentscope-chat/ComposerQuickMenu", () => ({
  default: ({ children }: { children?: React.ReactNode }) => (
    <div data-testid="welcome-quick-menu">{children}</div>
  ),
  ComposerQuickMenuItem: (props: { label: React.ReactNode }) => {
    quickMenuItemSpy(props);
    return <span>{props.label}</span>;
  },
}));

vi.mock("@/components/GlobalVoiceRecorder/VoiceRecorderQuickMenuItem", () => ({
  default: () => <span data-testid="voice-recorder-trigger">语音录制</span>,
}));

vi.mock("@/components/GlobalVoiceRecorder/context", () => ({
  useVoiceRecorderTrigger: () => ({
    disabled: false,
    label: "开始语音录制",
    loading: false,
    panelOpen: false,
    recording: false,
    unsupported: false,
    trigger: () => undefined,
  }),
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => key,
  }),
}));

vi.mock("@/api/modules/chat", () => ({
  chatApi: {
    uploadFile: vi.fn(),
    filePreviewUrl: vi.fn((filename: string) => `/preview/${filename}`),
  },
}));

vi.mock("@/api/modules/scenarioPreset", () => ({
  scenarioPresetApi: { getEffectiveCatalog: vi.fn() },
}));

vi.mock("../FeaturedCases", () => ({
  default: () => <div data-testid="featured-cases" />,
}));

vi.mock("../CaseDetailDrawer", () => ({
  default: () => null,
}));

vi.mock("@/api/modules/featuredCases", () => ({
  featuredCasesApi: {
    getCaseDetail: vi.fn(),
  },
}));

const mockedUploadFile = vi.mocked(chatApi.uploadFile);
const getEffectiveCatalog = vi.mocked(scenarioPresetApi.getEffectiveCatalog);
const skills = [
  {
    id: "skill:browser",
    type: "skill" as const,
    label: "browser",
    name: "browser",
    description: "Use a browser",
  },
  {
    id: "skill:Build",
    type: "skill" as const,
    label: "Build",
    name: "Build",
    description: "Build an app",
  },
];

function setTokenEditorValue(input: HTMLElement, value: string) {
  input.textContent = value;
  fireEvent.input(input);
}

describe("WelcomeCenterLayout", () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  beforeEach(() => {
    vi.stubGlobal(
      "ResizeObserver",
      class {
        observe() {}
        disconnect() {}
      },
    );
    vi.clearAllMocks();
    quickMenuItemSpy.mockClear();
    mockedUploadFile.mockResolvedValue({
      url: "demo.txt",
      file_name: "demo.txt",
    });
    getEffectiveCatalog.mockResolvedValue({ domains: [] });
  });

  it("sets the welcome input card width before runtime styles are injected", () => {
    const { container } = render(
      <WelcomeCenterLayout greeting="你好" onSubmit={vi.fn()} />,
    );

    expect(container.querySelector(".welcome-input-card")).toHaveStyle({
      boxSizing: "border-box",
      maxWidth: "100%",
      width: "840px",
    });
  });

  it("keeps the greeting at the scroll origin when a draft outgrows the welcome page", async () => {
    render(<WelcomeCenterLayout greeting="你好" onSubmit={vi.fn()} />);
    const input = screen.getByRole("textbox");
    fireEvent.change(input, { target: { value: "长草稿\n".repeat(40) } });

    const layout = screen.getByText("你好").closest(".welcome-center-layout");
    expect(layout).toHaveStyle({
      justifyContent: "flex-start",
      overflow: "auto",
    });
    await waitFor(() => expect(screen.queryByLabelText("加载场景")).toBeNull());
  });

  it("temporarily hides dictation from the welcome input", () => {
    render(<WelcomeCenterLayout greeting="你好" onSubmit={vi.fn()} />);

    expect(
      screen.queryByRole("button", { name: "语音输入" }),
    ).not.toBeInTheDocument();
  });

  it("keeps the selector width stable when the scenario catalog finishes loading", async () => {
    let resolveCatalog!: (catalog: {
      domains: Array<{
        id: string;
        name: string;
        capabilities: Array<{
          id: string;
          name: string;
          scenarios: Array<{ id: string; name: string; prompt_draft: string }>;
        }>;
      }>;
    }) => void;
    getEffectiveCatalog.mockReturnValueOnce(
      new Promise((resolve) => {
        resolveCatalog = resolve;
      }),
    );

    const { container } = render(
      <WelcomeCenterLayout greeting="你好" onSubmit={vi.fn()} />,
    );

    resolveCatalog({
      domains: [
        {
          id: "domain-a",
          name: "文档处理",
          capabilities: [
            {
              id: "capability-a",
              name: "信息提取",
              scenarios: [{ id: "s", name: "提取", prompt_draft: "提取" }],
            },
          ],
        },
      ],
    });
    await waitFor(() => {
      expect(
        container.querySelector(".scenario-preset-selector"),
      ).toBeInTheDocument();
    });

    expect(container.querySelector(".welcome-input-card")).toHaveStyle({
      width: "840px",
    });
    expect(container.querySelector(".scenario-preset-selector")).toHaveStyle({
      width: "840px",
    });
  });

  it("handles files dispatched by the chat drag-and-drop bridge", async () => {
    const file = new File(["hello"], "demo.txt", { type: "text/plain" });

    render(<WelcomeCenterLayout greeting="你好" onSubmit={vi.fn()} />);

    document.dispatchEvent(
      new CustomEvent("pasteFile", {
        detail: { file },
      }),
    );

    expect(mockedUploadFile).toHaveBeenCalledWith(file);
    await waitFor(() => {
      expect(screen.getByText("demo.txt")).toBeInTheDocument();
    });
  });

  it("keeps a pasted image attached when typing the first message", async () => {
    const onSubmit = vi.fn();
    const file = new File(["image"], "screenshot.png", { type: "image/png" });
    mockedUploadFile.mockResolvedValueOnce({
      url: file.name,
      file_name: file.name,
    });
    render(
      <WelcomeCenterLayout
        onSubmit={onSubmit}
        skillMentions={{
          items: skills,
          selected: [],
          onOpen: vi.fn(),
          onChange: vi.fn(),
        }}
      />,
    );
    const input = screen.getByRole("textbox", { name: "消息" });
    const textPaste = createEvent.paste(input, {
      clipboardData: { files: [], items: [{ kind: "string" }] },
    });
    fireEvent(input, textPaste);
    expect(textPaste.defaultPrevented).toBe(false);

    const paste = createEvent.paste(input, {
      clipboardData: {
        files: [],
        items: [{ kind: "file", getAsFile: () => file }],
      },
    });
    fireEvent(input, paste);

    expect(paste.defaultPrevented).toBe(true);
    expect(mockedUploadFile).toHaveBeenCalledExactlyOnceWith(file);
    expect(screen.getByText(file.name)).toBeInTheDocument();

    setTokenEditorValue(input, "请看这张图");
    expect(screen.getByText(file.name)).toBeInTheDocument();
    await waitFor(() =>
      expect(chatApi.filePreviewUrl).toHaveBeenCalledWith(file.name),
    );
    fireEvent.click(screen.getByRole("button", { name: "发送" }));
    await waitFor(() =>
      expect(onSubmit).toHaveBeenCalledWith({
        query: "请看这张图",
        fileList: [
          expect.objectContaining({
            name: file.name,
            response: { url: "/preview/screenshot.png" },
          }),
        ],
      }),
    );
  });

  it("combines upload, voice recording, and caller actions in one quick menu", () => {
    render(
      <WelcomeCenterLayout
        greeting="你好"
        onSubmit={vi.fn()}
        quickMenuItems={<span>计划模式</span>}
      />,
    );

    expect(screen.getByTestId("welcome-quick-menu")).toHaveTextContent(
      "chat.quickMenu.upload",
    );
    expect(screen.getByTestId("welcome-quick-menu")).toHaveTextContent(
      "计划模式",
    );
    expect(screen.getByTestId("welcome-quick-menu")).toContainElement(
      screen.getByTestId("voice-recorder-trigger"),
    );
    expect(quickMenuItemSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        interactive: true,
        label: "chat.quickMenu.upload",
      }),
    );
    expect(
      screen
        .getByText("chat.quickMenu.upload")
        .closest(`.${quickMenuStyles.uploadTrigger}`),
    ).toBeInTheDocument();
  });

  it("appends transcribed text to the welcome draft without submitting", async () => {
    const onSubmit = vi.fn();
    render(<WelcomeCenterLayout greeting="你好" onSubmit={onSubmit} />);

    const input = screen.getByRole("textbox");
    fireEvent.change(input, { target: { value: "已有草稿" } });
    document.dispatchEvent(
      new CustomEvent(CHAT_INPUT_APPEND_TEXT_EVENT, {
        detail: { content: "语音转写" },
      }),
    );

    await waitFor(() => {
      expect(input).toHaveValue("已有草稿\n语音转写");
    });
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("replaces the welcome draft without submitting", async () => {
    const onSubmit = vi.fn();
    render(<WelcomeCenterLayout greeting="你好" onSubmit={onSubmit} />);

    const input = screen.getByRole("textbox");
    fireEvent.change(input, { target: { value: "需要清空的原草稿" } });
    document.dispatchEvent(
      new CustomEvent(CHAT_INPUT_REPLACE_TEXT_EVENT, {
        detail: { content: "完整 SOP 提示词" },
      }),
    );

    await waitFor(() => {
      expect(input).toHaveValue("完整 SOP 提示词");
    });
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("immediately fills a scenario draft and submits the second-level capability marker", async () => {
    getEffectiveCatalog.mockResolvedValueOnce({
      domains: [
        {
          id: "domain-a",
          name: "文档处理",
          capabilities: [
            {
              id: "capability-a",
              name: "信息提取",
              scenarios: [
                {
                  id: "scenario-a",
                  name: "提取字段",
                  prompt_draft: "提取这份文件的字段",
                },
              ],
            },
          ],
        },
      ],
    });
    const onSubmit = vi.fn();
    render(<WelcomeCenterLayout greeting="你好" onSubmit={onSubmit} />);

    fireEvent.click(await screen.findByRole("button", { name: "提取字段" }));

    const input = screen.getByRole("textbox");
    expect(input).toHaveTextContent("@信息提取提取这份文件的字段");

    fireEvent.click(screen.getByRole("button", { name: "发送" }));
    await waitFor(() => {
      expect(onSubmit).toHaveBeenCalledWith({
        fileList: [],
        query: "@信息提取 提取这份文件的字段",
      });
    });
  });

  async function selectDraftScene() {
    getEffectiveCatalog.mockResolvedValueOnce({
      domains: [
        {
          id: "d",
          name: "文档",
          capabilities: [
            {
              id: "c",
              name: "提取",
              scenarios: [
                { id: "s", name: "字段", prompt_draft: "提取字段" },
                { id: "other", name: "摘要", prompt_draft: "提取摘要" },
              ],
            },
          ],
        },
      ],
    });
    const onSubmit = vi.fn();
    const preset = vi.fn();
    render(
      <WelcomeCenterLayout
        greeting="你好"
        onSubmit={onSubmit}
        onScenarioPresetSubmit={preset}
      />,
    );
    const capability = await screen.findByRole("button", { name: "提取" });
    const scene = screen.getByRole("button", { name: "字段" });
    fireEvent.click(scene);
    const editor = screen.getByRole("textbox");
    function edit(text: string) {
      editor.childNodes[1].textContent = text;
      fireEvent.input(editor);
    }
    return { capability, scene, editor, edit, onSubmit, preset };
  }

  it.each(["scene", "capability", "undo"])(
    "clears an unchanged template on %s cancellation",
    async (action) => {
      const { scene, capability, edit } = await selectDraftScene();
      if (action === "undo") {
        edit("修改过");
        edit("提取字段");
      }
      fireEvent.click(action === "capability" ? capability : scene);
      expect(screen.queryByText("@提取")).toBeNull();
      expect(screen.getByRole("textbox")).toHaveValue("");
      expect(screen.getByRole("button", { name: "发送" })).toBeDisabled();
    },
  );

  it.each(["用户补充内容", " ", "\n"])(
    "keeps the capability and preset on scene deselection after adding %j",
    async (addition) => {
      const { scene, capability, edit, editor, onSubmit, preset } =
        await selectDraftScene();
      const draft = "提取字段" + addition;
      edit(draft);
      fireEvent.click(scene);
      expect(scene).toHaveAttribute("aria-pressed", "false");
      expect(capability).toHaveAttribute("aria-expanded", "true");
      expect(editor.textContent).toBe("@提取" + draft);
      fireEvent.click(screen.getByRole("button", { name: "发送" }));
      await waitFor(() =>
        expect(onSubmit).toHaveBeenCalledWith(
          expect.objectContaining({ query: "@提取 " + draft.trim() }),
        ),
      );
      expect(preset).toHaveBeenCalledWith("s");
    },
  );

  it.each(["collapse", "remove marker", "remove original marker"])(
    "releases resources but preserves text on %s",
    async (action) => {
      const { scene, capability, editor, edit, onSubmit, preset } =
        await selectDraftScene();
      const draft =
        action === "remove original marker" ? "提取字段" : "编辑内容";
      if (action !== "remove original marker") {
        edit(draft);
        fireEvent.click(scene);
      }
      if (action === "collapse") {
        fireEvent.click(capability);
        expect(screen.queryByLabelText("推荐场景")).toBeNull();
      } else {
        const range = document.createRange();
        range.setStart(editor.childNodes[1], 0);
        range.collapse(true);
        window.getSelection()?.removeAllRanges();
        window.getSelection()?.addRange(range);
        fireEvent.keyDown(editor, { key: "Backspace" });
      }
      expect(screen.getByRole("textbox")).toHaveValue(draft);
      fireEvent.click(screen.getByRole("button", { name: "发送" }));
      await waitFor(() =>
        expect(onSubmit).toHaveBeenCalledWith(
          expect.objectContaining({ query: draft }),
        ),
      );
      expect(preset).toHaveBeenCalledWith(null);
    },
  );

  it("restores the highlight without overwriting edits and replaces the binding for another scene", async () => {
    const { scene, editor, edit, preset } = await selectDraftScene();
    edit("自定义草稿");
    fireEvent.click(scene);
    fireEvent.click(scene);
    expect(scene).toHaveAttribute("aria-pressed", "true");
    expect(editor.textContent).toBe("@提取自定义草稿");
    fireEvent.click(scene);
    fireEvent.click(screen.getByRole("button", { name: "摘要" }));
    expect(editor.textContent).toBe("@提取提取摘要");
    fireEvent.click(screen.getByRole("button", { name: "发送" }));
    await waitFor(() => expect(preset).toHaveBeenCalledWith("other"));
  });

  it("uses the compact recommendation strip treatment in the three-level composer", async () => {
    getEffectiveCatalog.mockResolvedValueOnce({
      domains: [
        {
          id: "domain-a",
          name: "文档处理",
          capabilities: [
            {
              id: "capability-a",
              name: "信息提取",
              scenarios: [
                {
                  id: "scenario-a",
                  name: "提取字段",
                  prompt_draft: "提取",
                },
              ],
            },
          ],
        },
      ],
    });

    render(<WelcomeCenterLayout greeting="你好" onSubmit={vi.fn()} />);

    const capabilityRow = await screen.findByRole("group", { name: "能力" });
    const sceneStrip = screen.getByLabelText("推荐场景");
    const capabilityStyle = getComputedStyle(capabilityRow);
    const sceneStyle = getComputedStyle(sceneStrip);

    expect(capabilityStyle.borderTopStyle).toBe("none");
    expect(sceneStyle.minHeight).toBe("44px");
    expect(sceneStyle.marginBottom).toBe("0px");
    expect(sceneStyle.borderBottomStyle).toBe("solid");
    expect(sceneStyle.borderLeftStyle).toBe("none");
    expect(sceneStyle.borderRightStyle).toBe("none");
    expect(sceneStyle.borderTopLeftRadius).toBe("12px");
    expect(sceneStyle.borderTopRightRadius).toBe("12px");
  });

  it("keeps domain segments rounded and uses 16px corners on both preset levels", async () => {
    getEffectiveCatalog.mockResolvedValueOnce({
      domains: [
        {
          id: "domain-a",
          name: "文档处理",
          capabilities: [
            {
              id: "capability-a",
              name: "信息提取",
              scenarios: [
                {
                  id: "scenario-a",
                  name: "提取字段",
                  prompt_draft: "提取",
                },
              ],
            },
          ],
        },
        {
          id: "domain-b",
          name: "数据分析",
          capabilities: [
            {
              id: "b",
              name: "统计",
              scenarios: [{ id: "s", name: "计数", prompt_draft: "计数" }],
            },
          ],
        },
      ],
    });

    render(<WelcomeCenterLayout greeting="你好" onSubmit={vi.fn()} />);

    const domainSelector = await screen.findByRole("tablist", {
      name: "能力域",
    });
    const domainTrack = domainSelector.querySelector(
      ".scenario-preset-domain-track",
    );
    const activeDomain = screen.getByRole("tab", { name: "文档处理" });
    const capability = screen.getByRole("button", { name: "信息提取" });
    const scene = screen.getByRole("button", { name: "提取字段" });

    expect(domainSelector).toHaveClass("scenario-preset-domain-selector");
    expect(domainTrack).toBeInTheDocument();
    expect(getComputedStyle(domainSelector).justifyContent).toBe("center");
    expect(getComputedStyle(domainTrack as Element).borderTopLeftRadius).toBe(
      "999px",
    );
    expect(getComputedStyle(activeDomain).height).toBe("32px");
    expect(getComputedStyle(activeDomain).borderTopLeftRadius).toBe("999px");
    for (const button of [capability, scene]) {
      const style = getComputedStyle(button);
      expect(style.borderTopLeftRadius).toBe("16px");
      expect(style.borderTopRightRadius).toBe("16px");
      expect(style.borderBottomLeftRadius).toBe("16px");
      expect(style.borderBottomRightRadius).toBe("16px");
    }
  });

  it("collapses after selection and capability changes, and hides the toggle when scenes fit", async () => {
    const height = vi.spyOn(HTMLElement.prototype, "scrollHeight", "get");
    height.mockReturnValue(60);
    getEffectiveCatalog.mockResolvedValueOnce({
      domains: [
        {
          id: "domain",
          name: "文档处理",
          capabilities: ["提取", "撰写", "总结"].map((name) => ({
            id: name,
            name,
            scenarios: ["合同", "发票"].map((item) => ({
              id: name + item,
              name: name + item,
              prompt_draft: item,
            })),
          })),
        },
      ],
    });
    render(<WelcomeCenterLayout onSubmit={vi.fn()} />);
    const toggle = await screen.findByRole("button", { name: "更多" });
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(screen.getByRole("button", { name: "提取发票" }));
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByRole("button", { name: "提取发票" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    fireEvent.click(toggle);
    fireEvent.click(screen.getByRole("button", { name: "撰写" }));
    expect(screen.getByRole("button", { name: "更多" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
    height.mockReturnValue(0);
    fireEvent.click(screen.getByRole("button", { name: "总结" }));
    expect(screen.queryByRole("button", { name: "更多" })).toBeNull();
  });

  it("does not render an empty recommendation strip when the capability has no scenes", async () => {
    getEffectiveCatalog.mockResolvedValueOnce({
      domains: [
        {
          id: "domain-a",
          name: "文档处理",
          capabilities: [
            {
              id: "capability-a",
              name: "信息提取",
              scenarios: [],
            },
          ],
        },
      ],
    });

    render(<WelcomeCenterLayout greeting="你好" onSubmit={vi.fn()} />);

    await waitFor(() => expect(screen.queryByLabelText("加载场景")).toBeNull());
    expect(screen.queryByText("信息提取")).toBeNull();
    expect(screen.queryByLabelText("推荐场景")).not.toBeInTheDocument();
  });

  it("uses the conversation palette for the selected domain and secondary controls", async () => {
    getEffectiveCatalog.mockResolvedValueOnce({
      domains: [
        {
          id: "domain-a",
          name: "文档处理",
          capabilities: [
            {
              id: "capability-a",
              name: "信息提取",
              scenarios: [
                {
                  id: "scenario-a",
                  name: "提取字段",
                  prompt_draft: "提取",
                },
              ],
            },
          ],
        },
      ],
    });

    render(<WelcomeCenterLayout greeting="你好" onSubmit={vi.fn()} />);

    const capability = await screen.findByRole("button", { name: "信息提取" });
    const scene = screen.getByRole("button", { name: "提取字段" });
    const selector = capability.closest(".scenario-preset-selector");
    const selectorStyle = getComputedStyle(selector as Element);
    expect(screen.queryByLabelText("能力域")).toBeNull();
    expect(capability).toHaveClass("is-active");
    expect(scene).not.toHaveClass("is-active");
    expect(selectorStyle.getPropertyValue("--segment-track-bg").trim()).toBe(
      "#EDF1F7",
    );
    expect(selectorStyle.getPropertyValue("--segment-active-bg").trim()).toBe(
      "#FFFFFF",
    );
    expect(selectorStyle.getPropertyValue("--segment-active-text").trim()).toBe(
      "#2957DC",
    );
    expect(selectorStyle.getPropertyValue("--chip-active-bg").trim()).toBe(
      "#EEF3FF",
    );
    expect(selectorStyle.getPropertyValue("--chip-active-text").trim()).toBe(
      "#2854DB",
    );
    expect(selectorStyle.getPropertyValue("--chip-active-border").trim()).toBe(
      DESIGN_TOKENS.colorPrimary,
    );
    expect(
      selectorStyle.getPropertyValue("--chip-active-hover-bg").trim(),
    ).toBe("#DFE9FF");
    expect(selectorStyle.getPropertyValue("--chip-bg").trim()).toBe("#FFFFFF");
  });

  it("left-aligns capability pills and matches scene button sizing", async () => {
    getEffectiveCatalog.mockResolvedValueOnce({
      domains: [
        {
          id: "domain-a",
          name: "文档处理",
          capabilities: [
            {
              id: "capability-a",
              name: "信息提取",
              scenarios: [
                {
                  id: "scenario-a",
                  name: "提取字段",
                  prompt_draft: "提取",
                },
              ],
            },
          ],
        },
      ],
    });

    render(<WelcomeCenterLayout greeting="你好" onSubmit={vi.fn()} />);

    const capability = await screen.findByRole("button", { name: "信息提取" });
    const scene = screen.getByRole("button", { name: "提取字段" });

    const row = getComputedStyle(screen.getByRole("group", { name: "能力" }));
    expect(row.justifyContent).toBe("flex-start");
    expect(row.getPropertyValue("--chip-active-bg").trim()).toBe(
      DESIGN_TOKENS.colorPrimary,
    );
    expect(row.getPropertyValue("--chip-active-text").trim()).toBe("#FFFFFF");
    expect(capability.querySelector("svg")).toBeNull();
    for (const button of [capability, scene]) {
      const style = getComputedStyle(button);
      expect(style.height).toBe("28px");
      expect(style.fontSize).toBe("13px");
      expect(style.paddingLeft).toBe("12px");
      expect(style.paddingRight).toBe("12px");
    }
  });

  it("opens the shared labelled skill menu and selects a matching skill by click", () => {
    const onChange = vi.fn();

    render(
      <WelcomeCenterLayout
        greeting="你好"
        onSubmit={vi.fn()}
        skillMentions={{
          items: skills,
          selected: [],
          onOpen: vi.fn(),
          onChange,
        }}
      />,
    );

    const input = screen.getByRole("textbox");
    setTokenEditorValue(input, "请用 @br");

    expect(
      screen.getByRole("listbox", { name: "可用上下文引用" }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("option", { name: /browser/ }));

    expect(onChange).toHaveBeenCalledWith([skills[0]]);
    expect(input.textContent).toBe("请用 @browser ");
  });

  it("anchors the context-reference menu below the complete new-conversation card", () => {
    render(
      <WelcomeCenterLayout
        greeting="你好"
        onSubmit={vi.fn()}
        skillMentions={{
          items: skills,
          selected: [],
          onOpen: vi.fn(),
          onChange: vi.fn(),
        }}
      />,
    );

    const input = screen.getByRole("textbox");
    setTokenEditorValue(input, "@");
    const menu = document.getElementById("context-reference-menu");

    expect(menu?.parentElement).toBe(input.closest(".welcome-input-card"));
    expect(menu).toHaveStyle({
      top: "calc(100% + 8px)",
    });
    expect(menu).not.toHaveStyle({
      bottom: "calc(100% + 8px)",
    });
  });

  it("selects a matching skill with Enter without submitting", () => {
    const onChange = vi.fn();
    const onSubmit = vi.fn();

    render(
      <WelcomeCenterLayout
        greeting="你好"
        onSubmit={onSubmit}
        skillMentions={{
          items: skills,
          selected: [],
          onOpen: vi.fn(),
          onChange,
        }}
      />,
    );

    const input = screen.getByRole("textbox");
    setTokenEditorValue(input, "@BU");
    fireEvent.keyDown(input, { key: "Enter" });

    expect(onChange).toHaveBeenCalledWith([skills[1]]);
    expect(onSubmit).not.toHaveBeenCalled();
    expect(input.textContent).toBe("@Build ");
  });

  it("allows editing the skill query while the skill menu is open", () => {
    render(
      <WelcomeCenterLayout
        greeting="你好"
        onSubmit={vi.fn()}
        skillMentions={{
          items: skills,
          selected: [],
          onOpen: vi.fn(),
          onChange: vi.fn(),
        }}
      />,
    );

    const input = screen.getByRole("textbox");
    setTokenEditorValue(input, "@br");
    const event = createEvent.keyDown(input, { key: "Backspace" });
    fireEvent(input, event);

    expect(event.defaultPrevented).toBe(false);
  });

  it("does not submit while a loading skill menu is open", () => {
    const onSubmit = vi.fn();

    render(
      <WelcomeCenterLayout
        greeting="你好"
        onSubmit={onSubmit}
        skillMentions={{
          items: [],
          selected: [],
          loading: true,
          onOpen: vi.fn(),
          onChange: vi.fn(),
        }}
      />,
    );

    const input = screen.getByRole("textbox");
    setTokenEditorValue(input, "@missing");
    const event = createEvent.keyDown(input, { key: "Enter" });
    fireEvent(input, event);

    expect(event.defaultPrevented).toBe(true);
    expect(onSubmit).not.toHaveBeenCalled();
    expect(input.textContent).toBe("@missing");
  });

  it("preserves Enter during IME composition while a matching skill menu is open", () => {
    const onChange = vi.fn();
    const onSubmit = vi.fn();

    render(
      <WelcomeCenterLayout
        greeting="你好"
        onSubmit={onSubmit}
        skillMentions={{
          items: skills,
          selected: [],
          onOpen: vi.fn(),
          onChange,
        }}
      />,
    );

    const input = screen.getByRole("textbox");
    setTokenEditorValue(input, "@br");
    const event = createEvent.keyDown(input, {
      key: "Enter",
      isComposing: true,
    });
    fireEvent(input, event);

    expect(event.defaultPrevented).toBe(false);
    expect(onChange).not.toHaveBeenCalled();
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("awaits beforeSubmit before sending and clearing the welcome input", async () => {
    const onSubmit = vi.fn();
    let resolveBeforeSubmit!: (result: boolean) => void;
    const beforeSubmit = vi.fn(
      () =>
        new Promise<boolean>((resolve) => {
          resolveBeforeSubmit = resolve;
        }),
    );

    render(
      <WelcomeCenterLayout
        greeting="你好"
        onSubmit={onSubmit}
        beforeSubmit={beforeSubmit}
      />,
    );

    const input = screen.getByRole("textbox");
    fireEvent.change(input, { target: { value: "hello" } });
    fireEvent.click(screen.getByRole("button", { name: "发送" }));

    expect(beforeSubmit).toHaveBeenCalledTimes(1);
    expect(onSubmit).not.toHaveBeenCalled();
    expect(input).toHaveValue("hello");

    resolveBeforeSubmit(true);

    await waitFor(() => {
      expect(onSubmit).toHaveBeenCalledWith({ query: "hello", fileList: [] });
      expect(input).toHaveValue("");
    });
  });

  it("does not submit or clear the welcome input when beforeSubmit returns false", async () => {
    const onSubmit = vi.fn();
    const beforeSubmit = vi.fn().mockResolvedValue(false);

    render(
      <WelcomeCenterLayout
        greeting="你好"
        onSubmit={onSubmit}
        beforeSubmit={beforeSubmit}
      />,
    );

    const input = screen.getByRole("textbox");
    fireEvent.change(input, { target: { value: "hello" } });
    fireEvent.click(screen.getByRole("button", { name: "发送" }));

    await waitFor(() => expect(beforeSubmit).toHaveBeenCalledTimes(1));
    expect(onSubmit).not.toHaveBeenCalled();
    expect(input).toHaveValue("hello");
  });

  it("prevents duplicate sends while beforeSubmit is pending", async () => {
    const onSubmit = vi.fn();
    let resolveBeforeSubmit!: (result: boolean) => void;
    const beforeSubmit = vi.fn(
      () =>
        new Promise<boolean>((resolve) => {
          resolveBeforeSubmit = resolve;
        }),
    );

    render(
      <WelcomeCenterLayout
        greeting="你好"
        onSubmit={onSubmit}
        beforeSubmit={beforeSubmit}
      />,
    );

    const input = screen.getByRole("textbox");
    const sendButton = screen.getByRole("button", { name: "发送" });
    fireEvent.change(input, { target: { value: "hello" } });
    fireEvent.click(sendButton);
    fireEvent.click(sendButton);

    expect(beforeSubmit).toHaveBeenCalledTimes(1);
    expect(input).toBeDisabled();
    expect(sendButton).toBeDisabled();

    resolveBeforeSubmit(true);

    await waitFor(() => {
      expect(onSubmit).toHaveBeenCalledTimes(1);
    });
  });

  it("prevents duplicate sends while the submit handoff is pending", async () => {
    let resolveSubmit!: () => void;
    const onSubmit = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          resolveSubmit = resolve;
        }),
    );

    render(
      <WelcomeCenterLayout
        greeting="你好"
        onSubmit={onSubmit}
        beforeSubmit={vi.fn().mockResolvedValue(true)}
      />,
    );

    const input = screen.getByRole("textbox");
    const sendButton = screen.getByRole("button", { name: "发送" });
    fireEvent.change(input, { target: { value: "hello" } });
    fireEvent.click(sendButton);

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    await Promise.resolve();

    expect(input).toBeDisabled();
    expect(sendButton).toBeDisabled();
    fireEvent.click(sendButton);

    expect(onSubmit).toHaveBeenCalledTimes(1);

    resolveSubmit();
    await waitFor(() => expect(input).not.toBeDisabled());
  });

  it("does not submit or clear attachments that finish uploading during preflight", async () => {
    const onSubmit = vi.fn();
    let resolveBeforeSubmit!: (result: boolean) => void;
    let resolveUpload!: (result: { url: string; file_name: string }) => void;
    const beforeSubmit = vi.fn(
      () =>
        new Promise<boolean>((resolve) => {
          resolveBeforeSubmit = resolve;
        }),
    );
    mockedUploadFile.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveUpload = resolve;
        }),
    );

    render(
      <WelcomeCenterLayout
        greeting="你好"
        onSubmit={onSubmit}
        beforeSubmit={beforeSubmit}
      />,
    );

    fireEvent.change(screen.getByRole("textbox"), {
      target: { value: "hello" },
    });
    fireEvent.click(screen.getByRole("button", { name: "发送" }));

    const file = new File(["hello"], "later.txt", { type: "text/plain" });
    document.dispatchEvent(
      new CustomEvent("pasteFile", {
        detail: { file },
      }),
    );
    await waitFor(() =>
      expect(screen.getByText("later.txt")).toBeInTheDocument(),
    );

    resolveUpload({ url: "later.txt", file_name: "later.txt" });
    await waitFor(() =>
      expect(chatApi.filePreviewUrl).toHaveBeenCalledWith("later.txt"),
    );

    resolveBeforeSubmit(true);
    await waitFor(() => {
      expect(onSubmit).toHaveBeenCalledWith({ query: "hello", fileList: [] });
      expect(screen.getByText("later.txt")).toBeInTheDocument();
    });
  });
});
it("disables sending while the expert binding is saving", () => {
  cleanup();
  getEffectiveCatalog.mockResolvedValue({ domains: [] });
  render(<WelcomeCenterLayout onSubmit={vi.fn()} disabled />);
  expect(screen.getByRole("textbox")).toBeDisabled();
});

it("restores rejected expert draft text and attachment references in the welcome composer", async () => {
  cleanup();
  getEffectiveCatalog.mockResolvedValue({ domains: [] });
  render(<WelcomeCenterLayout onSubmit={vi.fn()} />);
  fireEvent(
    document,
    new CustomEvent("agentscope-runtime:set-input-content", {
      detail: {
        content: "恢复草稿",
        fileList: [
          { uid: "a", name: "保留附件.txt", response: { url: "ref" } },
        ],
      },
    }),
  );
  expect(
    screen
      .getAllByRole("textbox")
      .find((element) => element.tagName === "TEXTAREA"),
  ).toHaveValue("恢复草稿");
  expect(screen.getByText("保留附件.txt")).toBeInTheDocument();
  cleanup();
});

it("clears restored interaction metadata when editing a rejected draft", async () => {
  cleanup();
  getEffectiveCatalog.mockResolvedValue({ domains: [] });
  const onSubmit = vi.fn();
  render(<WelcomeCenterLayout onSubmit={onSubmit} />);
  fireEvent(
    document,
    new CustomEvent("agentscope-runtime:set-input-content", {
      detail: {
        content: "恢复草稿",
        biz_params: { plan_interaction_response: { decision: "approve" } },
      },
    }),
  );
  fireEvent.change(screen.getByRole("textbox"), {
    target: { value: "新的普通消息" },
  });
  fireEvent.click(screen.getByRole("button", { name: "发送" }));
  await waitFor(() =>
    expect(onSubmit).toHaveBeenCalledWith({
      query: "新的普通消息",
      fileList: [],
    }),
  );
  cleanup();
});

it("restores a rejected draft when welcome mounts after the restore event", () => {
  cleanup();
  getEffectiveCatalog.mockResolvedValue({ domains: [] });
  render(
    <WelcomeCenterLayout
      onSubmit={vi.fn()}
      restoreDraft={{
        content: "visible rejected draft",
        fileList: [
          { uid: "a", name: "visible-file.txt", response: { url: "ref" } },
        ],
      }}
    />,
  );
  expect(screen.getByRole("textbox")).toHaveValue("visible rejected draft");
  expect(screen.getByText("visible-file.txt")).toBeInTheDocument();
  cleanup();
});

it("keeps a restored draft when the rejected submission finishes", async () => {
  cleanup();
  getEffectiveCatalog.mockResolvedValue({ domains: [] });
  let finishSubmit!: () => void;
  const onSubmit = vi.fn(
    () => new Promise<void>((resolve) => (finishSubmit = resolve)),
  );
  const { rerender } = render(<WelcomeCenterLayout onSubmit={onSubmit} />);
  fireEvent.change(screen.getByRole("textbox"), {
    target: { value: "rejected during submit" },
  });
  fireEvent.click(screen.getByRole("button", { name: "发送" }));
  await waitFor(() => expect(onSubmit).toHaveBeenCalled());
  rerender(
    <WelcomeCenterLayout
      onSubmit={onSubmit}
      restoreDraft={{
        content: "rejected during submit",
        fileList: [
          { uid: "a", name: "retained.txt", response: { url: "ref" } },
        ],
      }}
    />,
  );
  finishSubmit();
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "发送" })).not.toBeDisabled(),
  );
  expect(screen.getByRole("textbox")).toHaveValue("rejected during submit");
  expect(screen.getByText("retained.txt")).toBeInTheDocument();
  cleanup();
});

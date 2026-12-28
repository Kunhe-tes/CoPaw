import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ModelSelector from ".";
import { getModelIcon } from "./modelIcon";
import { useChatModelSelectionStore } from "../../../stores/chatModelSelectionStore";
import { useChatModelThinkingSettingsStore } from "../../../stores/chatModelThinkingSettingsStore";
import type {
  ChatModelSelection,
  ChatModelThinkingSettings,
  ChatModelThinkingSettingsUpdate,
  ProviderInfo,
} from "../../../api/types";

const mocks = vi.hoisted(() => ({
  loadModelData: vi.fn(),
  getChatModelSelection: vi.fn(),
  updateChatModelSelection: vi.fn(),
  getChatModelThinkingSettings: vi.fn(),
  updateChatModelThinkingSettings: vi.fn(),
  messageError: vi.fn(),
}));

const providerFixture: ProviderInfo[] = [
  {
    id: "openai",
    name: "OpenAI",
    api_key_prefix: "",
    chat_model: "OpenAIChatModel",
    models: [
      {
        id: "gpt-5",
        name: "GPT-5",
        supports_multimodal: false,
        supports_image: false,
        supports_video: false,
      },
    ],
    extra_models: [],
    is_custom: false,
    is_local: false,
    support_model_discovery: false,
    support_connection_check: false,
    freeze_url: false,
    require_api_key: false,
    api_key: "key",
    base_url: "https://api.openai.test",
    model_configs: {
      "gpt-5": {
        supports_enable_thinking: true,
        supported_reasoning_efforts: ["low", "high", "max"],
        enable_thinking: true,
        reasoning_effort: null,
      },
    },
  },
  {
    id: "dashscope",
    name: "DashScope",
    api_key_prefix: "",
    chat_model: "OpenAIChatModel",
    models: [
      {
        id: "qwen-max",
        name: "Qwen Max",
        supports_multimodal: false,
        supports_image: false,
        supports_video: false,
      },
    ],
    extra_models: [],
    is_custom: false,
    is_local: false,
    support_model_discovery: false,
    support_connection_check: false,
    freeze_url: false,
    require_api_key: false,
    api_key: "key",
    base_url: "https://dashscope.test",
    model_configs: {
      "qwen-max": {
        supports_enable_thinking: false,
        supported_reasoning_efforts: ["low", "max"],
        enable_thinking: false,
        default_reasoning_effort: "max",
      },
    },
  },
  {
    id: "plain",
    name: "Plain Provider",
    api_key_prefix: "",
    chat_model: "OpenAIChatModel",
    models: [
      {
        id: "plain-model",
        name: "Plain Model",
        supports_multimodal: false,
        supports_image: false,
        supports_video: false,
      },
    ],
    extra_models: [],
    is_custom: false,
    is_local: false,
    support_model_discovery: false,
    support_connection_check: false,
    freeze_url: false,
    require_api_key: false,
    api_key: "key",
    base_url: "https://plain.test",
    model_configs: {
      "plain-model": {
        supports_enable_thinking: false,
        supported_reasoning_efforts: [],
        enable_thinking: false,
        reasoning_effort: null,
      },
    },
  },
];

let activeModel = { provider_id: "openai", model: "gpt-5" };
const savedThinking = new Map<string, ChatModelThinkingSettings>();

function defaultThinkingFor(
  providerId: string,
  modelId: string,
): ChatModelThinkingSettings {
  const config = providerFixture.find((provider) => provider.id === providerId)
    ?.model_configs?.[modelId];
  if (!config) {
    return { enable_thinking: null, reasoning_effort: null };
  }
  const supported = config.supported_reasoning_efforts ?? [];
  const rawEffort =
    config.default_reasoning_effort ?? config.reasoning_effort ?? null;
  return {
    enable_thinking: config.supports_enable_thinking
      ? config.enable_thinking
      : null,
    reasoning_effort:
      rawEffort !== null && supported.includes(rawEffort) ? rawEffort : null,
  };
}

vi.mock("antd", () => ({
  Button: ({
    children,
    ...props
  }: React.ButtonHTMLAttributes<HTMLButtonElement>) => (
    <button {...props}>{children}</button>
  ),
  Dropdown: ({
    children,
    dropdownRender,
    open,
    onOpenChange,
  }: {
    children: React.ReactNode;
    dropdownRender: () => React.ReactNode;
    open?: boolean;
    onOpenChange?: (next: boolean) => void;
  }) => (
    <>
      <div
        data-testid="model-selector-trigger"
        data-open={open ? "true" : "false"}
        onClick={() => onOpenChange?.(!open)}
      >
        {children}
      </div>
      {open ? dropdownRender() : null}
    </>
  ),
  Select: ({
    onChange,
    options,
  }: {
    onChange: (value: string) => void;
    options: Array<{ value: string; label: string }>;
  }) => (
    <select onChange={(event) => onChange(event.target.value)}>
      {options.map((option) => (
        <option key={option.value} value={option.value}>
          {option.label}
        </option>
      ))}
    </select>
  ),
  Spin: () => <span>loading</span>,
  Switch: ({
    checked,
    onChange,
    disabled,
  }: {
    checked: boolean;
    onChange: (next: boolean) => void;
    disabled?: boolean;
  }) => (
    <button
      aria-checked={checked}
      disabled={disabled}
      role="switch"
      onClick={() => onChange(!checked)}
    />
  ),
  Tooltip: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));

vi.mock("@ant-design/icons", () => ({
  CheckOutlined: () => <span />,
  LoadingOutlined: () => <span />,
  RightOutlined: () => <span />,
}));

vi.mock("@agentscope-ai/icons", () => ({
  SparkDownLine: () => <span />,
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (_key: string, fallback?: string) => fallback || _key,
  }),
}));

vi.mock("react-router-dom", () => ({
  useLocation: () => ({ pathname: "/chat/chat-1" }),
}));

vi.mock("../../../hooks/useAppMessage", () => ({
  useAppMessage: () => ({ message: { error: mocks.messageError } }),
}));

vi.mock("../../../api/modules/chat", () => ({
  chatApi: {
    getChatModelSelection: mocks.getChatModelSelection,
    updateChatModelSelection: mocks.updateChatModelSelection,
    getChatModelThinkingSettings: mocks.getChatModelThinkingSettings,
    updateChatModelThinkingSettings: mocks.updateChatModelThinkingSettings,
  },
}));

vi.mock("../../../stores/providerModelStore", () => ({
  useProviderModelStore: (
    selector: (state: Record<string, unknown>) => unknown,
  ) =>
    selector({
      providers: providerFixture,
      activeModels: { active_llm: activeModel },
      loading: false,
      loadModelData: mocks.loadModelData,
    }),
}));

describe("ModelSelector", () => {
  afterEach(cleanup);

  const renderOpen = (
    props: {
      chatId?: string | null;
      onEnsureChatId?: () => Promise<string | null>;
    } = { chatId: "chat-1" },
  ) => {
    render(<ModelSelector {...props} />);
    fireEvent.click(screen.getByTestId("model-selector-trigger"));
  };

  beforeEach(() => {
    activeModel = { provider_id: "openai", model: "gpt-5" };
    providerFixture[0].model_configs!["gpt-5"] = {
      supports_enable_thinking: true,
      supported_reasoning_efforts: ["low", "high", "max"],
      enable_thinking: true,
      reasoning_effort: null,
    };
    useChatModelSelectionStore.getState().reset();
    useChatModelThinkingSettingsStore.getState().reset();
    savedThinking.clear();
    mocks.loadModelData.mockReset();
    mocks.loadModelData.mockResolvedValue({
      providers: providerFixture,
      activeModels: { active_llm: activeModel },
    });
    mocks.getChatModelSelection.mockReset();
    mocks.getChatModelSelection.mockResolvedValue({ model_selection: null });
    mocks.updateChatModelSelection.mockReset();
    mocks.updateChatModelSelection.mockImplementation(
      async (_chatId: string, selection: ChatModelSelection) => ({
        model_selection: selection,
      }),
    );
    mocks.getChatModelThinkingSettings.mockReset();
    mocks.getChatModelThinkingSettings.mockImplementation(
      async (chatId: string, providerId: string, modelId: string) => {
        const key = `${chatId}:${providerId}:${modelId}`;
        const saved = savedThinking.has(key);
        return {
          provider_id: providerId,
          model: modelId,
          settings: saved
            ? savedThinking.get(key)!
            : defaultThinkingFor(providerId, modelId),
          saved,
        };
      },
    );
    mocks.updateChatModelThinkingSettings.mockReset();
    mocks.updateChatModelThinkingSettings.mockImplementation(
      async (chatId: string, update: ChatModelThinkingSettingsUpdate) => {
        const key = `${chatId}:${update.provider_id}:${update.model}`;
        const base =
          savedThinking.get(key) ??
          defaultThinkingFor(update.provider_id, update.model);
        const next: ChatModelThinkingSettings = { ...base };
        if (Object.prototype.hasOwnProperty.call(update, "enable_thinking")) {
          next.enable_thinking = update.enable_thinking ?? null;
        }
        if (Object.prototype.hasOwnProperty.call(update, "reasoning_effort")) {
          next.reasoning_effort = update.reasoning_effort ?? null;
        }
        savedThinking.set(key, next);
        return {
          provider_id: update.provider_id,
          model: update.model,
          settings: next,
          saved: true,
        };
      },
    );
    mocks.messageError.mockReset();
  });

  it.each([
    ["deepseek-v4-flash", "/icons/providers/deepseek.svg"],
    ["MiniMax-M3", "/icons/providers/minimax.svg"],
    ["Qwen/Qwen3.6-27B", "/icons/providers/qwen.svg"],
    ["Pro/zai-org/GLM-5.1", "/icons/providers/glm.svg"],
  ])("maps %s to its built-in model icon", (modelId, expectedIcon) => {
    expect(getModelIcon(modelId, "openai")).toBe(expectedIcon);
  });

  it("falls back to the provider icon for an unknown model", () => {
    expect(getModelIcon("custom-model", "openai")).toBe(
      "/icons/providers/openai.png",
    );
  });

  it("renders every model with its provider and display-name metadata", () => {
    renderOpen();

    expect(screen.getByRole("button", { name: /gpt-5/i })).toBeInTheDocument();
    expect(screen.getByText("OpenAI · GPT-5")).toBeInTheDocument();
    expect(screen.getByText("DashScope · Qwen Max")).toBeInTheDocument();
  });

  it("shows declared efforts without selecting or persisting one until the user chooses", () => {
    renderOpen();

    expect(screen.getByRole("button", { name: "低" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "高" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "极高" })).toBeInTheDocument();
    expect(screen.getByText("请选择思考强度")).toBeInTheDocument();
    expect(mocks.updateChatModelThinkingSettings).not.toHaveBeenCalled();
  });

  it("persists the selected reasoning effort for the current Chat model", async () => {
    renderOpen();
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "高" })).toBeEnabled(),
    );

    fireEvent.click(screen.getByRole("button", { name: "高" }));

    await waitFor(() =>
      expect(mocks.updateChatModelThinkingSettings).toHaveBeenCalledWith(
        "chat-1",
        {
          provider_id: "openai",
          model: "gpt-5",
          reasoning_effort: "high",
        },
      ),
    );
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "高" })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
  });

  it("persists switch changes without clearing the saved effort", async () => {
    providerFixture[0].model_configs!["gpt-5"]!.default_reasoning_effort =
      "high";
    renderOpen();
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "高" })).toBeEnabled(),
    );

    fireEvent.click(screen.getByRole("switch"));

    await waitFor(() =>
      expect(mocks.updateChatModelThinkingSettings).toHaveBeenCalledWith(
        "chat-1",
        {
          provider_id: "openai",
          model: "gpt-5",
          enable_thinking: false,
        },
      ),
    );
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "高" })).toBeDisabled(),
    );
    expect(screen.getByRole("button", { name: "高" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );

    fireEvent.click(screen.getByRole("switch"));
    await waitFor(() =>
      expect(mocks.updateChatModelThinkingSettings).toHaveBeenLastCalledWith(
        "chat-1",
        {
          provider_id: "openai",
          model: "gpt-5",
          enable_thinking: true,
        },
      ),
    );
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "高" })).toBeEnabled(),
    );
    expect(screen.getByRole("button", { name: "高" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("keeps the selector open after changing the reasoning effort", async () => {
    renderOpen();
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "高" })).toBeEnabled(),
    );

    fireEvent.click(screen.getByRole("button", { name: "高" }));

    await waitFor(() =>
      expect(screen.getByTestId("model-selector-trigger")).toHaveAttribute(
        "data-open",
        "true",
      ),
    );
  });

  it("keeps the selector open after changing thinking mode", async () => {
    renderOpen();
    await waitFor(() => expect(screen.getByRole("switch")).toBeEnabled());

    fireEvent.click(screen.getByRole("switch"));

    await waitFor(() =>
      expect(screen.getByTestId("model-selector-trigger")).toHaveAttribute(
        "data-open",
        "true",
      ),
    );
  });

  it("prevents concurrent model configuration updates while one is saving", async () => {
    let resolveUpdate!: (view: {
      provider_id: string;
      model: string;
      settings: ChatModelThinkingSettings;
      saved: boolean;
    }) => void;
    mocks.updateChatModelThinkingSettings.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveUpdate = resolve;
        }),
    );
    renderOpen();
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "低" })).toBeEnabled(),
    );

    fireEvent.click(screen.getByRole("button", { name: "高" }));

    await waitFor(() =>
      expect(screen.getByRole("button", { name: "低" })).toBeDisabled(),
    );
    expect(screen.getByRole("button", { name: /qwen-max/i })).toBeDisabled();

    resolveUpdate({
      provider_id: "openai",
      model: "gpt-5",
      settings: { enable_thinking: true, reasoning_effort: "high" },
      saved: true,
    });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "低" })).toBeEnabled(),
    );
  });

  it("keeps a selected effort visible but disabled while thinking is off", async () => {
    providerFixture[0].model_configs!["gpt-5"] = {
      supports_enable_thinking: true,
      supported_reasoning_efforts: ["low", "high"],
      enable_thinking: false,
      default_reasoning_effort: "high",
    };
    renderOpen();

    await waitFor(() =>
      expect(screen.getByRole("button", { name: "高" })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
    expect(screen.getByRole("button", { name: "高" })).toBeDisabled();
    expect(screen.getByText("平衡推理效果与速度")).toBeInTheDocument();
  });

  it("shows only effort controls for a reasoning-only model", async () => {
    activeModel = { provider_id: "dashscope", model: "qwen-max" };
    renderOpen();

    await waitFor(() =>
      expect(screen.getByRole("button", { name: "低" })).toBeEnabled(),
    );
    expect(screen.queryByText("思考模式")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "极高" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("does not render a configuration region for a model without thinking capabilities", () => {
    activeModel = { provider_id: "plain", model: "plain-model" };
    renderOpen();

    expect(screen.queryByText("模型配置")).not.toBeInTheDocument();
    expect(screen.queryByText("思考模式")).not.toBeInTheDocument();
  });

  it("shows a saved state that differs from the model default without a manual switch", async () => {
    providerFixture[0].model_configs!["gpt-5"] = {
      supports_enable_thinking: false,
      supported_reasoning_efforts: ["low"],
      enable_thinking: false,
      default_enable_thinking: true,
    };
    savedThinking.set("chat-1:openai:gpt-5", {
      enable_thinking: false,
      reasoning_effort: "low",
    });
    renderOpen();

    await waitFor(() =>
      expect(screen.getByRole("button", { name: "低" })).toBeDisabled(),
    );
    expect(screen.getByRole("button", { name: "低" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.queryByRole("switch")).not.toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: "使用模型当前的默认思考状态" }),
    );
    await waitFor(() =>
      expect(mocks.updateChatModelThinkingSettings).toHaveBeenCalledWith(
        "chat-1",
        {
          provider_id: "openai",
          model: "gpt-5",
          enable_thinking: true,
        },
      ),
    );
  });

  it("selects the tenant active model as an explicit Chat selection", async () => {
    renderOpen();

    fireEvent.click(screen.getByRole("button", { name: /gpt-5/i }));

    await waitFor(() =>
      expect(mocks.updateChatModelSelection).toHaveBeenCalledWith("chat-1", {
        provider_id: "openai",
        model: "gpt-5",
      }),
    );
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /gpt-5/i })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
  });

  it("persists a selected model for the current Chat and refreshes its runtime configuration", async () => {
    renderOpen();

    fireEvent.click(screen.getByRole("button", { name: /qwen-max/i }));

    await waitFor(() =>
      expect(mocks.updateChatModelSelection).toHaveBeenCalledWith("chat-1", {
        provider_id: "dashscope",
        model: "qwen-max",
      }),
    );
    expect(mocks.loadModelData).toHaveBeenCalledWith({ scope: "effective" });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /qwen-max/i })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
  });

  it("keeps the selector open after changing the model", async () => {
    renderOpen();

    fireEvent.click(screen.getByRole("button", { name: /qwen-max/i }));

    await waitFor(() =>
      expect(screen.getByTestId("model-selector-trigger")).toHaveAttribute(
        "data-open",
        "true",
      ),
    );
  });

  it("keeps selection successful when the post-save refresh fails", async () => {
    renderOpen();
    await waitFor(() => expect(mocks.loadModelData).toHaveBeenCalled());
    mocks.loadModelData.mockRejectedValueOnce(new Error("refresh failed"));
    const dispatchSpy = vi
      .spyOn(window, "dispatchEvent")
      .mockImplementation(() => true);

    fireEvent.click(screen.getByRole("button", { name: /qwen-max/i }));

    await waitFor(() =>
      expect(mocks.updateChatModelSelection).toHaveBeenCalledWith("chat-1", {
        provider_id: "dashscope",
        model: "qwen-max",
      }),
    );
    await waitFor(() =>
      expect(dispatchSpy).toHaveBeenCalledWith(
        expect.objectContaining({ type: "model-switched" }),
      ),
    );
    expect(mocks.messageError).not.toHaveBeenCalled();
    dispatchSpy.mockRestore();
  });

  it("restores the last successful selection and reports an error when saving fails", async () => {
    mocks.updateChatModelSelection.mockRejectedValueOnce(
      new Error("save failed"),
    );
    renderOpen();

    fireEvent.click(screen.getByRole("button", { name: /qwen-max/i }));

    await waitFor(() =>
      expect(mocks.messageError).toHaveBeenCalledWith("save failed"),
    );
    expect(screen.getByRole("button", { name: /gpt-5/i })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByRole("button", { name: /qwen-max/i })).toHaveAttribute(
      "aria-pressed",
      "false",
    );
  });

  it("restores the previous explicit selection when switching fails", async () => {
    mocks.getChatModelSelection.mockResolvedValue({
      model_selection: { provider_id: "dashscope", model: "qwen-max" },
    });
    mocks.updateChatModelSelection.mockRejectedValueOnce(
      new Error("switch failed"),
    );
    renderOpen();

    await waitFor(() =>
      expect(screen.getByRole("button", { name: /qwen-max/i })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
    fireEvent.click(screen.getByRole("button", { name: /gpt-5/i }));

    await waitFor(() =>
      expect(mocks.messageError).toHaveBeenCalledWith("switch failed"),
    );
    expect(screen.getByRole("button", { name: /qwen-max/i })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByRole("button", { name: /gpt-5/i })).toHaveAttribute(
      "aria-pressed",
      "false",
    );
  });

  it("clears Chat model caches when the authenticated identity is cleared", () => {
    useChatModelSelectionStore.getState().setSelection("chat-1", {
      provider_id: "dashscope",
      model: "qwen-max",
    });
    useChatModelThinkingSettingsStore
      .getState()
      .setSettings("chat-1", "dashscope", "qwen-max", {
        enable_thinking: null,
        reasoning_effort: "low",
      });

    window.dispatchEvent(new Event("swe:auth-cleared"));

    expect(useChatModelSelectionStore.getState().selections).toEqual({});
    expect(useChatModelThinkingSettingsStore.getState().entries).toEqual({});
  });

  it("does not repopulate cleared model caches from an old request", async () => {
    let resolveSelection!: (value: {
      model_selection: ChatModelSelection;
    }) => void;
    mocks.getChatModelSelection.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveSelection = resolve;
        }),
    );
    const pending = useChatModelSelectionStore
      .getState()
      .loadSelection("chat-1");

    window.dispatchEvent(new Event("swe:auth-cleared"));
    resolveSelection({
      model_selection: { provider_id: "dashscope", model: "qwen-max" },
    });
    await pending;

    expect(useChatModelSelectionStore.getState().selections).toEqual({});
  });

  it("disables model cards while saving a Chat selection", async () => {
    let resolveSave!: (value: { model_selection: ChatModelSelection }) => void;
    mocks.updateChatModelSelection.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveSave = resolve;
        }),
    );
    renderOpen();

    fireEvent.click(screen.getByRole("button", { name: /qwen-max/i }));

    await waitFor(() =>
      expect(screen.getByRole("button", { name: /gpt-5/i })).toBeDisabled(),
    );
    expect(screen.getByRole("button", { name: /qwen-max/i })).toBeDisabled();

    resolveSave({
      model_selection: { provider_id: "dashscope", model: "qwen-max" },
    });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /gpt-5/i })).toBeEnabled(),
    );
  });

  it("uses the legacy model reasoning effort as a first-use default", async () => {
    providerFixture[0].model_configs!["gpt-5"] = {
      supports_enable_thinking: true,
      supported_reasoning_efforts: ["low", "high"],
      enable_thinking: true,
      default_reasoning_effort: null,
      reasoning_effort: "high",
    };
    renderOpen();

    await waitFor(() =>
      expect(screen.getByRole("button", { name: "高" })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
  });

  it("does not show a pending selection after switching Chats", async () => {
    let resolveSave!: (value: { model_selection: ChatModelSelection }) => void;
    mocks.updateChatModelSelection.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveSave = resolve;
        }),
    );
    const view = render(<ModelSelector chatId="chat-1" />);
    fireEvent.click(screen.getByTestId("model-selector-trigger"));
    fireEvent.click(screen.getByRole("button", { name: /qwen-max/i }));
    view.rerender(<ModelSelector chatId="chat-2" />);

    await waitFor(() =>
      expect(screen.getByTestId("model-selector-trigger")).toHaveTextContent(
        "GPT-5",
      ),
    );
    expect(screen.getByRole("button", { name: /qwen-max/i })).toHaveAttribute(
      "aria-pressed",
      "false",
    );
    expect(screen.getByRole("button", { name: /qwen-max/i })).toBeEnabled();

    resolveSave({
      model_selection: { provider_id: "dashscope", model: "qwen-max" },
    });
  });

  it.each(["selection", "thinking"] as const)(
    "keeps a draft %s save locked after the parent receives the Chat ID",
    async (kind) => {
      const request =
        kind === "selection"
          ? mocks.updateChatModelSelection
          : mocks.updateChatModelThinkingSettings;
      let finishSave!: () => void;
      request.mockImplementationOnce(
        (_id, change) =>
          new Promise((resolve) => {
            finishSave = () =>
              resolve(kind === "selection" ? { model_selection: change } : {});
          }),
      );
      let finishEnsure!: () => void;
      const ensureChatId = (onResolved: (id: string) => void) => {
        onResolved("chat-created");
        return new Promise<string>((resolve) => {
          finishEnsure = () => resolve("chat-created");
        });
      };
      const view = render(
        <ModelSelector chatId={null} onEnsureChatId={ensureChatId} />,
      );
      fireEvent.click(screen.getByTestId("model-selector-trigger"));
      const button = () =>
        screen.getByRole("button", {
          name: kind === "selection" ? /qwen-max/i : "高",
        });
      fireEvent.click(button());
      view.rerender(
        <ModelSelector chatId="chat-created" onEnsureChatId={ensureChatId} />,
      );

      expect(button()).toHaveAttribute("aria-pressed", "true");
      expect(button()).toBeDisabled();
      expect(screen.getByRole("button", { name: /gpt-5/i })).toBeDisabled();
      expect(request).not.toHaveBeenCalled();

      await act(async () => finishEnsure());
      expect(request).toHaveBeenCalledTimes(1);
      expect(request.mock.calls[0][0]).toBe("chat-created");
      expect(button()).toBeDisabled();
      fireEvent.click(screen.getByRole("button", { name: /gpt-5/i }));
      expect(mocks.updateChatModelSelection).toHaveBeenCalledTimes(
        kind === "selection" ? 1 : 0,
      );

      await act(async () => finishSave());
      expect(button()).toBeEnabled();
      expect(button()).toHaveAttribute("aria-pressed", "true");
    },
  );

  it.each(["selection", "thinking"] as const)(
    "preserves in-flight %s changes when another Chat finishes saving",
    async (kind) => {
      const request =
        kind === "selection"
          ? mocks.updateChatModelSelection
          : mocks.updateChatModelThinkingSettings;
      const finish = new Map<string, () => void>();
      request.mockImplementation(
        (id, change) =>
          new Promise((resolve) => {
            finish.set(id, () =>
              resolve(kind === "selection" ? { model_selection: change } : {}),
            );
          }),
      );
      const view = render(<ModelSelector chatId="chat-a" />);
      fireEvent.click(screen.getByTestId("model-selector-trigger"));
      const button = () =>
        screen.getByRole("button", {
          name: kind === "selection" ? /qwen-max/i : "高",
        });
      await waitFor(() => expect(button()).toBeEnabled());
      fireEvent.click(button());

      view.rerender(<ModelSelector chatId="chat-c" />);
      await waitFor(() => expect(button()).toBeEnabled());
      fireEvent.click(button());
      expect(button()).toHaveAttribute("aria-pressed", "true");

      await act(async () => finish.get("chat-a")!());
      expect(button()).toHaveAttribute("aria-pressed", "true");
      expect(button()).toBeDisabled();

      await act(async () => finish.get("chat-c")!());
      expect(button()).toBeEnabled();
      expect(button()).toHaveAttribute("aria-pressed", "true");
    },
  );

  it("lets a new identity save the same Chat while an old save is still pending", async () => {
    let rejectOldSave!: (error: Error) => void;
    let finishNewSave!: (value: {
      model_selection: ChatModelSelection;
    }) => void;
    mocks.updateChatModelSelection
      .mockImplementationOnce(
        () => new Promise((_resolve, reject) => (rejectOldSave = reject)),
      )
      .mockImplementationOnce(
        () => new Promise((resolve) => (finishNewSave = resolve)),
      );
    renderOpen();
    const qwen = () => screen.getByRole("button", { name: /qwen-max/i });
    fireEvent.click(qwen());
    expect(qwen()).toBeDisabled();

    await act(async () => {
      window.dispatchEvent(new Event("swe:auth-cleared"));
    });
    expect(qwen()).toBeEnabled();
    fireEvent.click(qwen());
    expect(mocks.updateChatModelSelection).toHaveBeenCalledTimes(2);

    await act(async () => rejectOldSave(new Error("old save failed")));
    expect(mocks.messageError).not.toHaveBeenCalled();
    expect(qwen()).toBeDisabled();
    expect(qwen()).toHaveAttribute("aria-pressed", "true");

    await act(async () =>
      finishNewSave({
        model_selection: { provider_id: "dashscope", model: "qwen-max" },
      }),
    );
    expect(qwen()).toBeEnabled();
    expect(qwen()).toHaveAttribute("aria-pressed", "true");
  });

  it("reloads Chat model and thinking settings after an identity reset", async () => {
    renderOpen();
    await waitFor(() => expect(mocks.getChatModelSelection).toHaveBeenCalled());
    await waitFor(() =>
      expect(mocks.getChatModelThinkingSettings).toHaveBeenCalled(),
    );
    const selectionCalls = mocks.getChatModelSelection.mock.calls.length;
    const thinkingCalls = mocks.getChatModelThinkingSettings.mock.calls.length;

    window.dispatchEvent(new Event("swe:auth-cleared"));

    await waitFor(() =>
      expect(mocks.getChatModelSelection).toHaveBeenCalledTimes(
        selectionCalls + 1,
      ),
    );
    await waitFor(() =>
      expect(mocks.getChatModelThinkingSettings).toHaveBeenCalledTimes(
        thinkingCalls + 1,
      ),
    );
  });

  it("restores an explicit Chat selection and its settings on refresh", async () => {
    mocks.getChatModelSelection.mockResolvedValue({
      model_selection: { provider_id: "dashscope", model: "qwen-max" },
    });
    renderOpen();

    await waitFor(() =>
      expect(screen.getByRole("button", { name: /qwen-max/i })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
    expect(screen.getByTestId("model-selector-trigger")).toHaveTextContent(
      "Qwen Max",
    );
    expect(screen.getByRole("button", { name: "极高" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.queryByText("思考模式")).not.toBeInTheDocument();
  });

  it("keeps model selections isolated when switching Chats", async () => {
    mocks.getChatModelSelection.mockImplementation(async (chatId: string) =>
      chatId === "chat-1"
        ? {
            model_selection: {
              provider_id: "dashscope",
              model: "qwen-max",
            },
          }
        : { model_selection: null },
    );
    const view = render(<ModelSelector chatId="chat-1" />);
    await waitFor(() =>
      expect(screen.getByTestId("model-selector-trigger")).toHaveTextContent(
        "Qwen Max",
      ),
    );

    view.rerender(<ModelSelector chatId="chat-2" />);
    await waitFor(() =>
      expect(screen.getByTestId("model-selector-trigger")).toHaveTextContent(
        "GPT-5",
      ),
    );
  });

  it("uses the route Chat identity when mounted without a chatId prop", async () => {
    render(<ModelSelector />);

    await waitFor(() =>
      expect(mocks.getChatModelSelection).toHaveBeenCalledWith("chat-1"),
    );
    fireEvent.click(screen.getByTestId("model-selector-trigger"));
    fireEvent.click(screen.getByRole("button", { name: /qwen-max/i }));
    await waitFor(() =>
      expect(mocks.updateChatModelSelection).toHaveBeenCalledWith("chat-1", {
        provider_id: "dashscope",
        model: "qwen-max",
      }),
    );
  });

  it("creates a Chat identity before saving a selection on a draft", async () => {
    const ensureChatId = vi.fn(async () => "chat-created");
    renderOpen({ chatId: null, onEnsureChatId: ensureChatId });

    fireEvent.click(screen.getByRole("button", { name: /qwen-max/i }));

    await waitFor(() => expect(ensureChatId).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(mocks.updateChatModelSelection).toHaveBeenCalledWith(
        "chat-created",
        { provider_id: "dashscope", model: "qwen-max" },
      ),
    );
    await waitFor(() =>
      expect(screen.getByTestId("model-selector-trigger")).toHaveTextContent(
        "Qwen Max",
      ),
    );
  });

  it.each([false, true])(
    "keeps a new draft independent when the previous draft's Chat ID is still unresolved in the parent (creation pending: %s)",
    async (creationPending) => {
      let resolveFirstChat!: (id: string) => void;
      const ensureFirst = vi.fn(
        () => new Promise<string>((resolve) => (resolveFirstChat = resolve)),
      );
      const ensureSecond = vi.fn(async () => "chat-second");
      const view = render(
        <ModelSelector
          chatId={null}
          draftIdentity={{}}
          onEnsureChatId={ensureFirst}
        />,
      );
      fireEvent.click(screen.getByTestId("model-selector-trigger"));
      fireEvent.click(screen.getByRole("button", { name: /qwen-max/i }));
      if (!creationPending) {
        await act(async () => resolveFirstChat("chat-first"));
        expect(screen.getByTestId("model-selector-trigger")).toHaveTextContent(
          "Qwen Max",
        );
      }

      view.rerender(
        <ModelSelector
          chatId={null}
          draftIdentity={{}}
          onEnsureChatId={ensureSecond}
        />,
      );
      expect(screen.getByTestId("model-selector-trigger")).toHaveTextContent(
        "GPT-5",
      );
      const plain = screen.getByRole("button", { name: /plain-model/i });
      expect(plain).toBeEnabled();
      fireEvent.click(plain);
      await waitFor(() =>
        expect(mocks.updateChatModelSelection).toHaveBeenCalledWith(
          "chat-second",
          { provider_id: "plain", model: "plain-model" },
        ),
      );

      if (creationPending)
        await act(async () => resolveFirstChat("chat-first"));
      expect(mocks.updateChatModelSelection).toHaveBeenCalledWith(
        "chat-first",
        { provider_id: "dashscope", model: "qwen-max" },
      );
      expect(screen.getByTestId("model-selector-trigger")).toHaveTextContent(
        "Plain Model",
      );
    },
  );

  it("reloads the bound draft's settings even before the parent supplies its Chat ID", async () => {
    renderOpen({ chatId: null, onEnsureChatId: async () => "chat-created" });
    const trigger = screen.getByTestId("model-selector-trigger");
    const qwen = () => screen.getByRole("button", { name: /qwen-max/i });
    const low = () => screen.getByRole("button", { name: "低" });

    fireEvent.click(qwen());
    await waitFor(() => expect(qwen()).toBeEnabled());
    expect(qwen()).toHaveAttribute("aria-pressed", "true");
    expect(mocks.getChatModelThinkingSettings).toHaveBeenCalledWith(
      "chat-created",
      "dashscope",
      "qwen-max",
    );

    // Another client changes the settings while the dropdown is closed.
    fireEvent.click(trigger);
    mocks.getChatModelSelection.mockClear();
    mocks.getChatModelThinkingSettings.mockClear();
    mocks.getChatModelSelection.mockResolvedValue({
      model_selection: { provider_id: "dashscope", model: "qwen-max" },
    });
    savedThinking.set("chat-created:dashscope:qwen-max", {
      enable_thinking: null,
      reasoning_effort: "low",
    });
    fireEvent.click(trigger);

    await waitFor(() => expect(low()).toHaveAttribute("aria-pressed", "true"));
    expect(mocks.getChatModelSelection).toHaveBeenCalledWith("chat-created");
    expect(mocks.getChatModelThinkingSettings).toHaveBeenCalledWith(
      "chat-created",
      "dashscope",
      "qwen-max",
    );
  });

  it.each([false, true])(
    "only shows a failed draft save in its Chat (navigated away: %s)",
    async (navigatedAway) => {
      let rejectSave!: (error: Error) => void;
      mocks.updateChatModelSelection.mockImplementationOnce(
        () => new Promise((_resolve, reject) => (rejectSave = reject)),
      );
      const view = render(
        <ModelSelector
          chatId={null}
          onEnsureChatId={async () => "chat-created"}
        />,
      );
      fireEvent.click(screen.getByTestId("model-selector-trigger"));
      const qwen = () => screen.getByRole("button", { name: /qwen-max/i });
      fireEvent.click(qwen());
      await waitFor(() =>
        expect(mocks.updateChatModelSelection).toHaveBeenCalled(),
      );
      if (navigatedAway) view.rerender(<ModelSelector chatId="chat-other" />);
      await act(async () => rejectSave(new Error("draft save failed")));

      expect(qwen()).toBeEnabled();
      expect(qwen()).toHaveAttribute("aria-pressed", "false");
      if (navigatedAway) {
        expect(mocks.messageError).not.toHaveBeenCalled();
      } else {
        expect(mocks.messageError).toHaveBeenCalledWith("draft save failed");
      }
    },
  );

  it("reports an immediate save failure after binding the visible draft", async () => {
    mocks.updateChatModelSelection.mockRejectedValueOnce(
      new Error("save failed"),
    );
    renderOpen({ chatId: null, onEnsureChatId: async () => "chat-created" });
    fireEvent.click(screen.getByRole("button", { name: /qwen-max/i }));

    await waitFor(() =>
      expect(mocks.messageError).toHaveBeenCalledWith("save failed"),
    );
  });

  it("keeps the existing save when a draft resolves to a busy Chat", async () => {
    let finishEnsure!: (id: string) => void;
    let finishSave!: (view: { model_selection: ChatModelSelection }) => void;
    mocks.updateChatModelSelection.mockImplementationOnce(
      () => new Promise((resolve) => (finishSave = resolve)),
    );
    const view = render(
      <ModelSelector
        chatId={null}
        onEnsureChatId={() =>
          new Promise((resolve) => (finishEnsure = resolve))
        }
      />,
    );
    fireEvent.click(screen.getByTestId("model-selector-trigger"));
    const qwen = () => screen.getByRole("button", { name: /qwen-max/i });
    fireEvent.click(qwen());

    view.rerender(<ModelSelector chatId="chat-created" />);
    const gpt = () => screen.getByRole("button", { name: /gpt-5/i });
    fireEvent.click(gpt());
    await act(async () => finishEnsure("chat-created"));
    expect(mocks.updateChatModelSelection).toHaveBeenCalledTimes(1);
    expect(mocks.messageError).toHaveBeenCalledWith(
      "当前会话正在保存模型配置，请稍后重试",
    );
    expect(qwen()).toBeDisabled();
    expect(gpt()).toHaveAttribute("aria-pressed", "true");

    await act(async () =>
      finishSave({
        model_selection: { provider_id: "openai", model: "gpt-5" },
      }),
    );
    expect(qwen()).toBeEnabled();
  });

  it("does not show a draft pending selection after navigating to another Chat", async () => {
    let resolveChatId!: (chatId: string | null) => void;
    const ensureChatId = vi.fn(
      () => new Promise<string | null>((resolve) => (resolveChatId = resolve)),
    );
    const view = render(
      <ModelSelector chatId={null} onEnsureChatId={ensureChatId} />,
    );
    fireEvent.click(screen.getByTestId("model-selector-trigger"));
    fireEvent.click(screen.getByRole("button", { name: /qwen-max/i }));

    view.rerender(<ModelSelector chatId="chat-2" />);

    await waitFor(() =>
      expect(screen.getByTestId("model-selector-trigger")).toHaveTextContent(
        "GPT-5",
      ),
    );
    resolveChatId("chat-created");
  });

  it("lets the user clear thinking settings that no longer match model capabilities", async () => {
    savedThinking.set("chat-1:dashscope:qwen-max", {
      enable_thinking: false,
      reasoning_effort: "high",
    });
    mocks.getChatModelSelection.mockResolvedValue({
      model_selection: { provider_id: "dashscope", model: "qwen-max" },
    });
    renderOpen();

    const clearButtons = await screen.findAllByRole("button", {
      name: "清除不匹配设置",
    });
    expect(screen.getByRole("button", { name: "低" })).toBeDisabled();

    fireEvent.click(clearButtons[0]);
    await waitFor(() =>
      expect(mocks.updateChatModelThinkingSettings).toHaveBeenCalledWith(
        "chat-1",
        expect.objectContaining({
          provider_id: "dashscope",
          model: "qwen-max",
          enable_thinking: null,
        }),
      ),
    );
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "低" })).toBeEnabled(),
    );

    fireEvent.click(
      screen.getAllByRole("button", {
        name: "清除不匹配设置",
      })[0],
    );
    await waitFor(() =>
      expect(mocks.updateChatModelThinkingSettings).toHaveBeenCalledWith(
        "chat-1",
        expect.objectContaining({
          provider_id: "dashscope",
          model: "qwen-max",
          reasoning_effort: null,
        }),
      ),
    );
  });

  it("restores the previous effort when saving thinking settings fails", async () => {
    mocks.updateChatModelThinkingSettings.mockRejectedValueOnce(
      new Error("save thinking failed"),
    );
    renderOpen();
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "高" })).toBeEnabled(),
    );

    fireEvent.click(screen.getByRole("button", { name: "高" }));

    await waitFor(() =>
      expect(mocks.messageError).toHaveBeenCalledWith("save thinking failed"),
    );
    expect(screen.getByRole("button", { name: "高" })).toHaveAttribute(
      "aria-pressed",
      "false",
    );
  });

  it("loads saved thinking settings when switching models and restores them when switching back", async () => {
    savedThinking.set("chat-1:openai:gpt-5", {
      enable_thinking: false,
      reasoning_effort: "low",
    });
    savedThinking.set("chat-1:dashscope:qwen-max", {
      enable_thinking: null,
      reasoning_effort: "low",
    });
    renderOpen();

    await waitFor(() =>
      expect(screen.getByRole("button", { name: "低" })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
    await waitFor(() =>
      expect(screen.getByRole("switch")).toHaveAttribute(
        "aria-checked",
        "false",
      ),
    );

    fireEvent.click(screen.getByRole("button", { name: /qwen-max/i }));
    await waitFor(() =>
      expect(mocks.getChatModelThinkingSettings).toHaveBeenCalledWith(
        "chat-1",
        "dashscope",
        "qwen-max",
      ),
    );
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "低" })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
    expect(screen.queryByText("思考模式")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "极高" })).toHaveAttribute(
      "aria-pressed",
      "false",
    );

    fireEvent.click(screen.getByRole("button", { name: /gpt-5/i }));
    await waitFor(() =>
      expect(screen.getByRole("switch")).toHaveAttribute(
        "aria-checked",
        "false",
      ),
    );
    expect(screen.getByRole("button", { name: "低" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("keeps thinking settings isolated between Chats", async () => {
    savedThinking.set("chat-1:openai:gpt-5", {
      enable_thinking: true,
      reasoning_effort: "low",
    });
    savedThinking.set("chat-2:openai:gpt-5", {
      enable_thinking: true,
      reasoning_effort: "high",
    });
    const view = render(<ModelSelector chatId="chat-1" />);
    fireEvent.click(screen.getByTestId("model-selector-trigger"));

    await waitFor(() =>
      expect(screen.getByRole("button", { name: "低" })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
    view.rerender(<ModelSelector chatId="chat-2" />);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "高" })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
    view.rerender(<ModelSelector chatId="chat-1" />);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "低" })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
  });

  it("shows saved values that mismatch current capabilities while keeping them", async () => {
    providerFixture[0].model_configs!["gpt-5"] = {
      supports_enable_thinking: false,
      supported_reasoning_efforts: ["low"],
      enable_thinking: false,
      reasoning_effort: null,
    };
    savedThinking.set("chat-1:openai:gpt-5", {
      enable_thinking: true,
      reasoning_effort: "high",
    });
    renderOpen();

    await waitFor(() =>
      expect(
        screen.getByText(/已保存思考模式：开启（不匹配）/),
      ).toBeInTheDocument(),
    );
    expect(screen.getByRole("switch")).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("switch")).toBeDisabled();
    expect(screen.getByRole("button", { name: "低" })).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "高（不匹配）" }),
    ).toHaveAttribute("aria-pressed", "true");
    expect(
      screen.getByText(/已保存思考强度：高（不匹配）/),
    ).toBeInTheDocument();
  });

  it("saves thinking settings for a draft after creating its Chat", async () => {
    const ensureChatId = vi.fn(async () => "chat-created");
    renderOpen({ chatId: null, onEnsureChatId: ensureChatId });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "高" })).toBeEnabled(),
    );

    fireEvent.click(screen.getByRole("button", { name: "高" }));

    await waitFor(() => expect(ensureChatId).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(mocks.updateChatModelThinkingSettings).toHaveBeenCalledWith(
        "chat-created",
        {
          provider_id: "openai",
          model: "gpt-5",
          reasoning_effort: "high",
        },
      ),
    );
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "高" })).toHaveAttribute(
        "aria-pressed",
        "true",
      ),
    );
  });
});

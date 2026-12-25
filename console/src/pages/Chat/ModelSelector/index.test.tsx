import {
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
import type {
  ChatModelSelection,
  ModelRuntimeConfig,
  ProviderInfo,
} from "../../../api/types";

const mocks = vi.hoisted(() => ({
  loadModelData: vi.fn(),
  setModelRuntimeConfig: vi.fn(),
  getChatModelSelection: vi.fn(),
  updateChatModelSelection: vi.fn(),
  updateModelRuntimeConfig: vi.fn(),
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
        reasoning_effort: "max",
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
  }: {
    checked: boolean;
    onChange: (next: boolean) => void;
  }) => (
    <button
      aria-checked={checked}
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

vi.mock("../../../api/modules/provider", () => ({
  providerApi: {
    updateModelRuntimeConfig: mocks.updateModelRuntimeConfig,
  },
}));

vi.mock("../../../api/modules/chat", () => ({
  chatApi: {
    getChatModelSelection: mocks.getChatModelSelection,
    updateChatModelSelection: mocks.updateChatModelSelection,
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
      setModelRuntimeConfig: mocks.setModelRuntimeConfig,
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
    mocks.loadModelData.mockReset();
    mocks.loadModelData.mockResolvedValue({
      providers: providerFixture,
      activeModels: { active_llm: activeModel },
    });
    mocks.setModelRuntimeConfig.mockReset();
    mocks.getChatModelSelection.mockReset();
    mocks.getChatModelSelection.mockResolvedValue({ model_selection: null });
    mocks.updateChatModelSelection.mockReset();
    mocks.updateChatModelSelection.mockImplementation(
      async (_chatId: string, selection: ChatModelSelection) => ({
        model_selection: selection,
      }),
    );
    mocks.updateModelRuntimeConfig.mockReset();
    mocks.updateModelRuntimeConfig.mockResolvedValue(
      providerFixture[0].model_configs?.["gpt-5"],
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

  it("shows declared efforts without selecting one until the user chooses", () => {
    renderOpen();

    expect(screen.getByRole("button", { name: "低" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "高" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "极高" })).toBeInTheDocument();
    expect(screen.getByText("请选择思考强度")).toBeInTheDocument();
  });

  it("persists the selected reasoning effort as a chat override", async () => {
    renderOpen();

    fireEvent.click(screen.getByRole("button", { name: "高" }));

    await waitFor(() =>
      expect(mocks.updateModelRuntimeConfig).toHaveBeenCalledWith(
        "openai",
        "gpt-5",
        { reasoning_effort: "high" },
      ),
    );
  });

  it("clears a chat override to follow the configured default", async () => {
    const config = providerFixture[0].model_configs!["gpt-5"]!;
    config.default_reasoning_effort = "low";
    config.reasoning_effort = "high";
    renderOpen();

    fireEvent.click(screen.getByRole("button", { name: "使用默认" }));

    await waitFor(() =>
      expect(mocks.updateModelRuntimeConfig).toHaveBeenCalledWith(
        "openai",
        "gpt-5",
        { reasoning_effort: null },
      ),
    );
  });

  it("keeps the selector open after changing the reasoning effort", async () => {
    renderOpen();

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

    fireEvent.click(screen.getByRole("switch"));

    await waitFor(() =>
      expect(screen.getByTestId("model-selector-trigger")).toHaveAttribute(
        "data-open",
        "true",
      ),
    );
  });

  it("prevents concurrent model configuration updates while one is saving", async () => {
    let resolveUpdate!: (config: ModelRuntimeConfig) => void;
    mocks.updateModelRuntimeConfig.mockImplementationOnce(
      () =>
        new Promise<ModelRuntimeConfig>((resolve) => {
          resolveUpdate = resolve;
        }),
    );
    renderOpen();

    fireEvent.click(screen.getByRole("button", { name: "高" }));

    await waitFor(() =>
      expect(screen.getByRole("button", { name: "低" })).toBeDisabled(),
    );
    expect(screen.getByRole("button", { name: /qwen-max/i })).toBeDisabled();

    resolveUpdate(providerFixture[0].model_configs!["gpt-5"]!);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "低" })).toBeEnabled(),
    );
  });

  it("keeps a selected effort visible but disabled while thinking is off", () => {
    providerFixture[0].model_configs!["gpt-5"] = {
      supports_enable_thinking: true,
      supported_reasoning_efforts: ["low", "high"],
      enable_thinking: false,
      reasoning_effort: "high",
    };
    renderOpen();

    expect(screen.getByRole("button", { name: "高" })).toBeDisabled();
    expect(screen.getByText("平衡推理效果与速度")).toBeInTheDocument();
  });

  it("shows only effort controls for a reasoning-only model", () => {
    activeModel = { provider_id: "dashscope", model: "qwen-max" };
    renderOpen();

    expect(screen.queryByText("思考模式")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "低" })).toBeEnabled();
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
  });

  it("restores the previous effort when saving it fails", async () => {
    mocks.updateModelRuntimeConfig.mockRejectedValueOnce(
      new Error("save failed"),
    );
    renderOpen();

    fireEvent.click(screen.getByRole("button", { name: "高" }));

    await waitFor(() =>
      expect(mocks.messageError).toHaveBeenCalledWith("save failed"),
    );
    expect(screen.getByRole("button", { name: "高" })).toHaveAttribute(
      "aria-pressed",
      "false",
    );
  });
});

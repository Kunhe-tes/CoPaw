import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ProviderInfo } from "../../../../../api/types";
import { ModelRuntimeConfigModal } from "./ModelRuntimeConfigModal";

const mocks = vi.hoisted(() => ({
  form: {
    setFieldsValue: vi.fn(),
    setFieldValue: vi.fn(),
    validateFields: vi.fn(),
  },
  getModelRuntimeConfig: vi.fn().mockResolvedValue({
    supports_enable_thinking: false,
    supported_reasoning_efforts: [],
    enable_thinking: false,
  }),
  updateModelRuntimeConfig: vi.fn(),
  message: {
    error: vi.fn(),
    success: vi.fn(),
  },
}));

vi.mock("@agentscope-ai/design", () => {
  const Form = ({ children }: { children: React.ReactNode }) => (
    <form>{children}</form>
  );
  Form.useForm = () => [mocks.form];
  Form.useWatch = () => [];
  Form.Item = ({
    children,
    label,
    extra,
  }: {
    children: React.ReactNode;
    label?: React.ReactNode;
    extra?: React.ReactNode;
  }) => (
    <label>
      {label}
      {children}
      {extra}
    </label>
  );
  const Checkbox = ({ children }: { children: React.ReactNode }) => (
    <label>
      <input type="checkbox" />
      {children}
    </label>
  );
  Checkbox.Group = ({ children }: { children: React.ReactNode }) => (
    <div>{children}</div>
  );
  return {
    Checkbox,
    Form,
    InputNumber: () => <input type="number" />,
    Select: () => <select />,
    Modal: ({
      children,
      title,
      open,
      onCancel,
      cancelText,
      okText,
    }: {
      children: React.ReactNode;
      title: React.ReactNode;
      open?: boolean;
      onCancel?: () => void;
      cancelText?: string;
      okText?: string;
    }) =>
      open ? (
        <div>
          <div data-testid="modal-title">{title}</div>
          <button onClick={onCancel}>{cancelText}</button>
          <button>{okText}</button>
          {children}
        </div>
      ) : null,
    Switch: () => <input type="checkbox" />,
  };
});

vi.mock("../../../../../api", () => ({
  default: {
    getModelRuntimeConfig: mocks.getModelRuntimeConfig,
    updateModelRuntimeConfig: mocks.updateModelRuntimeConfig,
  },
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (_key: string, fallback?: string) => fallback || _key,
  }),
}));
vi.mock("../../../../../hooks/useAppMessage", () => ({
  useAppMessage: () => ({ message: mocks.message }),
}));

const provider: ProviderInfo = {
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
  api_key: "",
  base_url: "https://api.openai.test",
};

describe("ModelRuntimeConfigModal", () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    mocks.getModelRuntimeConfig.mockResolvedValue({
      supports_enable_thinking: false,
      supported_reasoning_efforts: [],
      enable_thinking: false,
    });
  });

  it("shows the provider and model identity and returns to the model list", () => {
    const onBack = vi.fn();

    render(
      <ModelRuntimeConfigModal
        provider={provider}
        modelId="gpt-5"
        open
        onClose={vi.fn()}
        onBack={onBack}
      />,
    );

    expect(screen.getByTestId("modal-title")).toHaveTextContent("OpenAI");
    expect(screen.getByTestId("modal-title")).toHaveTextContent("GPT-5");
    expect(screen.getByTestId("modal-title")).toHaveTextContent("gpt-5");
    fireEvent.click(screen.getByRole("button", { name: "返回模型列表" }));
    expect(onBack).toHaveBeenCalledOnce();
  });
});

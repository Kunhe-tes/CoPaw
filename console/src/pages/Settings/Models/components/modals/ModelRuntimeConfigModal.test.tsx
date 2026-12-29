import "@testing-library/jest-dom/vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ProviderInfo } from "../../../../../api/types";
import { ModelRuntimeConfigModal } from "./ModelRuntimeConfigModal";

const mocks = vi.hoisted(() => ({
  registeredFieldNames: new Set<string>(),
  form: {
    setFieldsValue: vi.fn((values: Record<string, unknown>) => {
      Object.assign(mocks.formValues, values);
    }),
    setFieldValue: vi.fn((name: string, value: unknown) => {
      mocks.formValues[name] = value;
    }),
    validateFields: vi.fn(() =>
      Object.fromEntries(
        [...mocks.registeredFieldNames].map((name) => [
          name,
          mocks.formValues[name],
        ]),
      ),
    ),
  },
  formValues: {} as Record<string, unknown>,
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
  Form.useWatch = (name: string) => mocks.formValues[name];
  Form.Item = ({
    children,
    label,
    extra,
    name,
  }: {
    children: React.ReactNode;
    label?: React.ReactNode;
    extra?: React.ReactNode;
    name?: string;
  }) => {
    if (name) mocks.registeredFieldNames.add(name);
    return (
      <label>
        {label}
        {children}
        {extra}
      </label>
    );
  };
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
    Radio: {
      Group: ({
        options,
      }: {
        options: Array<{ value: boolean; label: string }>;
      }) =>
        options.map(({ value, label }) => (
          <label key={String(value)}>
            <input
              aria-label={label}
              name="default_enable_thinking"
              type="radio"
              value={String(value)}
              onChange={() =>
                mocks.form.setFieldValue("default_enable_thinking", value)
              }
            />
            {label}
          </label>
        )),
    },
    Select: ({
      options,
    }: {
      options?: Array<{ value: string; label: string }>;
    }) => {
      return (
        <select aria-label="default reasoning effort">
          {options?.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      );
    },
    Modal: ({
      children,
      title,
      open,
      onCancel,
      onOk,
      cancelText,
      okText,
    }: {
      children: React.ReactNode;
      title: React.ReactNode;
      open?: boolean;
      onCancel?: () => void;
      onOk?: () => void;
      cancelText?: string;
      okText?: string;
    }) =>
      open ? (
        <div>
          <div data-testid="modal-title">{title}</div>
          <button onClick={onCancel}>{cancelText}</button>
          <button onClick={onOk}>{okText}</button>
          {children}
        </div>
      ) : null,
    Switch: ({ onChange }: { onChange?: (checked: boolean) => void }) => (
      <input
        aria-label="supports thinking switch"
        type="checkbox"
        onChange={(event) => onChange?.(event.target.checked)}
      />
    ),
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
    mocks.registeredFieldNames.clear();
    mocks.formValues = {};
    mocks.form.validateFields.mockImplementation(() =>
      Object.fromEntries(
        [...mocks.registeredFieldNames].map((name) => [
          name,
          mocks.formValues[name],
        ]),
      ),
    );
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

  it("loads a legacy effort as the default so saving other settings preserves it", async () => {
    mocks.getModelRuntimeConfig.mockResolvedValue({
      supports_enable_thinking: false,
      supported_reasoning_efforts: ["low"],
      enable_thinking: false,
      default_reasoning_effort: null,
      reasoning_effort: "low",
    });
    mocks.updateModelRuntimeConfig.mockResolvedValue({});

    render(
      <ModelRuntimeConfigModal
        provider={provider}
        modelId="gpt-5"
        open
        onClose={vi.fn()}
      />,
    );

    await waitFor(() =>
      expect(mocks.formValues.default_reasoning_effort).toBe("low"),
    );
    fireEvent.click(screen.getByRole("button", { name: "确定" }));
    await waitFor(() =>
      expect(mocks.updateModelRuntimeConfig).toHaveBeenCalledWith(
        "openai",
        "gpt-5",
        expect.objectContaining({ default_reasoning_effort: "low" }),
      ),
    );
  });

  it("filters default effort options and submits null when the selection is cleared", async () => {
    mocks.formValues.supported_reasoning_efforts = ["low", "high"];
    mocks.form.validateFields.mockResolvedValue({
      supported_reasoning_efforts: ["low", "high"],
      default_reasoning_effort: undefined,
    });
    mocks.updateModelRuntimeConfig.mockResolvedValue({});

    render(
      <ModelRuntimeConfigModal
        provider={provider}
        modelId="gpt-5"
        open
        onClose={vi.fn()}
      />,
    );

    const effortSelect = screen.getByRole("combobox", {
      name: "default reasoning effort",
    });
    expect(effortSelect.querySelectorAll("option")).toHaveLength(2);
    expect(effortSelect).toHaveTextContent("低");
    expect(effortSelect).toHaveTextContent("高");
    expect(effortSelect).not.toHaveTextContent("极高");

    fireEvent.click(screen.getByRole("button", { name: "确定" }));

    await waitFor(() =>
      expect(mocks.updateModelRuntimeConfig).toHaveBeenCalledWith(
        "openai",
        "gpt-5",
        {
          supported_reasoning_efforts: ["low", "high"],
          default_reasoning_effort: null,
        },
      ),
    );
  });

  it("clears a default effort when it is removed from supported efforts", () => {
    mocks.formValues.supported_reasoning_efforts = ["low"];
    mocks.formValues.default_reasoning_effort = "high";

    render(
      <ModelRuntimeConfigModal
        provider={provider}
        modelId="gpt-5"
        open
        onClose={vi.fn()}
      />,
    );

    expect(mocks.form.setFieldValue).toHaveBeenCalledWith(
      "default_reasoning_effort",
      null,
    );
  });

  it.each([
    { label: "开启", value: true },
    { label: "关闭", value: false },
  ])(
    "saves default thinking $label with toggle support disabled",
    async ({ label, value }) => {
      mocks.updateModelRuntimeConfig.mockResolvedValue({});

      render(
        <ModelRuntimeConfigModal
          provider={provider}
          modelId="gpt-5"
          open
          onClose={vi.fn()}
        />,
      );

      await waitFor(() => expect(mocks.form.setFieldsValue).toHaveBeenCalled());
      const capability = screen.getByRole("checkbox", {
        name: "supports thinking switch",
      });
      expect(capability).not.toBeChecked();
      fireEvent.click(screen.getByRole("radio", { name: label }));
      fireEvent.click(capability);
      fireEvent.click(capability);
      fireEvent.click(screen.getByRole("button", { name: "确定" }));

      await waitFor(() =>
        expect(mocks.updateModelRuntimeConfig).toHaveBeenCalledWith(
          "openai",
          "gpt-5",
          expect.objectContaining({
            supports_enable_thinking: false,
            default_enable_thinking: value,
          }),
        ),
      );
      expect(mocks.registeredFieldNames).not.toContain("enable_thinking");
    },
  );
});

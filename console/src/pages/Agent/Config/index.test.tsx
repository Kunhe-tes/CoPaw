import React from "react";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  openDistributeModal: vi.fn(),
  closeDistributeModal: vi.fn(),
  fetchConfig: vi.fn(),
  handleSave: vi.fn(),
  scope: { tenant_id: "alice", source_id: "bank" },
  loadModelData: vi.fn(),
  watchedValues: {} as Record<string, unknown>,
  validationTarget: null as Array<string | number> | null,
  clearValidationTarget: vi.fn(),
  form: { scrollToField: vi.fn() },
  personalPreference: {
    assessment: {
      preference: "inherit" as const,
      source_default: false,
      effective: false,
    },
    preference: "inherit" as const,
    loading: false,
    saving: false,
    error: null,
    setPreference: vi.fn(),
    load: vi.fn(),
    save: vi.fn(),
  },
}));

vi.mock("./usePersonalAnswerClosure", () => ({
  usePersonalAnswerClosure: () => mocks.personalPreference,
}));

vi.mock("@/stores/providerModelStore", () => ({
  useProviderModelStore: (
    selector: (state: { loadModelData: typeof mocks.loadModelData }) => unknown,
  ) => selector(mocks),
}));

vi.mock("@agentscope-ai/design", () => {
  const Button = ({
    children,
    icon,
    ...props
  }: React.PropsWithChildren<{
    icon?: React.ReactNode;
    [key: string]: unknown;
  }>) => (
    <button type="button" {...props}>
      {icon}
      {children}
    </button>
  );
  const Form = Object.assign(
    ({ children }: React.PropsWithChildren) => <form>{children}</form>,
    {
      useWatch: (name: string | string[]) =>
        mocks.watchedValues[Array.isArray(name) ? name.join(".") : name],
    },
  );
  const Tooltip = ({ children }: React.PropsWithChildren) => <>{children}</>;
  return { Button, Form, Tooltip };
});

vi.mock("antd", () => ({
  Drawer: ({
    open,
    title,
    children,
    onClose,
    afterOpenChange,
  }: React.PropsWithChildren<{
    open: boolean;
    title: string;
    onClose: () => void;
    afterOpenChange?: (open: boolean) => void;
  }>) => {
    const previousOpen = React.useRef(open);
    React.useEffect(() => {
      if (previousOpen.current === open) return;
      previousOpen.current = open;
      afterOpenChange?.(open);
    }, [afterOpenChange, open]);
    return (
      <aside aria-label={title} hidden={!open}>
        <button type="button" onClick={onClose}>
          关闭抽屉
        </button>
        {children}
      </aside>
    );
  },
}));

vi.mock("@ant-design/icons", () => ({
  SendOutlined: () => <span data-testid="send-icon" />,
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => key,
  }),
}));

vi.mock("@/components/PageHeader", () => ({
  PageHeader: ({ current }: { current: string }) => <h1>{current}</h1>,
}));

vi.mock("./useAgentConfig.tsx", () => ({
  useAgentConfig: () => ({
    form: mocks.form,
    validationTarget: mocks.validationTarget,
    clearValidationTarget: mocks.clearValidationTarget,
    loading: false,
    saving: false,
    error: null,
    fetchConfig: mocks.fetchConfig,
    handleSave: mocks.handleSave,
    distributeModalOpen: false,
    currentConfigGroup: "",
    currentConfigGroupLabel: "",
    openDistributeModal: mocks.openDistributeModal,
    closeDistributeModal: mocks.closeDistributeModal,
    canDistribute: true,
    syncContext: mocks.scope,
  }),
}));

vi.mock("./components", () => {
  const card =
    (label: string) =>
    ({ extra }: { extra?: React.ReactNode }) => (
      <section>
        <h2>{label}</h2>
        {extra}
      </section>
    );
  return {
    ReactAgentCard: card("React Agent 配置"),
    LlmRetryCard: card("LLM 重试配置"),
    QueryRetryCard: card("Query 重试配置"),
    LlmRateLimiterCard: card("LLM 限流配置"),
    ContextCompactCard: ({
      extra,
      maxInputLength,
    }: {
      extra?: React.ReactNode;
      maxInputLength: number;
    }) => (
      <section>
        <h2>上下文压缩配置</h2>
        <span data-testid="context-length-preview">{maxInputLength}</span>
        {extra}
      </section>
    ),
    ToolResultCompactCard: card("工具结果压缩配置"),
    MemorySummaryCard: card("记忆摘要配置"),
    EmbeddingConfigCard: card("Embedding 配置"),
    DistributeModal: () => null,
  };
});

import AgentConfigPage from "./index";

function modelData(maxInputLength?: number) {
  return {
    providers: [
      {
        id: "provider-1",
        model_configs: { "model-1": { max_input_length: maxInputLength } },
      },
    ],
    activeModels: {
      active_llm: { provider_id: "provider-1", model: "model-1" },
    },
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.scope = { tenant_id: "alice", source_id: "bank" };
  mocks.watchedValues = {};
  mocks.validationTarget = null;
  mocks.loadModelData.mockResolvedValue(modelData());
});

afterEach(cleanup);

describe("AgentConfigPage", () => {
  it("uses the selected model input length for context threshold previews", async () => {
    mocks.loadModelData.mockResolvedValue(modelData(64_000));

    render(<AgentConfigPage />);

    await waitFor(() =>
      expect(screen.getByTestId("context-length-preview").textContent).toBe(
        "64000",
      ),
    );
  });

  it("uses 131072 when the active model has no configured input limit", async () => {
    await act(async () => {
      render(<AgentConfigPage />);
    });

    expect(screen.getByTestId("context-length-preview").textContent).toBe(
      "131072",
    );
  });

  it("keeps the current source's context length when an earlier request finishes later", async () => {
    let resolveEarlier!: (value: ReturnType<typeof modelData>) => void;
    mocks.loadModelData
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveEarlier = resolve;
          }),
      )
      .mockResolvedValueOnce(modelData(96_000));

    const { rerender } = render(<AgentConfigPage />);
    mocks.scope = { tenant_id: "alice", source_id: "other" };
    rerender(<AgentConfigPage />);

    await waitFor(() =>
      expect(screen.getByTestId("context-length-preview").textContent).toBe(
        "96000",
      ),
    );
    await act(async () => resolveEarlier(modelData(64_000)));
    expect(screen.getByTestId("context-length-preview").textContent).toBe(
      "96000",
    );
  });

  it("groups settings into the three runtime capability cards", () => {
    render(<AgentConfigPage />);

    expect(screen.getByRole("heading", { name: "对话与执行" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "模型调用" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "上下文与记忆" })).toBeTruthy();
    expect(screen.getByRole("button", { name: /最大迭代次数/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /重试与限流/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /压缩与记忆摘要/ })).toBeTruthy();
    expect(screen.queryByText("工具结果压缩配置")).toBeNull();
    expect(screen.queryByText("Embedding 配置")).toBeNull();
  });

  it("shows LLM retries as disabled when retry is turned off", () => {
    mocks.watchedValues = {
      llm_retry_enabled: false,
      llm_max_retries: 4,
    };

    render(<AgentConfigPage />);

    const modelCallCard = screen.getByRole("button", { name: /重试与限流/ });
    expect(modelCallCard.textContent).toContain("LLM 重试 关闭");
    expect(modelCallCard.textContent).not.toContain("LLM 重试 4 次");
  });

  it("keeps editor content mounted when a drawer is closed and reopened", () => {
    render(<AgentConfigPage />);

    fireEvent.click(screen.getByRole("button", { name: /重试与限流/ }));
    const drawer = screen.getByRole("complementary", { name: "模型调用配置" });
    expect(drawer.hidden).toBe(false);
    expect(screen.getByText("LLM 重试配置")).toBeTruthy();
    fireEvent.click(within(drawer).getByRole("button", { name: "关闭抽屉" }));
    expect(drawer.hidden).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: /重试与限流/ }));
    expect(drawer.hidden).toBe(false);
    expect(screen.getByText("LLM 重试配置")).toBeTruthy();
  });

  it.each([false, true])(
    "scrolls to the validation error and consumes it (drawer already open: %s)",
    async (alreadyOpen) => {
      const { rerender } = render(<AgentConfigPage />);
      if (alreadyOpen) {
        fireEvent.click(screen.getByRole("button", { name: /重试与限流/ }));
      }
      mocks.clearValidationTarget.mockClear();
      mocks.validationTarget = ["llm_max_retries"];
      rerender(<AgentConfigPage />);

      expect(
        screen.getByRole("complementary", { name: "模型调用配置" }),
      ).toBeVisible();
      await waitFor(() =>
        expect(mocks.form.scrollToField).toHaveBeenCalledWith(
          mocks.validationTarget,
        ),
      );
      expect(mocks.clearValidationTarget).toHaveBeenCalledTimes(1);

      mocks.validationTarget = null;
      rerender(<AgentConfigPage />);
      fireEvent.click(screen.getByRole("button", { name: /压缩与记忆摘要/ }));
      expect(mocks.form.scrollToField).toHaveBeenCalledTimes(1);
    },
  );

  it("opens the personal preference in its own drawer", () => {
    render(<AgentConfigPage />);

    fireEvent.click(screen.getByRole("button", { name: /回答闭环判定/ }));
    expect(
      document.querySelector('[data-personal-answer-slot="true"]'),
    ).toBeTruthy();
    expect(
      (
        document.querySelector(
          'aside[aria-label="回答闭环判定"]',
        ) as HTMLElement | null
      )?.hidden,
    ).toBe(false);
    expect(
      (
        document.querySelector(
          'aside[aria-label="对话与执行配置"]',
        ) as HTMLElement | null
      )?.hidden,
    ).toBe(true);
    expect(screen.getByRole("heading", { name: "回答闭环判定" })).toBeTruthy();
    expect(screen.getAllByText(/来源默认：关闭/)).toHaveLength(2);
  });

  it("keeps the existing distribution groups available from their drawers", () => {
    render(<AgentConfigPage />);

    fireEvent.click(screen.getByRole("button", { name: /最大迭代次数/ }));
    fireEvent.click(
      screen.getByRole("button", {
        name: "agentConfig.distributeTooltip React Agent 配置",
      }),
    );

    fireEvent.click(screen.getByRole("button", { name: /重试与限流/ }));
    for (const group of ["LLM 重试配置", "Query 重试配置", "LLM 限流配置"]) {
      fireEvent.click(
        screen.getByRole("button", {
          name: `agentConfig.distributeTooltip ${group}`,
        }),
      );
    }

    fireEvent.click(screen.getByRole("button", { name: /压缩与记忆摘要/ }));
    for (const group of ["上下文压缩配置", "记忆摘要配置"]) {
      fireEvent.click(
        screen.getByRole("button", {
          name: `agentConfig.distributeTooltip ${group}`,
        }),
      );
    }

    expect(mocks.openDistributeModal.mock.calls).toEqual([
      ["react_agent", "React Agent 配置"],
      ["llm_retry", "LLM 重试配置"],
      ["query_retry", "Query 重试配置"],
      ["llm_rate_limiter", "LLM 限流配置"],
      ["context_compact", "上下文压缩配置"],
      ["memory_summary", "记忆摘要配置"],
    ]);
  });
});

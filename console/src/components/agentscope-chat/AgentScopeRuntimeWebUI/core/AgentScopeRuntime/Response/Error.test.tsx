import React from "react";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ChatAnywhereI18nContextProvider } from "../../Context/ChatAnywhereI18nContext";
import Error from "./Error";

const mocks = vi.hoisted(() => ({
  copy: vi.fn(async (text: string) => {
    void text;
  }),
}));

vi.mock("@/components/agentscope-chat", () => ({
  Bubble: {
    Interrupted: ({ title, desc }: { title?: string; desc?: string }) => (
      <div data-testid="interrupted">
        {title} {desc}
      </div>
    ),
  },
  useProviderContext: () => ({
    getPrefixCls: (name: string) => `swe-${name}`,
  }),
}));

vi.mock("@/components/agentscope-chat/Util/copy", () => ({
  copy: mocks.copy,
}));

vi.mock("@agentscope-ai/icons", () => ({
  SparkCopyLine: () => <span data-testid="copy-icon" />,
  SparkDownLine: () => <span data-testid="down-icon" />,
  SparkErrorCircleLine: () => <span data-testid="error-icon" />,
  SparkRightArrowLine: () => <span data-testid="right-icon" />,
  SparkUpLine: () => <span data-testid="up-icon" />,
}));

const providerError = {
  code: "model_call_failed",
  message:
    'The model provider returned an error status (401). {"error":{"code":"invalid_api_key","message":"Invalid access token or token expired","param":null,"type":"invalid_request_error"},"request_id":"982f9613-d43f-9c9a-b518-abcf1f2ed95"}',
};

function renderError() {
  return render(
    <MemoryRouter>
      <Error data={providerError} />
    </MemoryRouter>,
  );
}

describe("duplicate question error", () => {
  afterEach(cleanup);

  it.each([
    ["cn", "这条消息已提交，请勿重复提交。"],
    ["zh-CN", "这条消息已提交，请勿重复提交。"],
    ["fr", "This message has already been submitted."],
    ["en", "This message has already been submitted."],
  ] as const)("shows the localized message in %s", (locale, message) => {
    render(
      <ChatAnywhereI18nContextProvider defaultLocale={locale}>
        <Error
          data={{ code: "DUPLICATE_QUESTION", message: "DUPLICATE_QUESTION" }}
        />
      </ChatAnywhereI18nContextProvider>,
    );

    expect(screen.getByTestId("interrupted")).toHaveTextContent(message);
  });

  it("shows the default notice outside the provider", () => {
    render(
      <Error data={{ code: "DUPLICATE_QUESTION", message: "Duplicate" }} />,
    );

    expect(screen.getByTestId("interrupted")).toHaveTextContent(
      "这条消息已提交，请勿重复提交。",
    );
  });
});

describe("model call failed card", () => {
  afterEach(() => {
    cleanup();
  });

  beforeEach(() => {
    mocks.copy.mockClear();
  });

  it("shows localized recovery guidance with details collapsed by default", () => {
    renderError();

    expect(screen.getByText("模型连接失败")).toBeInTheDocument();
    expect(screen.getByText("HTTP 401")).toBeInTheDocument();
    expect(
      screen.getByText("当前模型的访问凭证无效或已过期，暂时无法生成回复。"),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "打开模型设置" })).toHaveAttribute(
      "href",
      "/models",
    );
    expect(
      screen.getByRole("button", { name: "详细报错信息" }),
    ).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("button", { name: "复制错误信息" })).toBeNull();
    expect(screen.queryByRole("button", { name: "重试" })).toBeNull();
    expect(screen.getByText("invalid_api_key")).not.toBeVisible();
  });

  it("reveals structured details and copies only the diagnostic text", async () => {
    renderError();

    fireEvent.click(screen.getByRole("button", { name: "详细报错信息" }));

    expect(screen.getByText("invalid_api_key")).toBeInTheDocument();
    expect(
      screen.getByText("Invalid access token or token expired"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("982f9613-d43f-9c9a-b518-abcf1f2ed95"),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "复制错误信息" }));

    await waitFor(() => expect(mocks.copy).toHaveBeenCalledOnce());
    expect(mocks.copy.mock.calls[0][0]).toContain("HTTP 状态: 401");
    expect(mocks.copy.mock.calls[0][0]).toContain("错误类型: invalid_api_key");
    expect(screen.getByText("已复制")).toBeInTheDocument();
  });

  it("shows the complete timeout message and recovery guidance", () => {
    render(
      <MemoryRouter>
        <Error
          data={{
            code: "model_call_failed",
            message: "The model provider request timed out",
          }}
        />
      </MemoryRouter>,
    );

    expect(
      screen.getByText("模型响应超时，暂时无法生成回复。"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("请稍后重新发送消息；如问题持续，请检查模型服务状态。"),
    ).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveClass("swe-model-call-failed");
  });

  it("asks the user to switch models when the selected Chat model is unavailable", () => {
    render(
      <MemoryRouter>
        <Error
          data={{
            code: "model_call_failed",
            message:
              "The selected Chat model is unavailable. Please switch to another model.",
          }}
        />
      </MemoryRouter>,
    );

    expect(screen.getByText("当前会话选择的模型不可用。")).toBeInTheDocument();
    expect(
      screen.getByText("请在模型选择器中切换其他模型后重新发送消息。"),
    ).toBeInTheDocument();
  });

  it("keeps the existing interrupted component for other errors", () => {
    render(
      <MemoryRouter>
        <Error data={{ code: "stream_error", message: "network failed" }} />
      </MemoryRouter>,
    );

    expect(screen.getByTestId("interrupted")).toHaveTextContent(
      "stream_error network failed",
    );
  });
});

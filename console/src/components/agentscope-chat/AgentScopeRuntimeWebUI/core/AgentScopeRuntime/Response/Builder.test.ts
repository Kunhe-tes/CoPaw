import { describe, expect, it, vi } from "vitest";
import AgentScopeRuntimeResponseBuilder from "./Builder";
import { mergeToolMessages } from "./ToolMessageMerge";
import {
  AgentScopeRuntimeContentType,
  type IDataContent,
  AgentScopeRuntimeMessageType,
  AgentScopeRuntimeRunStatus,
} from "../types";

vi.mock("@/components/agentscope-chat", () => ({
  uuid: () => "test-uuid",
}));

describe("AgentScopeRuntimeResponseBuilder tool merge", () => {
  it("merges MCP tool calls using tool_name and tool_call_id aliases", () => {
    const messages = mergeToolMessages([
      {
        id: "call-message",
        object: "message",
        role: "assistant",
        type: AgentScopeRuntimeMessageType.MCP_CALL,
        status: AgentScopeRuntimeRunStatus.Completed,
        content: [
          {
            type: AgentScopeRuntimeContentType.DATA,
            status: AgentScopeRuntimeRunStatus.Completed,
            data: {
              tool_call_id: "mcp-call-1",
              tool_name: "fetch_customer_profile",
              arguments: "{}",
            },
          },
        ],
      },
      {
        id: "output-message",
        object: "message",
        role: "tool",
        type: AgentScopeRuntimeMessageType.MCP_CALL_OUTPUT,
        status: AgentScopeRuntimeRunStatus.Completed,
        content: [
          {
            type: AgentScopeRuntimeContentType.DATA,
            status: AgentScopeRuntimeRunStatus.Completed,
            data: {
              tool_call_id: "mcp-call-1",
              tool_name: "fetch_customer_profile",
              output: "[]",
            },
          },
        ],
      },
    ]);

    expect(messages).toHaveLength(1);
    expect(messages[0].content).toHaveLength(2);
    expect((messages[0].content[0] as IDataContent).data.tool_name).toBe(
      "fetch_customer_profile",
    );
    expect((messages[0].content[1] as IDataContent).data.output).toBe("[]");
  });

  it("keeps unmatched MCP output messages visible", () => {
    const messages = mergeToolMessages([
      {
        id: "output-message",
        object: "message",
        role: "tool",
        type: AgentScopeRuntimeMessageType.MCP_CALL_OUTPUT,
        status: AgentScopeRuntimeRunStatus.Completed,
        content: [
          {
            type: AgentScopeRuntimeContentType.DATA,
            status: AgentScopeRuntimeRunStatus.Completed,
            data: {
              tool_name: "fetch_customer_profile",
              output: "[]",
            },
          },
        ],
      },
    ]);

    expect(messages).toHaveLength(1);
    expect((messages[0].content[0] as IDataContent).data.tool_name).toBe(
      "fetch_customer_profile",
    );
  });
});

describe("AgentScopeRuntimeResponseBuilder tool output frames", () => {
  it("attaches live output frames to the matching running tool call", () => {
    const builder = new AgentScopeRuntimeResponseBuilder({
      id: "response-1",
      status: AgentScopeRuntimeRunStatus.InProgress,
      created_at: 1,
    });

    builder.handle({
      id: "call-message",
      object: "message",
      role: "assistant",
      type: AgentScopeRuntimeMessageType.PLUGIN_CALL,
      status: AgentScopeRuntimeRunStatus.InProgress,
      content: [
        {
          type: AgentScopeRuntimeContentType.DATA,
          status: AgentScopeRuntimeRunStatus.InProgress,
          data: {
            call_id: "call-1",
            name: "execute_shell_command",
            arguments: '{"command":"pnpm test"}',
          },
        },
      ],
    });

    builder.handle({
      object: "tool_output_frame",
      tool_call_id: "call-1",
      tool_name: "execute_shell_command",
      sequence: 1,
      source: "stdout",
      text: "running tests\n",
      truncated: false,
    } as never);

    const data = builder.data.output[0].content[0] as IDataContent;
    expect(data.data.live_output).toBe("running tests\n");
    expect(data.data.live_output_truncated).toBe(false);
  });

  it("uses the server-provided live output budget", () => {
    const builder = new AgentScopeRuntimeResponseBuilder({
      id: "response-1",
      status: AgentScopeRuntimeRunStatus.InProgress,
      created_at: 1,
    });

    builder.handle({
      id: "call-message",
      object: "message",
      role: "assistant",
      type: AgentScopeRuntimeMessageType.PLUGIN_CALL,
      status: AgentScopeRuntimeRunStatus.InProgress,
      content: [
        {
          type: AgentScopeRuntimeContentType.DATA,
          status: AgentScopeRuntimeRunStatus.InProgress,
          data: {
            call_id: "call-1",
            name: "execute_shell_command",
            arguments: '{"command":"pnpm test"}',
          },
        },
      ],
    });

    builder.handle({
      object: "tool_output_frame",
      tool_call_id: "call-1",
      tool_name: "execute_shell_command",
      sequence: 1,
      source: "stdout",
      text: "x".repeat(96),
      budget_bytes: 80,
      truncated: true,
    } as never);

    const data = builder.data.output[0].content[0] as IDataContent;
    const output = data.data.live_output as string;
    expect(new TextEncoder().encode(output).length).toBeLessThanOrEqual(80);
    expect(output).toContain("[早期实时输出已省略]");
  });

  it("keeps final tool output authoritative after live frames", () => {
    const builder = new AgentScopeRuntimeResponseBuilder({
      id: "response-1",
      status: AgentScopeRuntimeRunStatus.InProgress,
      created_at: 1,
    });

    builder.handle({
      id: "call-message",
      object: "message",
      role: "assistant",
      type: AgentScopeRuntimeMessageType.PLUGIN_CALL,
      status: AgentScopeRuntimeRunStatus.InProgress,
      content: [
        {
          type: AgentScopeRuntimeContentType.DATA,
          status: AgentScopeRuntimeRunStatus.InProgress,
          data: {
            call_id: "call-1",
            name: "execute_shell_command",
            arguments: '{"command":"pnpm test"}',
          },
        },
      ],
    });
    builder.handle({
      object: "tool_output_frame",
      tool_call_id: "call-1",
      tool_name: "execute_shell_command",
      sequence: 1,
      source: "stdout",
      text: "partial\n",
      truncated: false,
    } as never);
    builder.handle({
      id: "output-message",
      object: "message",
      role: "tool",
      type: AgentScopeRuntimeMessageType.PLUGIN_CALL_OUTPUT,
      status: AgentScopeRuntimeRunStatus.Completed,
      content: [
        {
          type: AgentScopeRuntimeContentType.DATA,
          status: AgentScopeRuntimeRunStatus.Completed,
          data: {
            call_id: "call-1",
            name: "execute_shell_command",
            output: "final output\n",
          },
        },
      ],
    });

    const merged = mergeToolMessages(builder.data.output);
    expect((merged[0].content[0] as IDataContent).data.live_output).toBe(
      "partial\n",
    );
    expect((merged[0].content[1] as IDataContent).data.output).toBe(
      "final output\n",
    );
  });

  it("retains ordered live output and incomplete failure for the matching MCP call", () => {
    const builder = new AgentScopeRuntimeResponseBuilder({
      id: "response-1",
      status: AgentScopeRuntimeRunStatus.InProgress,
      created_at: 1,
    });

    builder.handle({
      id: "call-message",
      object: "message",
      role: "assistant",
      type: AgentScopeRuntimeMessageType.MCP_CALL,
      status: AgentScopeRuntimeRunStatus.InProgress,
      content: [
        {
          type: AgentScopeRuntimeContentType.DATA,
          status: AgentScopeRuntimeRunStatus.InProgress,
          data: {
            tool_call_id: "mcp-call-1",
            tool_name: "remote_mcp_tool",
            arguments: "{}",
          },
        },
      ],
    });

    for (const [sequence, text] of ["partial ", "response"].entries()) {
      builder.handle({
        object: "tool_output_frame",
        tool_call_id: "mcp-call-1",
        tool_name: "remote_mcp_tool",
        sequence: sequence + 1,
        source: "message",
        text,
        truncated: false,
      } as never);
    }

    builder.handle({
      id: "output-message",
      object: "message",
      role: "tool",
      type: AgentScopeRuntimeMessageType.MCP_CALL_OUTPUT,
      status: AgentScopeRuntimeRunStatus.Failed,
      content: [
        {
          type: AgentScopeRuntimeContentType.DATA,
          status: AgentScopeRuntimeRunStatus.Failed,
          data: {
            tool_call_id: "mcp-call-1",
            tool_name: "remote_mcp_tool",
            status: "incomplete",
            tool_status: "failed",
            partial_output: "partial response",
          },
        },
      ],
    });

    const merged = mergeToolMessages(builder.data.output);
    expect(merged).toHaveLength(1);
    expect(merged[0].status).toBe(AgentScopeRuntimeRunStatus.Failed);
    expect((merged[0].content[0] as IDataContent).data.tool_call_id).toBe(
      "mcp-call-1",
    );
    expect((merged[0].content[0] as IDataContent).data.live_output).toBe(
      "partial response",
    );
    expect((merged[0].content[1] as IDataContent).data.partial_output).toBe(
      "partial response",
    );
  });
});

describe("AgentScopeRuntimeResponseBuilder failed responses", () => {
  it("preserves partial output when a terminal model_call_failed response has no output", () => {
    const builder = new AgentScopeRuntimeResponseBuilder({
      id: "response-1",
      status: AgentScopeRuntimeRunStatus.InProgress,
      created_at: 1,
    });

    builder.handle({
      id: "message-1",
      object: "message",
      role: "assistant",
      type: AgentScopeRuntimeMessageType.MESSAGE,
      status: AgentScopeRuntimeRunStatus.Completed,
      content: [
        {
          type: AgentScopeRuntimeContentType.TEXT,
          status: AgentScopeRuntimeRunStatus.Completed,
          text: "partial answer",
        },
      ],
    });

    builder.handle({
      id: "response-1",
      object: "response",
      status: AgentScopeRuntimeRunStatus.Failed,
      created_at: 1,
      completed_at: 2,
      output: [],
      error: {
        code: "model_call_failed",
        message: "provider diagnostic",
      },
    });

    expect(builder.data.status).toBe(AgentScopeRuntimeRunStatus.Failed);
    expect(builder.data.error?.code).toBe("model_call_failed");
    expect(builder.data.output).toHaveLength(1);
    expect((builder.data.output[0].content[0] as { text?: string }).text).toBe(
      "partial answer",
    );
  });
});

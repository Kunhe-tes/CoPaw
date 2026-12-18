import { describe, expect, it } from "vitest";
import {
  aggregateMessageFlow,
  mergeEventPages,
  mergeSpanPages,
  preserveExpandedSteps,
  type FlowEvent,
  type FlowSpan,
} from "./messageFlowSteps";

const span = (
  overrides: Partial<FlowSpan> & Pick<FlowSpan, "span_id">,
): FlowSpan => ({
  attempt_id: "attempt-1",
  parent_span_id: null,
  span_type: "LLM",
  operation: "chat",
  name: "model.call",
  started_at: null,
  status: "completed",
  ...overrides,
});

const event = (
  overrides: Partial<FlowEvent> & Pick<FlowEvent, "event_id" | "event_name">,
): FlowEvent => ({
  occurred_at: null,
  attempt_id: "attempt-1",
  ...overrides,
});

describe("aggregateMessageFlow", () => {
  it("groups request attempts under logical model calls and leaves tools distinct", () => {
    const steps = aggregateMessageFlow(
      [
        span({ span_id: "call-1", started_at: "2026-01-01T00:00:00Z" }),
        span({ span_id: "call-2", started_at: "2026-01-01T00:00:02Z" }),
        span({
          span_id: "request-1",
          operation: "request_attempt",
          parent_span_id: "call-1",
          request_attempt_index: 1,
          status: "failed",
        }),
        span({
          span_id: "request-2",
          operation: "request_attempt",
          parent_span_id: "call-1",
          request_attempt_index: 2,
        }),
        span({
          span_id: "tool-1",
          span_type: "Tool",
          operation: "execute",
          name: "lookup",
          tool_key: "lookup",
          started_at: "2026-01-01T00:00:03Z",
        }),
        span({
          span_id: "tool-2",
          span_type: "Tool",
          operation: "execute",
          name: "lookup",
          tool_key: "lookup",
          started_at: "2026-01-01T00:00:04Z",
        }),
      ],
      [],
    );

    expect(steps.map(({ kind }) => kind)).toEqual([
      "model",
      "model",
      "tool",
      "tool",
    ]);
    expect(steps[0].attemptCount).toBe(2);
    expect(steps[0].detailSpans.map(({ span_id }) => span_id)).toEqual([
      "request-1",
      "request-2",
    ]);
    expect(steps.slice(2).map(({ key }) => key)).toEqual([
      "span:tool-1",
      "span:tool-2",
    ]);
  });

  it("reassociates a late parent, orders missing timestamps deterministically, and retains unrelated records", () => {
    const steps = aggregateMessageFlow(
      [
        span({
          span_id: "request-1",
          operation: "request_attempt",
          parent_span_id: "late-call",
          request_attempt_index: 1,
        }),
        span({
          span_id: "subagent-1",
          span_type: "SubAgent",
          operation: "run",
          name: "research",
        }),
        span({ span_id: "late-call" }),
        span({
          span_id: "error-1",
          span_type: "Hook",
          operation: "guard",
          status: "failed",
          error_type: "blocked",
        }),
        span({
          span_id: "orphan-request",
          operation: "request_attempt",
          parent_span_id: "missing-call",
          request_attempt_index: 1,
        }),
      ],
      [],
    );

    expect(steps.map(({ key }) => key)).toEqual([
      "span:error-1",
      "span:late-call",
      "span:orphan-request",
      "span:subagent-1",
    ]);
    expect(steps[1].detailSpans.map(({ span_id }) => span_id)).toEqual([
      "request-1",
    ]);
    expect(steps[0].exceptionTargetSpanId).toBe("error-1");
  });

  it("coalesces approval events by request ID and points linked exceptions at their target span", () => {
    const steps = aggregateMessageFlow(
      [span({ span_id: "model-1" })],
      [
        event({
          event_id: "approval-1",
          event_name: "approval.requested",
          approval_request_id: "approval-id",
          occurred_at: "2026-01-01T00:00:01Z",
        }),
        event({
          event_id: "approval-2",
          event_name: "approval.resolved",
          approval_request_id: "approval-id",
          occurred_at: "2026-01-01T00:00:02Z",
        }),
        event({
          event_id: "retry-event",
          event_name: "span.event",
          span_id: "model-1",
          occurred_at: "2026-01-01T00:00:03Z",
          metadata: {
            event_type: "model.retry_scheduled",
            links: [{ relation_type: "cause", obs_span_id: "request-1" }],
          },
        }),
      ],
    );

    const approval = steps.find(({ kind }) => kind === "approval");
    const model = steps.find(({ key }) => key === "span:model-1");
    expect(approval?.events.map(({ event_id }) => event_id)).toEqual([
      "approval-1",
      "approval-2",
    ]);
    expect(model?.events.map(({ event_id }) => event_id)).toEqual([
      "retry-event",
    ]);
    expect(model?.exceptionTargetSpanId).toBe("request-1");
  });

  it("does not attach spanless exceptions to approvals or clear an existing target", () => {
    const steps = aggregateMessageFlow(
      [
        span({
          span_id: "failed-model",
          status: "failed",
          error_type: "provider_error",
        }),
      ],
      [
        event({
          event_id: "approval-blocked",
          event_name: "approval.blocked",
          approval_request_id: "approval-id",
        }),
        event({
          event_id: "spanless-error",
          event_name: "span.event",
          metadata: { event_type: "model.error" },
        }),
        event({
          event_id: "model-error",
          event_name: "span.event",
          span_id: "failed-model",
          metadata: { event_type: "model.error" },
        }),
      ],
    );

    const approval = steps.find(({ kind }) => kind === "approval");
    const model = steps.find(({ key }) => key === "span:failed-model");
    const spanlessError = steps.find(
      ({ key }) => key === "event:spanless-error",
    );
    expect(approval?.events.map(({ event_id }) => event_id)).toEqual([
      "approval-blocked",
    ]);
    expect(spanlessError?.kind).toBe("exception");
    expect(model?.exceptionTargetSpanId).toBe("failed-model");
    expect(model?.events.map(({ event_id }) => event_id)).toEqual([
      "model-error",
    ]);
  });

  it("targets failed model attempts and subagents for waterfall navigation", () => {
    const steps = aggregateMessageFlow(
      [
        span({ span_id: "model", status: "completed" }),
        span({
          span_id: "failed-request",
          operation: "request_attempt",
          parent_span_id: "model",
          status: "failed",
          has_error: true,
        }),
        span({
          span_id: "failed-subagent",
          span_type: "SubAgent",
          operation: "run",
          status: "failed",
          has_error: true,
        }),
      ],
      [],
    );

    expect(
      steps.find(({ key }) => key === "span:model")?.exceptionTargetSpanId,
    ).toBe("failed-request");
    expect(
      steps.find(({ key }) => key === "span:failed-subagent")
        ?.exceptionTargetSpanId,
    ).toBe("failed-subagent");
  });

  it("retains subagent relation events on their source step", () => {
    const steps = aggregateMessageFlow(
      [
        span({
          span_id: "starting-tool",
          span_type: "Tool",
          operation: "execute",
          tool_key: "start_subagent",
        }),
        span({
          span_id: "subagent",
          span_type: "SubAgent",
          operation: "run",
        }),
      ],
      [
        event({
          event_id: "subagent-link",
          event_name: "span.event",
          span_id: "starting-tool",
          metadata: {
            event_type: "link.added",
            links: [
              { relation_type: "starts_subagent", obs_span_id: "subagent" },
            ],
          },
        }),
      ],
    );

    expect(
      steps
        .find(({ key }) => key === "span:starting-tool")
        ?.events.map(({ event_id }) => event_id),
    ).toEqual(["subagent-link"]);
  });

  it("uses stable IDs to merge overlapping span and event pages", () => {
    expect(
      mergeSpanPages(
        [span({ span_id: "one", status: "running" })],
        [
          span({ span_id: "one", status: "completed" }),
          span({ span_id: "two" }),
        ],
      ).map(({ span_id, status }) => [span_id, status]),
    ).toEqual([
      ["one", "completed"],
      ["two", "completed"],
    ]);
    expect(
      mergeEventPages(
        [event({ event_id: "one", event_name: "old" })],
        [event({ event_id: "one", event_name: "new" })],
      ).map(({ event_id, event_name }) => [event_id, event_name]),
    ).toEqual([["one", "new"]]);
  });

  it("preserves expansion state for steps whose stable keys remain after pagination", () => {
    const steps = aggregateMessageFlow(
      [
        span({ span_id: "call-1" }),
        span({ span_id: "tool-1", span_type: "Tool" }),
      ],
      [],
    );

    expect(
      preserveExpandedSteps(
        { "span:call-1": true, "span:removed": true },
        steps,
      ),
    ).toEqual({ "span:call-1": true });
  });

  it("scopes spans and events to the selected attempt", () => {
    const steps = aggregateMessageFlow(
      [
        span({ span_id: "current" }),
        span({ span_id: "previous", attempt_id: "attempt-0" }),
      ],
      [
        event({ event_id: "current-event", event_name: "approval.requested" }),
        event({
          event_id: "previous-event",
          event_name: "approval.requested",
          attempt_id: "attempt-0",
        }),
      ],
      "attempt-1",
    );

    expect(steps.map(({ key }) => key)).toEqual([
      "approval:current-event",
      "span:current",
    ]);
  });

  it("keeps shell Jev Guard spans out of tool steps when tool_key is set", () => {
    const steps = aggregateMessageFlow(
      [
        span({
          span_id: "jev-shell",
          span_type: "Guard",
          operation: "jev.shell",
          name: "jev",
          tool_key: "execute_shell_command",
          status: "rejected",
          started_at: "2026-01-01T00:00:01Z",
          jev: {
            stage: "shell",
            action: "block",
            reason_codes: ["credential_exposure"],
          },
        }),
      ],
      [],
    );
    expect(steps).toHaveLength(1);
    expect(steps[0].kind).toBe("guard");
    expect(steps[0].primarySpan?.span_id).toBe("jev-shell");
  });

  it("promotes Jev Guard spans into inspectable guard steps", () => {
    const steps = aggregateMessageFlow(
      [
        span({
          span_id: "jev-1",
          span_type: "Guard",
          operation: "jev.user_input",
          name: "jev",
          status: "rejected",
          started_at: "2026-01-01T00:00:01Z",
          jev: {
            stage: "user_input",
            action: "block",
            reason_codes: ["prompt_injection"],
            scores: { prompt_injection: 0.9 },
          },
        }),
      ],
      [],
    );
    expect(steps).toHaveLength(1);
    expect(steps[0].kind).toBe("guard");
    expect(steps[0].primarySpan?.span_id).toBe("jev-1");
    expect(steps[0].exceptionTargetSpanId).toBeUndefined();
  });
});

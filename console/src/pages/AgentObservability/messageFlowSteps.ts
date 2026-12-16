/** Span payload returned by the observability run span endpoints. */
import type { ObservedJevDecision } from "./jevDecision";

export type FlowSpan = {
  span_id: string;
  attempt_id: string | null;
  parent_span_id?: string | null;
  span_type: string;
  operation: string;
  name: string;
  started_at: string | null;
  status: string | null;
  ended_at?: string | null;
  duration_us?: number | null;
  technical_status?: string | null;
  error_type?: string | null;
  has_error?: boolean | number;
  request_attempt_index?: number | null;
  tool_key?: string | null;
  subagent?: Record<string, unknown> | null;
  links?: FlowRelation[];
  jev?: ObservedJevDecision | null;
  [key: string]: unknown;
};

/** Event payload returned by the observability run events endpoint. */
export type FlowEvent = {
  event_id: string;
  event_name: string;
  occurred_at: string | null;
  attempt_id: string | null;
  span_id?: string | null;
  approval_request_id?: string | null;
  metadata?: {
    event_type?: string;
    links?: FlowRelation[];
  };
};

export type FlowRelation = {
  relation_type?: string;
  obs_run_id?: string;
  obs_attempt_id?: string;
  obs_span_id?: string;
  target_unavailable?: boolean;
};

export type MessageFlowStepKind =
  | "model"
  | "tool"
  | "guard"
  | "subagent"
  | "approval"
  | "exception";

export type MessageFlowStep = {
  key: string;
  kind: MessageFlowStepKind;
  primarySpan: FlowSpan | null;
  detailSpans: FlowSpan[];
  events: FlowEvent[];
  at: string | null;
  attemptCount?: number;
  exceptionTargetSpanId?: string;
};

const isModelCall = (span: FlowSpan) =>
  span.span_type === "LLM" && span.operation === "chat";

const isRequestAttempt = (span: FlowSpan) =>
  span.span_type === "LLM" && span.operation === "request_attempt";

const isToolExecution = (span: FlowSpan) =>
  span.span_type === "Tool" || Boolean(span.tool_key);

const isJevGuard = (span: FlowSpan) =>
  span.span_type === "Guard" &&
  (Boolean(span.jev) || String(span.operation || "").startsWith("jev."));

const isFailedSpan = (span: FlowSpan) =>
  span.has_error === true ||
  span.has_error === 1 ||
  String(span.technical_status || "").toUpperCase() === "ERROR" ||
  Boolean(span.error_type) ||
  ["failed", "timed_out", "rejected"].includes(
    String(span.status || "").toLowerCase(),
  );

function eventType(event: FlowEvent) {
  return event.metadata?.event_type || event.event_name;
}

function isApprovalEvent(event: FlowEvent) {
  return (
    Boolean(event.approval_request_id) ||
    event.event_name.startsWith("approval.")
  );
}

function isExceptionEvent(event: FlowEvent) {
  const name = eventType(event).toLowerCase();
  return (
    name.includes("exception") ||
    name.includes("error") ||
    name.includes("retry_scheduled") ||
    name.includes("blocked")
  );
}

function linkedSpanId(relations?: FlowRelation[]) {
  return relations?.find((relation) => relation.obs_span_id)?.obs_span_id;
}

function timestamp(value: string | null | undefined) {
  if (!value) return Number.POSITIVE_INFINITY;
  const milliseconds = Date.parse(value);
  return Number.isFinite(milliseconds)
    ? milliseconds
    : Number.POSITIVE_INFINITY;
}

function compareRows(
  left: Pick<MessageFlowStep, "key" | "at">,
  right: Pick<MessageFlowStep, "key" | "at">,
) {
  return (
    timestamp(left.at) - timestamp(right.at) ||
    left.key.localeCompare(right.key)
  );
}

function compareAttempts(left: FlowSpan, right: FlowSpan) {
  const leftIndex = left.request_attempt_index;
  const rightIndex = right.request_attempt_index;
  if (typeof leftIndex === "number" && typeof rightIndex === "number") {
    return leftIndex - rightIndex || left.span_id.localeCompare(right.span_id);
  }
  if (typeof leftIndex === "number") return -1;
  if (typeof rightIndex === "number") return 1;
  return (
    timestamp(left.started_at) - timestamp(right.started_at) ||
    left.span_id.localeCompare(right.span_id)
  );
}

/** Merge paged span results by the stable backend span ID. Later page values win. */
export function mergeSpanPages(
  current: FlowSpan[],
  incoming: FlowSpan[],
): FlowSpan[] {
  const byId = new Map(current.map((span) => [span.span_id, span]));
  incoming.forEach((span) => byId.set(span.span_id, span));
  return [...byId.values()];
}

/** Merge paged event results by the stable backend event ID. Later page values win. */
export function mergeEventPages(
  current: FlowEvent[],
  incoming: FlowEvent[],
): FlowEvent[] {
  const byId = new Map(current.map((event) => [event.event_id, event]));
  incoming.forEach((event) => byId.set(event.event_id, event));
  return [...byId.values()];
}

/**
 * Build user-facing steps from the backend's actual Span and event payloads.
 * Request-attempt spans belong to their logical `chat` span by parent_span_id.
 */
export function aggregateMessageFlow(
  spans: FlowSpan[],
  events: FlowEvent[],
  attemptId?: string,
): MessageFlowStep[] {
  const scopedSpans = attemptId
    ? spans.filter((span) => span.attempt_id === attemptId)
    : spans;
  const scopedEvents = attemptId
    ? events.filter((event) => event.attempt_id === attemptId)
    : events;
  const modelSpans = scopedSpans.filter(isModelCall);
  const modelIds = new Set(modelSpans.map((span) => span.span_id));
  const requestAttempts = scopedSpans.filter(isRequestAttempt);
  const requestsByParent = new Map<string, FlowSpan[]>();

  requestAttempts.forEach((request) => {
    const parentId = request.parent_span_id;
    if (!parentId || !modelIds.has(parentId)) return;
    const requests = requestsByParent.get(parentId) || [];
    requests.push(request);
    requestsByParent.set(parentId, requests);
  });

  const steps: MessageFlowStep[] = modelSpans.map((span) => {
    const detailSpans = (requestsByParent.get(span.span_id) || []).sort(
      compareAttempts,
    );
    const failedRequest = [...detailSpans].reverse().find(isFailedSpan);
    return {
      key: `span:${span.span_id}`,
      kind: "model",
      primarySpan: span,
      detailSpans,
      events: [],
      at: span.started_at,
      ...(failedRequest
        ? { exceptionTargetSpanId: failedRequest.span_id }
        : isFailedSpan(span)
        ? { exceptionTargetSpanId: span.span_id }
        : {}),
      ...(detailSpans.length ? { attemptCount: detailSpans.length } : {}),
    };
  });

  const associatedRequests = new Set(
    [...requestsByParent.values()].flatMap((requests) =>
      requests.map((request) => request.span_id),
    ),
  );
  requestAttempts
    .filter((request) => !associatedRequests.has(request.span_id))
    .forEach((request) => {
      steps.push({
        key: `span:${request.span_id}`,
        kind: "model",
        primarySpan: request,
        detailSpans: [],
        events: [],
        at: request.started_at,
        attemptCount: 1,
        ...(isFailedSpan(request)
          ? { exceptionTargetSpanId: request.span_id }
          : {}),
      });
    });

  scopedSpans
    .filter((span) => !isModelCall(span) && !isRequestAttempt(span))
    .forEach((span) => {
      if (isToolExecution(span)) {
        steps.push({
          key: `span:${span.span_id}`,
          kind: "tool",
          primarySpan: span,
          detailSpans: [],
          events: [],
          at: span.started_at,
          ...(isFailedSpan(span)
            ? { exceptionTargetSpanId: span.span_id }
            : {}),
        });
        return;
      }
      if (isJevGuard(span)) {
        steps.push({
          key: `span:${span.span_id}`,
          kind: "guard",
          primarySpan: span,
          detailSpans: [],
          events: [],
          at: span.started_at,
          ...(span.jev?.failed || span.status === "failed"
            ? { exceptionTargetSpanId: span.span_id }
            : {}),
        });
        return;
      }
      if (span.span_type === "SubAgent") {
        steps.push({
          key: `span:${span.span_id}`,
          kind: "subagent",
          primarySpan: span,
          detailSpans: [],
          events: [],
          at: span.started_at,
          ...(isFailedSpan(span)
            ? { exceptionTargetSpanId: span.span_id }
            : {}),
        });
        return;
      }
      if (!isFailedSpan(span)) return;
      steps.push({
        key: `span:${span.span_id}`,
        kind: "exception",
        primarySpan: span,
        detailSpans: [],
        events: [],
        at: span.started_at,
        exceptionTargetSpanId: span.span_id,
      });
    });

  const approvals = new Map<string, MessageFlowStep>();
  scopedEvents.filter(isApprovalEvent).forEach((event) => {
    const id = event.approval_request_id || event.event_id;
    const key = `approval:${id}`;
    let step = approvals.get(key);
    if (!step) {
      step = {
        key,
        kind: "approval",
        primarySpan: null,
        detailSpans: [],
        events: [],
        at: event.occurred_at,
      };
      approvals.set(key, step);
    }
    step.events.push(event);
    if (timestamp(event.occurred_at) < timestamp(step.at)) {
      step.at = event.occurred_at;
    }
  });
  steps.push(...approvals.values());

  const stepForSpan = (spanId: string | null | undefined) => {
    if (!spanId) return undefined;
    return steps.find(
      (step) =>
        step.primarySpan?.span_id === spanId ||
        step.detailSpans.some((span) => span.span_id === spanId),
    );
  };

  scopedEvents
    .filter((event) => eventType(event) === "link.added")
    .forEach((event) => {
      stepForSpan(event.span_id)?.events.push(event);
    });

  scopedEvents
    .filter((event) => isExceptionEvent(event) && !isApprovalEvent(event))
    .forEach((event) => {
      const owner = stepForSpan(event.span_id);
      if (owner) {
        owner.events.push(event);
        owner.exceptionTargetSpanId =
          linkedSpanId(event.metadata?.links) || owner.exceptionTargetSpanId;
        return;
      }
      steps.push({
        key: `event:${event.event_id}`,
        kind: "exception",
        primarySpan: null,
        detailSpans: [],
        events: [event],
        at: event.occurred_at,
        ...(linkedSpanId(event.metadata?.links)
          ? { exceptionTargetSpanId: linkedSpanId(event.metadata?.links) }
          : {}),
      });
    });

  return steps.sort(compareRows);
}

/** Keep expansion state keyed by step ID as later pages rebuild the rows. */
export function preserveExpandedSteps(
  expanded: Record<string, boolean>,
  steps: MessageFlowStep[],
): Record<string, boolean> {
  const visibleKeys = new Set(steps.map((step) => step.key));
  return Object.fromEntries(
    Object.entries(expanded).filter(
      ([key, isExpanded]) => visibleKeys.has(key) && isExpanded,
    ),
  );
}

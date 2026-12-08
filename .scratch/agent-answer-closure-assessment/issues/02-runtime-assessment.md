Status: resolved
Type: task
Blocked by: 01

# Answer Closure Assessment in Stop completion

Implement the runtime behavior described in `../spec.md` using the completed source switch from ticket 01. Integrate assessment into the main Agent's existing Stop completion flow, reuse its configured model, assess only current user input and candidate answer, and preserve the same AgentLoop tools and context when continuing.

Acceptance criteria:

- Resolved and explicitly unable outcomes complete the candidate.
- Unresolved outcomes include a concise gap instruction and continue the AgentLoop.
- Up to three automatic continuation turns are allowed, then the latest candidate completes.
- Natural loop completion and iteration-limit completion are covered. Explicit stops, approval waits, subagents, and background work are excluded.
- The feature flag is captured for the Answer Turn and remains stable across continuations.
- Assessment errors are hidden and return the current candidate unchanged.
- Verify externally visible behavior through AgentRunner query handler integration tests.

## Answer

Integrated Answer Closure Assessment into the standard Agent Stop completion lifecycle. Each Answer Turn captures the source switch once, assesses the current user input and candidate with the main Agent's configured model, and continues the same AgentLoop with a concise gap instruction up to three times. Resolved and unable judgments proceed to the existing Stop gate. Assessment errors silently preserve the candidate. Goals, explicit stops, approval waits, scheduled/background work, and subagents are excluded.

Added query handler and lifecycle coverage for completion, continuation, the cap, exclusions, switch stability, disabled behavior, and silent failure. Runtime and source config validation passed with 137 tests, and adjacent query-boundary, Goal lifecycle, and Stop append coverage passed with 117 tests after excluding six baseline failures. Those six `test_any_exception_after_append_phase_cannot_retry_or_dump_body` cases fail identically on the integration base because they pass obsolete `backoff_base` and `backoff_cap` arguments to `_stream_retry_attempt`.

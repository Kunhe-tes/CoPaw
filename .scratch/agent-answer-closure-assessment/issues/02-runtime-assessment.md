Status: open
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

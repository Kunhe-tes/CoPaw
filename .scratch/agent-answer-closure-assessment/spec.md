Status: ready-for-agent

# Agent Answer Closure Assessment

## Problem Statement

An Agent can finish its loop with a response that neither solves the user's current request nor clearly says it cannot be solved. The current completion path may then return that incomplete response without another analysis attempt.

## Solution

Add an optional source system feature switch that assesses candidate responses before the existing Stop completion flow accepts them. When enabled, the Agent's configured model judges whether the current user input has been resolved, whether the response clearly states inability, or whether more analysis is needed. For an unresolved response, the Agent receives a concise description of the gap and continues its existing loop with its current context and capabilities. The assessment applies to user-facing main Agent answers and defaults to disabled.

## User Stories

1. As a source system administrator, I want to enable Answer Closure Assessment for my source, so that user-facing Agent answers receive a completion check.
2. As a source system administrator, I want the feature switch to default to disabled, so that I can opt in after reviewing the additional model calls.
3. As a source system administrator, I want to save and reload the switch through the existing source system configuration experience, so that the setting is durable and manageable with other system features.
4. As a user, I want an answer that resolves my current request to be accepted as complete, so that the assessment does not create unnecessary follow-up turns.
5. As a user, I want an answer that clearly explains the Agent cannot solve my request to be accepted as complete, so that a transparent limitation is not mistaken for an unfinished answer.
6. As a user, I want an answer that neither resolves my request nor explains inability to trigger further analysis, so that the Agent gets another opportunity to help.
7. As a user, I want the follow-up instruction to identify the detected gap, so that the Agent can focus its next analysis on what is missing.
8. As a user, I want follow-up analysis to retain the current AgentLoop context and tools, so that the Agent can continue its work without losing prior progress or capabilities.
9. As a user, I want the Agent to reassess each follow-up answer, so that it can stop when it resolves the request or clearly explains inability.
10. As a source system administrator, I want automatic follow-up limited to three continuation turns per user question, so that an unresolved assessment cannot cause an unbounded loop.
11. As a user, I want the last candidate answer returned when the continuation limit is reached, so that the request still receives the Agent's latest response.
12. As a user, I want an assessment model failure to return the candidate answer unchanged and without a user-visible error, so that an optional check does not expose its internal failure.
13. As a user, I want natural AgentLoop completion and completion at the iteration limit to receive the assessment, so that both normal completion paths use the same closure rule.
14. As a user, I want an explicit stop request to end without assessment, so that my stop action remains respected.
15. As a user, I want an approval wait to remain outside response assessment, so that an approval prompt is not treated as a completed answer.
16. As a user, I want the switch to cover user-facing main Agent answers across channels within its source, so that the feature has consistent source-wide behavior.
17. As a source system administrator, I want subagent and background work excluded from separate assessment, so that intermediate outputs and scheduled work are not treated as user-facing answers.
18. As a user, I want the switch value captured when my Answer Turn begins and retained through its continuations, so that changing configuration mid-answer does not change that turn's behavior.
19. As a user, I want the assessment model to reuse the Agent's configured model, so that the feature follows the source's existing model configuration.
20. As a user, I want the assessment to consider only my current input and the candidate answer, so that the judgment stays focused on whether this request was answered.

## Implementation Decisions

- Add an optional boolean under the existing source system feature switches. Its default is disabled.
- Integrate the assessment as a built-in decision in the existing Stop completion flow, following the unified completion boundary in ADR 0020.
- Read the source switch when the Answer Turn begins and retain that value for all continuation turns in that Answer Turn.
- Assess the current user input and candidate assistant response with the Agent's configured model.
- Interpret the result as one of three outcomes: resolved, explicitly unable to resolve, or unresolved. The first two allow completion. The unresolved outcome carries a concise gap description into the same AgentLoop.
- Permit the existing AgentLoop context and tools during continuation and cap continuation at three turns. Return the most recent candidate after the cap.
- On assessment failure, return the candidate response unchanged and keep the failure invisible to the user.
- Apply assessment to direct user-facing main AgentLoop answers across channels. Exclude explicit user stops, approval waits, subagents, background work, and the separate Goal Finalization delivery flow.

## Testing Decisions

- Tests should exercise externally visible answer behavior through the highest existing runtime seam. They should verify when assessment runs, which outcomes complete or continue, preservation of Agent capabilities, the continuation cap, and unchanged silent fallback on assessment failure.
- Use the AgentRunner query handler integration seam to cover the Stop completion and continuation lifecycle. Existing tests there already cover Stop blocking, follow-up turns, and budget exhaustion.
- Use the source system configuration registry and workbench seam to verify that the source-scoped switch defaults off and can be saved and reloaded.
- Keep assertions on returned responses, assessment calls, continuation count, and persisted configuration behavior. Avoid tests coupled to private helper structure.

## Out of Scope

- Selecting a separate assessment model or adding model configuration.
- Assessing subagent, scheduled, or other background outputs independently.
- Reassessing turns after an explicit user stop or while waiting for approval.
- Assessing or retrying Goal Finalization deliveries, which use a separate tool-free completion flow.
- Exposing assessment status, failure details, or the gap description as a separate user-facing UI element.
- Changing the Agent's existing tools, permissions, or capabilities during continuation.

## Further Notes

- The domain term **Answer Closure Assessment（回答闭环判定）** is defined in the project glossary.
- The architectural decision is recorded in ADR 0056.

Status: resolved
Type: task

# Source-scoped Answer Closure Assessment switch

Implement and expose the disabled-by-default source system feature switch described in `../spec.md`. Ensure current and effective source configuration accept, resolve, save, and reload the switch, and add the corresponding System Config control through the existing registry/workbench pattern.

Acceptance criteria:

- Missing switch values resolve to false.
- Admins can edit, save, and reload the source-scoped switch.
- Existing source configuration values remain preserved.
- Runtime access exposes the effective switch value for an Answer Turn.
- Verify behavior with focused source-system config and Console tests.

## Answer
Status: resolved

Registered `feature_switches.answer_closure_assessment_enabled` with a false default, exposed its effective value through source config runtime access, and added the System Config switch. Focused persistence and Console registry coverage pass.

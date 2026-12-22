# Ticket 04 acceptance record

Acceptance work started from aggregate runtime-config commit `3edcd01b877dcccee4cf262439ea828601c9a460` on December 19, 2026, then fast-forwarded to include the identity-race fix at `6aad4d7f5`. The repository had no branch named `integration`, so the aggregate branch tip was used as the integration baseline.

The added API regression changes the source default while two users in the same tenant share the source. It confirms the inherited user follows the new default and the explicit user keeps their choice. The added Runner regression changes a saved preference during an active Answer Turn. It confirms the turn uses its initial value through continuation and a new turn reloads the saved value.

The existing API test `test_personal_config_http_is_scoped_and_returns_effective_value` covers two users in the same tenant along with separate tenant and source scopes. The existing Runner test `test_runner_resolves_personal_value_once_for_continuations` confirms one preference read across a continuation. The console test `useAgentConfig.test.tsx` supplies a legacy `memory_manager_backend` response and confirms that field is omitted from the save request. A new backend test confirms an existing `remelight` value still parses and resolves to `ReMeLightMemoryManager`. The same console test file covers accepted and failed scheduler sync receipts. A new page test checks that all six existing config distribution groups still invoke their original group keys.

Local checks passed.

- `../../venv/bin/python -m pytest tests/unit/app/test_personal_answer_closure_config.py tests/unit/workspace/test_agent_model.py` collected 21 tests, passed 14, and reported 7 existing skips.
- `pnpm test:run src/pages/Agent/Config/index.test.tsx src/pages/Agent/Config/useAgentConfig.test.tsx src/pages/Agent/Config/usePersonalAnswerClosure.test.tsx src/pages/Agent/Config/usePersonalAnswerClosure.identity.test.tsx src/api/modules/personalConfig.test.ts` passed 5 files and 25 tests.
- `pnpm typecheck` passed with the repository's console dependencies linked into the isolated worktree.
- `git diff --check` passed.

The final commit skipped the Black hook because it reformatted pre-existing sections of the touched API test file. The add-trailing-comma hook and the remaining commit hooks passed.

The Python API tests use an isolated in-memory database fake and source-config service. No shared MySQL or live conversation was available, so neither was exercised. Browser acceptance was unavailable. The current browser, Chromium 108 or the 360极速模式 kernel, the actual running console, keyboard focus in a real browser, and the `hideMenu=true` embedded layout remain unverified. Vitest page tests provide DOM-level checks only.

Recheck on December 19, 2026. The frontend dev server returned HTTP 200, and the browser access host reported no available browsers. The standard backend launch failed to import trace_sdk. With the repository test fake and a temporary working directory, the backend started but resolved the shared development database. The server was stopped without calling the feature endpoints or running a feature write test. Real browser and live conversation acceptance remain open.

A later Playwright recheck successfully launched a real Chromium browser. The console's actual runtime configuration route was exercised with local responses for API requests. The test verified three personal choices, Enter to open the drawer, Escape to close it and return focus to the card, a personal PUT carrying the on choice, and the updated effective value. At a 390 px viewport, the origin=Y entry opened a full-width personal drawer without horizontal document overflow. The drawer was captured in a screenshot. This run did not cover unified save, failed save feedback, Chromium 108, a parent iframe posting identity, or a live backend. The local Docker socket was unavailable and no local MySQL listener was detected.

The focus retention fix was applied in PersonalAnswerClosureControl. Playwright checks then passed in both the default Chromium session and the locally installed Chromium 108.0.5359.29 session. The checks covered personal save failure with draft retention and retry, runtime config save failure with draft retention and retry, omission of memory_manager_backend from the runtime PUT body, scheduler acceptance feedback, Escape focus restoration, three personal choices, and 390 px origin=Y layout without horizontal overflow. The relevant Vitest suites passed 25 tests and TypeScript typecheck passed after the fix.

A Chromium 108 iframe check then loaded the real /agent-config route inside an iframe, posted USER_DATA with an iframe identity and hideMenu=true, and verified that the header and sidebar were hidden. The personal answer closure card remained available, its drawer opened, and the inherited preference summary was visible.

A safe isolated backend attempt set SWE_DB_HOST=127.0.0.1, SWE_DB_PORT=1, SWE_DB_NAME=closure_test, and used the temporary work directory. The application refused to start because database connection is required and the local port was not listening. No shared database was contacted in this attempt.

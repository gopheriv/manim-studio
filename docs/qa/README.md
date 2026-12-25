# QA: feature tracker and errors log

Two spreadsheets record what Manim Studio does and how well it does it. Both are UTF-8 CSV with a byte-order mark, so Excel opens them with the right characters.

| File | One row per | Key columns |
| --- | --- | --- |
| [feature_tracker.csv](feature_tracker.csv) | user story (F01–F149) | Expected behaviour, Source files, Test method, Status, Test result, Error IDs, Retest result |
| [errors_log.csv](errors_log.csv) | error found (E01–E34) | Story IDs, Severity, Steps, Expected, Actual, Status, Fix, Tests added or changed, Retest result |

The tracker is the single list of features: add a story there when a feature is added, and correct its expected behaviour when the behaviour changes. A story's `Error IDs` link to rows of the errors log, and each error names the stories it affects.

## Status

Tracker `Status`:

- `untested`: not tested in the current cycle.
- `pass`: tested and behaved as expected; the retest passed too.
- `fail`: an error was found; it is open in the errors log.
- `fixed`: the fix landed but has not been retested.
- `retested`: the fix was retested and the story now behaves as expected.

A cycle ends with every row at `pass` or `retested`. The `Retest result` column says what was rerun after the fixes, for every row.

Errors log `Status` is `open`, `fixed` or `retested`. `Severity` is **Logic** (a wrong result, data in the wrong place, a race) or **UX** (works, but misleading, confusing or hard to use with a keyboard).

## Cycle of 4–5 December 2026

**Inventory.** Every feature of the web editor, the API and worker routers, rendering, accounts, quotas, AI, the catalog, templates, assets, history, exports and hosted controls has a story. The cycle added 43 stories (F107–F149: hosted accounts, limits, operations, render storage and the catalog families) and corrected F04, F06, F10, F15, F21, F36 and F76 where the code had moved on. Every e2e spec is cited by at least one story.

**Result.** 149 stories: 138 `pass`, 11 `retested`. Six new errors (E29–E34: 2 Logic, 4 UX), all fixed and retested:

| Error | Severity | What was wrong |
| --- | --- | --- |
| E29 | UX | A refused hosted sign-in cleared the username and left focus nowhere. |
| E30 | UX | The Account dialog did not take focus; Escape, Tab and focus return did not work. |
| E31 | UX | Hosted AI Search offered Refresh Manim docs, which the hosted API always refuses. |
| E32 | UX | The hosted editor said LOCAL WORKSPACE and 'Project saved locally.' |
| E33 | Logic | While an example opened, the project name, scene list, scene buttons, Delete project and Import stayed live. |
| E34 | Logic | While an example opened, Ctrl+S saved and Ctrl+Enter compiled the project being replaced. |

**How it was tested.**

- Local: the full Playwright suite (`npx playwright test`), the fixture specs (`MANIM_STUDIO_E2E_PROPOSALS=1` for proposal-decisions and ai-pipeline, `MANIM_STUDIO_E2E_VISION=1` for vision-review, `MANIM_STUDIO_E2E_REMOTE=1` for remote-contract), `pytest` in `services/api`, and `npm run typecheck`, `npm run lint` and `npm test` in `apps/web`.
- Hosted: a local HTTPS stack, with the API in hosted mode (`MANIM_STUDIO_ACCESS_MODE=hosted`, public origin `https://localhost:5443`) behind a TLS proxy, synthetic accounts and the operator CLI. On it ran the hosted Playwright specs (`MANIM_STUDIO_E2E_HOSTED_URL`, `MANIM_STUDIO_E2E_HOSTED_ACCOUNTS`, `MANIM_STUDIO_E2E_OPERATOR`, `MANIM_STUDIO_E2E_LOCAL_CERT=1`), API and browser probes, and a second API run with tiny limits (4-byte storage quota, 2 previews and 2 AI calls a minute, 4 KB request bodies). The probes were throwaway scripts with local paths and test credentials, so they are not in the repository; each row says what they checked.

| Check | Before the fixes (4 Dec) | After the fixes (5 Dec) |
| --- | --- | --- |
| Local Playwright | 56 passed, 19 skipped (hosted and fixture specs, run separately) | 56 passed, 1 timed out, 19 skipped; the timed-out test passed on rerun (see below), and the changed tests (block-editing, F03 F04, F72 F73 F76) passed again with their new checks |
| Proposal and vision fixtures | 6 passed; 1 passed | 6 passed; 1 passed |
| Hosted lifecycle spec | 5 of 6 passed (see the download note below); E29–E32 were found with browser probes the spec did not cover | 5 of 6 pass with the new checks for E29–E32; browser probes confirm the focus fixes and the download |
| Hosted beta spec | test 1 passes | test 1 passes; test 2 passes the hosted save toast and stops at the preview (needs Linux) |
| pytest | 483 passed, 2 skipped | 486 passed, 2 skipped (the Unix-socket sandbox tests and the PostgreSQL role test); the extra tests came with PR #22, and this branch changes no backend code |
| Web unit tests, typecheck, lint | 75 passed; clean; 3 existing warnings | 81 passed; clean; the same 3 warnings |

## Limits of a Windows test machine

- Hosted previews and renders need the Linux render sandbox. On Windows the hosted API answers 503 'Hosted rendering requires a configured Linux render sandbox.', so hosted-beta tests 2–6, `e2e/hosted-restore.spec.ts`, the socket sandbox tests and the PostgreSQL parts of `tests/test_provision_database.py` run on Linux CI and the hosted release gate.
- In `e2e/hosted-lifecycle.spec.ts`, 'Download my data' is cancelled by the browser before any request reaches the local TLS proxy. The same click in a standalone browser probe saves the ZIP, the API export passes, and the test passes on the Linux hosted gate, so this is a quirk of the Windows harness.
- Native ManimCE previews are slow on an 8 GB machine with other applications open. `e2e/foundation-catalog.spec.ts` waits 90 s for a preview frame; after the fixes it timed out while about 1 GB of memory was free (frames took up to 100 s instead of about 9 s) and passed when the machine was quieter. The API's rendering code is unchanged on this branch.

## Follow-ups

- 'Download my data' is a plain link. When two exports are already being prepared, the API answers 429 'Another data export is being prepared…', and the browser shows a failed download instead of that message. Rare in a pilot; fetching the export and showing the reason would fix it.

# ADR-016 AI animation pipeline

**Status** Accepted. The pipeline runs locally against the fixture provider end to end (storyboard, blocks, compile, visual twin, preview render, vision, review, final 1080p MP4). A live run through the Codex CLI login with `gpt-6.1-sol` at high reasoning produced a reviewed 1080p MP4. See [Verification](#verification).

## Context

The editor already had separate AI and checking steps:
- graph generation from a prompt;
- compile-error repair;
- an approximate preview;
- sampled visual checks after a render;
- an on-demand vision review;
- preview and final rendering.

Each was a manual step. A user describing a mathematical idea still had to sequence generation, compilation, rendering and inspection, and interpret the results. The goal is one prompt that ends at a reviewed, previewed candidate. Generated Python must stay unchanged in nature: only the compiler writes it, from registered blocks.

## Decision

`POST /api/ai/pipeline-runs` starts a background run tracked as a proposal run (`mode: "pipeline"`). Status, stop and reject use the existing `/api/ai/proposal-runs/{id}` endpoints. `app/pipeline/orchestrator.py` coordinates the existing modules through injected tools.

1. **Storyboard (MSIR).** The model plans a `m2m.msir.v1` storyboard (`app/pipeline/msir.py`) with strict structured output. It has 1–6 beats, each with on-screen objects and their regions, actions, a duration, and mathematical claims. It contains no Python. Component hints outside the registry are dropped.
2. **Lowering.** Each beat becomes a compact request to the existing graph generator. That generator handles retrieval, schema validation, ID rekeying and one local repair. Beats are appended after the current timeline. A beat map records each beat's nodes, events and time span. Each claim gets a stable ID, `<beat id>_c<n>`, and the beat request asks for its check as the block `check_<claim id>` where a verification block fits (see [Claim and lesson outcomes](#claim-and-lesson-outcomes)). A beat the generator rejects is retried once with the reason. A beat that still fails is dropped and reported, and later beats are still built. The run fails (422) only when no beat could be built.
3. **Compile and verify.** The compiler validates the scene and evaluates verification blocks. Compiler issues get bounded, parameter-scoped repairs.
4. **Visual twin.** `app/pipeline/visual_twin.py` simulates the scene without Manim, at 0.25 s steps plus every event's start, middle and end.
   - It estimates shapes, axes, plots, and text and formula boxes from block parameters.
   - It follows the compiler's visibility rules: introducers, objects shown from the start, transform targets, and unused objects.
   - It reports off-screen, clipped, overlapping, too-small, never-shown and empty-frame findings.
   - Blocks it cannot size are listed as gaps, never as passes.
   - Deterministic fixes run first. A parameter-scoped model repair runs second, and its edit is kept only if it reduces twin errors and still compiles.
5. **Preview render.** A real ManimCE render produces a verified MP4, a manifest and sampled visual checks. Runtime diagnostics mapped to source lines get one repair and re-render.
6. **Inspection.** Deterministic visual repairs from the sampled frames run first. GPT Vision then reviews the frames against the storyboard's goal and narration, using the configured vision model or the resolved OpenAI model. Layout findings on identifiable blocks become targeted repairs, followed by one confirming render.
7. **Repair re-check.** Each finding that drove a repair is checked again on the confirming render. A sampled-frame finding is matched by its code and block. A vision finding is matched by a second vision review of the confirming render, by type and block, ignoring low severity. `pipeline.repairChecks` records each one as `fixed`, `remains` or `unchecked` (the confirming render failed, or vision was unavailable), and `pipeline.visionAfterRepair` keeps the second review.

The result is an ordinary `GraphProposalReview`. Apply, Apply and save revision, Reject and stale-scene protection work as before, and the matching preview is attached as the run's candidate render. After Apply, the editor offers a final 1080p render.

## Claim and lesson outcomes

A storyboard claim is reported as verified only when the verification block that tests it is in the proposed scene and the compiler's check proves it. `app/pipeline/lesson.py` settles every claim from the final scene's check results:

| Outcome | Meaning |
| --- | --- |
| `verified` | Its linked check is in the final scene and proved it. |
| `disproved` | Its linked check found it false, in the final scene or in an attempt the generator rejected. |
| `unsupported` | The beat was built, but no check in the scene decides the claim, or its check was inconclusive. |
| `skipped` | The beat that makes the claim was not built. |

A claim is linked to a new check block of its beat by the requested ID `check_<claim id>` (or that ID with the generator's `-<n>` suffix) first. Otherwise it is linked by kind only when the match is unambiguous: the block is the only remaining check that can test the claim's kind (expression checks for derivatives, integrals, limits and identities, matrix checks for matrices, and so on), and the claim is the only remaining claim that block can test. A check that could test two claims is credited to neither, and both list it in `ambiguousChecks`; a claim of kind `other` is linked only by name. Each block is used once. This rule came from the live run below, where a tangent check at x = 1 was first credited to the general rule f′(x) = 2x instead of to f′(1) = 2. A failed check in a rejected attempt is attributed to a claim only when its block ID names the claim or the beat makes one claim. Otherwise it is listed in the beat's `checkFailures` and never guessed onto a claim. Each beat in `pipeline.beats` carries its `claims` with `id`, `kind`, `statement`, `checkNodeId`, `outcome` and `detail`.

`pipeline.lesson` is `complete` when every beat was built, no check failed and the preview rendered. Otherwise it is `partial`, with one problem per cause: `beat_dropped` (beat, title and reason), `check_failed` (beat, claim when known, and the check's message) and `preview_missing`. It also counts claims by outcome. A partial lesson is still an ordinary review: the built beats can be applied, edited, saved and rendered, and the run summary starts with "Partial lesson." The editor shows the lesson status, each claim's outcome under its beat (a linked check opens its block) and the repair re-check.

The link between a claim and its check is structural: the check is the one asked for that claim, or one of a kind that can test it. Nothing compares the claim's wording with the check's expression, so a check that tests something other than its claim's statement is reported by its own result.

## Run lifecycle

- **Safe start.** The editor sends a `runId` and reuses it for every attempt. The server records the run before dispatching it, under a lock, so a retried start after a slow response, a dropped connection or a 5xx returns the same run and starts nothing. A run ID used by another kind of AI run returns 409. At most `MANIM_STUDIO_PIPELINE_MAX_ACTIVE` pipeline runs (default 4) may be queued or working, so the executor's queue is bounded; beyond that the start returns 429.
- **Renders belong to the run.** Every preview job is published in `pipeline.renders` before the run waits on it. Stop cancels each of them and the candidate render. If a Stop or the run deadline interrupts the wait, the pipeline cancels the job itself, and it cancels a render that passes its own deadline. A stopped or expired run cannot publish a proposal, because `finish_proposal_run` only completes an active run.
- **Timeouts are named.** An expired run reports `budget_exhausted` with `failureStatus` 408, so the editor says the run timed out instead of reporting a spent model budget (429).

**Model selection.** `app/model_gateway.py` prefers `MANIM_STUDIO_LLM_MODEL` (default `gpt-6.1-sol`). `GET /api/ai/model` and each pipeline run check that id against the provider's `GET /models`. If the key cannot use it, the first listed `MANIM_STUDIO_LLM_MODEL_FALLBACKS` entry is used instead. If the listing is unavailable, the configured id is used and reported as unverified. Requests send `reasoning.effort` (`MANIM_STUDIO_REASONING_EFFORT`, default `high`) with extra output allowance for reasoning tokens. A model that rejects the parameter is retried once without it, and the rejection is remembered.

## Guarantees and limits

- **Compiler authority.** Model output is data: storyboards, block additions, parameter edits and vision findings. Python comes only from the compiler.
- **User edits are protected.** Pipeline repairs pass the user's original blocks as protected, so only blocks the run created can change.
- **Bounded.** `MANIM_STUDIO_PIPELINE_REPAIR_ROUNDS` (default 2, at most 4) limits repairs per stage. A tracked output budget applies, defaulting to 60,000 tokens with reasoning. The optional cost ceiling applies. Each preview render has `MANIM_STUDIO_CANDIDATE_RENDER_SECONDS` plus 60 s. Each run expires after `MANIM_STUDIO_PIPELINE_TIMEOUT_SECONDS` (default 1800). Stop (409), timeout (408) and budget exhaustion (429) are never swallowed by a repair or vision error.
- **Twin accuracy.** The twin is approximate. Text and formula sizes are estimated from font size and glyph count, and plots use their axes' box. It catches gross framing and overlap problems before any render. It does not replace the sampled frame checks or vision review.
- **Data sent to providers.** The prompt, retrieved registry metadata and evidence, beat requests and the current graph go to the configured model. With vision on, up to four sampled preview frames, their block IDs and the storyboard text go too. `MANIM_STUDIO_PIPELINE_VISION=off` disables vision for pipeline runs.

## Verification

- Backend unit and API tests:
  - `tests/test_model_gateway.py`: model listing, fallback, unverified mode, reasoning retry.
  - `tests/test_visual_twin.py`: pass case, off-screen fix, overlap separation, empty frame, unused object, motion off-frame, coverage gaps.
  - `tests/test_pipeline.py`: stage order, twin auto-fix, vision-driven repair and confirming render, stop propagation, partial beats, and an API run through the real generator, compiler and twin.
  - `tests/test_trustworthy_lessons.py` (real compiler and maths checks): stable claim IDs; per-claim outcomes in one beat; linking by kind; a claim disproved in a rejected attempt; an unattributable failed check; a dropped beat and a dropped first beat; dropped beat, failed check and missing preview as distinct problems; Stop during a render; a render past its deadline; a repaired finding fixed, remaining, and unchecked; and through the API, a duplicate start, the start cap, Stop during a render with no later proposal, and a run timeout during a render. Each test fails on the code before this change.
- Browser: `MANIM_STUDIO_E2E_PROPOSALS=1 npx playwright test e2e/ai-pipeline.spec.ts`. It goes from prompt to all six stages, review, apply and final render, verifies the final MP4 signature and a 1080-pixel manifest, and also covers the layout check. This uses the local fixture provider, which answers the storyboard, generation and vision formats. Its storyboard makes one claim that no block checks; the test asserts the lesson banner and that the claim is shown as not checked.
- **Live run (14 Nov 2026, Codex CLI ChatGPT login, `gpt-6.1-sol`, reasoning effort `high`).** The CLI session log confirmed the model and effort. The prompt asked to explain the derivative of x² at x = 1.
  - **Storyboard:** 61 s, 3 beats with 6 claims.
  - **Blocks:** 2 of 3 beats built. One succeeded on retry. The tangent beat failed both attempts: invalid line endpoints, then its tangent verification block failed.
  - **Visual twin:** 99 samples. It moved an off-screen formula inside the frame.
  - **Preview:** rendered in 24 s.
  - **GPT Vision:** 40 s. It found a high-severity objective mismatch (the tangent touched a separate curve instead of the parabola) and a curve/formula overlap. Neither named a block, so no targeted repair ran.
  - **Final render:** H.264, 1920×1080, 30 fps, 15.97 s.
  - **Total time:** 511 s.
- **Live run of the claim and lesson outcomes (16 Nov 2026, Codex CLI login, `gpt-6.1-sol`, high effort).** Same derivative prompt, started with a client `runId`. It reached review in 538 s.
  - **Safe start:** repeating the start with the same `runId` returned the same run.
  - **Storyboard and blocks:** 4 beats with 9 claims (`beat_1_c1` to `beat_4_c2`). All 4 beats were built, beat 2 on retry. Of the three check blocks the model added, one was named for its claim (`check_beat_3_c1`); the other two were not.
  - **Twin and preview:** 151 samples, passed. Both preview jobs appeared in `pipeline.renders` before the run waited on them.
  - **Repair re-check:** vision reported an overlap on the function label (`function_formula`). It drove a targeted repair and a confirming render, and the second vision review no longer reported it, so `repairChecks` recorded it as `fixed`. That review reported a new high-severity layout finding with no block: a second parabola and tangent drawn beside the axes, from a `plot.tangent_slope_group` not wired to the axes. Without a block it could not drive a repair, and the lesson was still reported `complete`.
  - **Claims as reported by the run:** 3 verified, 6 unsupported. One was wrong. A tangent check at x = 1, not named for any claim, was credited by kind to "for every real x, d(x²)/dx = 2x", while the claim it tests, "f′(1) = 2", was reported unsupported. The by-kind rule now credits only unambiguous matches. Settled again with that rule from the run's saved scene and the same compiler checks: 1 verified (`beat_3_c1`, by its requested name) and 8 unsupported. Five of them name the uncredited check and the ID that would have linked it.
  - **Final render:** H.264, 1920×1080, 30 fps, 31.0 s, decoded.
  - **Interrupted first attempt:** an earlier attempt the same day was cut short when the machine ran low on memory and the API process was stopped. It had built 4 beats and linked 6 of 8 claims, 5 by name. After the restart, Stop on that orphaned run cancelled its unfinished confirming render through `pipeline.renders`.
- **Fixes from the live runs:**
  - npm-installed Codex on Windows is now discovered via its native `codex.exe`.
  - The Codex adapter passes `model_reasoning_effort` and attaches vision frames with `--image`.
  - A rejected beat is retried once with the rejection reason.
  - Over-long model summaries are trimmed instead of rejecting the graph.
  - The twin no longer reports Transform targets as never shown.
- **Still open:**
  - The OpenAI API-key path (`MANIM_STUDIO_LLM_PROVIDER=openai`) is covered by the fixture only.
  - The Codex CLI reports no token usage, so tracked output budgets don't apply to it.
  - Vision issues without a block id cannot drive a targeted repair yet.
  - Beats whose verification blocks fail are dropped rather than repaired across beats.
  - A claim is linked to its check structurally; claim wording is not compared with the check's parameters, and a model repair could change a check's expected value rather than the drawing.
  - A run whose API process stops stays active until its deadline (then reports 408); it is not resumed after a restart.
  - Credit by kind is deliberately strict, so a check that tests a claim but carries another name is often not credited. The beat request now says so; whether the model then names its checks reliably has not been measured live.
  - The lesson status does not count findings that remain after repair. In the live run, a lesson with a high-severity layout finding on the confirming render was reported `complete`.

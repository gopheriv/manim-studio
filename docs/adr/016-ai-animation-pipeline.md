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
2. **Lowering.** Each beat becomes a compact request to the existing graph generator. That generator handles retrieval, schema validation, ID rekeying and one local repair. Beats are appended after the current timeline. A beat map records each beat's nodes, events and time span. Claims are lowered to verification blocks where one fits.
3. **Compile and verify.** The compiler validates the scene and evaluates verification blocks. Compiler issues get bounded, parameter-scoped repairs.
4. **Visual twin.** `app/pipeline/visual_twin.py` simulates the scene without Manim, at 0.25 s steps plus every event's start, middle and end.
   - It estimates shapes, axes, plots, and text and formula boxes from block parameters.
   - It follows the compiler's visibility rules: introducers, objects shown from the start, transform targets, and unused objects.
   - It reports off-screen, clipped, overlapping, too-small, never-shown and empty-frame findings.
   - Blocks it cannot size are listed as gaps, never as passes.
   - Deterministic fixes run first. A parameter-scoped model repair runs second, and its edit is kept only if it reduces twin errors and still compiles.
5. **Preview render.** A real ManimCE render produces a verified MP4, a manifest and sampled visual checks. Runtime diagnostics mapped to source lines get one repair and re-render.
6. **Inspection.** Deterministic visual repairs from the sampled frames run first. GPT Vision then reviews the frames against the storyboard's goal and narration, using the configured vision model or the resolved OpenAI model. Layout findings on identifiable blocks become targeted repairs, followed by one confirming render.

The result is an ordinary `GraphProposalReview`. Apply, Apply and save revision, Reject and stale-scene protection work as before, and the matching preview is attached as the run's candidate render. After Apply, the editor offers a final 1080p render.

**Model selection.** `app/model_gateway.py` prefers `MANIM_STUDIO_LLM_MODEL` (default `gpt-6.1-sol`). `GET /api/ai/model` and each pipeline run check that id against the provider's `GET /models`. If the key cannot use it, the first listed `MANIM_STUDIO_LLM_MODEL_FALLBACKS` entry is used instead. If the listing is unavailable, the configured id is used and reported as unverified. Requests send `reasoning.effort` (`MANIM_STUDIO_REASONING_EFFORT`, default `high`) with extra output allowance for reasoning tokens. A model that rejects the parameter is retried once without it, and the rejection is remembered.

## Guarantees and limits

- **Compiler authority.** Model output is data: storyboards, block additions, parameter edits and vision findings. Python comes only from the compiler.
- **User edits are protected.** Pipeline repairs pass the user's original blocks as protected, so only blocks the run created can change.
- **Bounded.** `MANIM_STUDIO_PIPELINE_REPAIR_ROUNDS` (default 2, at most 4) limits repairs per stage. A tracked output budget applies, defaulting to 60,000 tokens with reasoning. The optional cost ceiling applies. Each preview render has `MANIM_STUDIO_CANDIDATE_RENDER_SECONDS` plus 60 s. Each run expires after `MANIM_STUDIO_PIPELINE_TIMEOUT_SECONDS` (default 1800). Stop (409) and budget exhaustion (429) are never swallowed by a repair or vision error.
- **Twin accuracy.** The twin is approximate. Text and formula sizes are estimated from font size and glyph count, and plots use their axes' box. It catches gross framing and overlap problems before any render. It does not replace the sampled frame checks or vision review.
- **Data sent to providers.** The prompt, retrieved registry metadata and evidence, beat requests and the current graph go to the configured model. With vision on, up to four sampled preview frames, their block IDs and the storyboard text go too. `MANIM_STUDIO_PIPELINE_VISION=off` disables vision for pipeline runs.

## Verification

- Backend unit and API tests:
  - `tests/test_model_gateway.py`: model listing, fallback, unverified mode, reasoning retry.
  - `tests/test_visual_twin.py`: pass case, off-screen fix, overlap separation, empty frame, unused object, motion off-frame, coverage gaps.
  - `tests/test_pipeline.py`: stage order, twin auto-fix, vision-driven repair and confirming render, stop propagation, partial beats, and an API run through the real generator, compiler and twin.
- Browser: `MANIM_STUDIO_E2E_PROPOSALS=1 npx playwright test e2e/ai-pipeline.spec.ts`. It goes from prompt to all six stages, review, apply and final render, verifies the final MP4 signature and a 1080-pixel manifest, and also covers the layout check. This uses the local fixture provider, which answers the storyboard, generation and vision formats.
- **Live run (14 Nov 2026, Codex CLI ChatGPT login, `gpt-6.1-sol`, reasoning effort `high`).** The CLI session log confirmed the model and effort. The prompt asked to explain the derivative of x² at x = 1.
  - **Storyboard:** 61 s, 3 beats with 6 claims.
  - **Blocks:** 2 of 3 beats built. One succeeded on retry. The tangent beat failed both attempts: invalid line endpoints, then its tangent verification block failed.
  - **Visual twin:** 99 samples. It moved an off-screen formula inside the frame.
  - **Preview:** rendered in 24 s.
  - **GPT Vision:** 40 s. It found a high-severity objective mismatch (the tangent touched a separate curve instead of the parabola) and a curve/formula overlap. Neither named a block, so no targeted repair ran.
  - **Final render:** H.264, 1920×1080, 30 fps, 15.97 s.
  - **Total time:** 511 s.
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

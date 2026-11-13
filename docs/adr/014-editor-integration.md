# ADR-014 Editor integration

**Status** Accepted for the local web editor.

## Context and problem

The backend validates IR, timelines, mathematics, and renders. The editor must expose those results, keep AI changes reviewable, and keep the plain visual workflow fast without a model.

## Decision

The editor stays one React and Vite application (`apps/web/src`) with React Flow for the graph and a Zustand store (`store.ts`) for graph, timeline, selection, and bounded undo and redo history. Feature views are separate modules rather than a directory reorganization:

| Concern | Module | Backend contract |
| --- | --- | --- |
| Approximate preview and framing | `ApproximatePreview.tsx` | `POST /api/graphs/evaluate` ([ADR-005](005-lightweight-scene-evaluator.md)) |
| Mathematical report | `MathReport.tsx` | Compile and validation diagnostics ([ADR-004](004-mathematical-verification.md)) |
| Proposal review and candidate graph | `ProposalReview.tsx`, `ProposalGraph.tsx`, `proposalRecovery.ts` | Proposal runs and saved revisions ([ADR-002](002-transactional-graph-patches.md)) |
| Visual checks and repair | `VisualChecks.tsx`, `visualRepair.ts` | Manifest visual report and repair proof ([ADR-010](010-visual-assessment.md)) |
| Diagnostic focus | `validationFocus.ts` | Node, port, parameter, and event IDs on each issue ([ADR-008](008-compiler-source-maps.md)) |
| Scene revision identity | `sceneRevision.ts`, `sceneOutputs.ts` | Render and preview responses keyed by scene revision |

The editor follows these rules:

- **AI never edits the canvas directly.** A proposal opens a review with its summary, validation messages, a read-only candidate graph that highlights added and modified blocks, and an optional native candidate render. Apply and Reject are explicit. Apply goes through the transactional patch path and is one undo step. Edits made during generation make the proposal stale instead of being overwritten.
- **Previews are labeled.** The approximate canvas says "Approximate geometry". Native still frames and MP4 exports come from Manim and carry their manifest. Stale output is labeled after an edit.
- **Diagnostics navigate.** Parameter errors focus the field, type mismatches select the connection, temporal conflicts open the timeline at the overlap, mathematical failures select the expression, runtime errors follow source maps to the block, and visual findings seek the player and select the block. A diagnostic applies only to the scene revision that produced it.
- **AI stays secondary.** Every editor feature except generation, repair proposals, and vision review works offline without a provider.

## Alternatives

Moving the frontend into the specification's `editor/`, `timeline/`, `inspector/` directory layout was not done. The specification calls that layout a target rather than an instruction, and the move would churn imports without changing behavior. A separate canvas library for proposal previews was rejected in favor of rendering the candidate with the same React Flow node views in read-only mode.

## Consequences and failure modes

`App.tsx` still holds much of the workspace orchestration. Large-catalog search and inspection are incremental: library search filters the 320-ID registry client-side, and AI Search adds retrieval. The production build warns about the large Monaco chunk, which loads lazily.

## Verification

`npm test` covers the store, connection and parameter validation, timeline rules, drafts, scene revisions, proposal recovery, visual repair evidence, and diagnostic focus. The Playwright specs in `e2e/` drive the real API, compiler, and Manim renderer for the parabola lesson, proposal decisions and recovery, temporal overlap navigation, mathematical verification, approximate preview, visual checks and repair, vision review through a loopback fixture, and workspace recovery. [Evidence log](../INTELLIGENCE_ENGINE_BASELINE.md)

## Rollback

Feature modules depend on API response fields. Roll back the API and the web build together. Browser drafts are stored per project and scene. Draft compatibility across editor versions has not been tested, so export projects before a rollback.

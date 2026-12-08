# Math2Motion project audit and mission roadmap

**14 November 2026 · Local checkout of `feat/block-editing`, advanced from `f743716` to `acdf644` during the audit**

## Current assessment

Math2Motion, called Manim Studio in the original brief, can take an editable block graph through validation, deterministic Manim source generation, native preview, and MP4 export. Its AI workflow turns a prompt into a storyboard and a proposed graph, then compiles, previews, and reviews that candidate before the author applies it. The next milestone should prove that this workflow reliably teaches the requested mathematics, leaves authors with a usable editable scene, and handles interrupted work predictably. [Architecture](../ARCHITECTURE.md) · [Pipeline ADR](../adr/016-ai-animation-pipeline.md)

The documented live run asked for the derivative of x² at x = 1. It generated three planned beats, built two, and verified a 1080p MP4 in 511 seconds. The tangent beat failed both attempts. Vision found a tangent touching a separate curve and an overlap between a curve and a formula. Neither finding identified a graph node, so targeted repair did not run. Since then, the branch has improved tangent construction on moved axes, anchored labels, visibility retries, and preview-to-revision matching. I found no documented repeat of that live lesson showing that these changes resolved the teaching failure. [Live run and follow-up](../adr/016-ai-animation-pipeline.md#verification)

The product needs three separate answers. The compiler can establish whether a scene is executable. A supported math check can establish whether a claim is true for the objects that the scene uses. Timed evidence from the final artifact can establish whether the viewer actually sees those objects explain the claim. The documented calculus run passed the executable and artifact checks while missing a required teaching beat. [Mathematical verification](../adr/004-mathematical-verification.md) · [Visual assessment](../adr/010-visual-assessment.md)

## Mission order

| Priority | Mission | Completion evidence |
| --- | --- | --- |
| P0 | 1. Restore a green release baseline | One pinned release candidate passes lint, build, backend, browser smoke, AI fixtures, full browser tests, and Compose recovery. |
| P0 | 2. Make lesson completion and claim status accurate | Every required beat and claim has an explicit outcome. An incomplete lesson stays editable and visibly partial. The calculus lesson passes at the final MP4. |
| P0 | 3. Make AI runs recoverable, cancellable, and bounded | Retry, Stop, timeout, and restart have tested outcomes and leave no unmanaged render. |
| P1 | 4. Close the visual repair loop | Before and after evidence measures whether a change fixed the same issue on the approved revision. |
| P1 | 5. Make simulation agree with native rendering where it claims coverage | A native conformance set covers nested timing, transforms, axes, and camera geometry. Unknown cases are explicit. |
| P1 | 6. Establish a live quality and retrieval benchmark | A versioned held-out suite reports math, artifacts, presentation, repair, speed, and provider coverage with denominators. |
| P1 | 7. Finish the authoring and recovery workflow | Representative projects can be authored, diagnosed, saved, recovered, reopened, and exported. |
| P1 | 8. Consolidate release documentation and measurements | A new user can reproduce the supported installation and demos from one current release record. |
| P2 locally, release gate for public access | 9. Prove shared deployment and recovery | Ownership, quotas, worker isolation, and data and artifact recovery pass on the deployment configuration. |
| Conditional | 10. Evaluate distributed inference and optional expansion | A measured workload warrants the change and a pinned comparison establishes its benefit. |

## Evidence from this audit

| Check | Result and scope |
| --- | --- |
| Catalog release | Passed with 327 registered blocks, 326 distinct operations, 856 parameters, and 20 bundled scenes. The check reports 168 visual blocks that cannot be sized before rendering. |
| Frontend unit tests | 63 passed across 15 files on the local Windows checkout. |
| Frontend lint and build | Passed. Lint emitted three hook dependency warnings. Vite flagged large chunks. The main chunk was about 197 KB gzip and the separate Monaco chunk about 699 KB gzip. |
| Focused backend tests | 76 passed with 20 subtests. Ruff passed. The selection covered pipeline, model gateway, hosted controls, visual twin, presentation, render cache, and IR, including bundled graph compiler checks. |
| Local block-editing browser tests | Two passed on the initial run. The third timed out looking for the old Cumulative Frequency label. The case passed in an isolated rerun after the checkout updated the selector to Grouped Cumulative Frequency. |
| Published main CI at `ac82678` | Lint and Compose recovery passed. Unit, backend, and build steps passed. AI proposal repair smoke and the full browser job failed. The full job also reported a tangent verification assertion failure. [GitHub Actions run](https://github.com/gopheriv/manim-studio/actions/runs/43581571785) |
| Published pipeline branch CI at `13c99f3` | Lint and Compose recovery passed. The fixture browser job reported failures in proposal reload recovery and overlapping-label repair. [GitHub Actions run](https://github.com/gopheriv/manim-studio/actions/runs/43561661424) |
| Live providers and full native suite | Historical evidence reviewed. No new live-provider calls. The full native suite and Linux Compose were outside the local retest. |

The checkout contains ongoing inspector, canvas, catalog-documentation, and visual-twin work. Local results describe the working tree at test time. CI evidence is specific to its published SHAs. The previous Claude handoff lists native seeking as unfinished. The newer baseline records its implementation, frame-equivalence checks, and a five-repeat benchmark in which median extraction at 57.1875 seconds dropped from 2.07 to 0.49 seconds. Preserve that work and retest it as part of the next pinned release. [Prior handoff](MATH2MOTION_CLAUDE_HANDOFF.md) · [Current baseline](../INTELLIGENCE_ENGINE_BASELINE.md)

## 1. Restore a green release baseline · P0

Reproduce the published AI repair fixture and tangent browser failures on their exact SHAs, then compare with the current feature branch. The logs include a failing Python helper and locator count in the repair fixture, and a failed numeric assertion in the tangent test. The pipeline branch also reported reload and overlapping-label test failures. Identify the cause for each case before modifying assertions. Candidate causes to distinguish include fixture setup, browser startup, UI synchronization, and a genuine behavior change. [CI jobs](../../.github/workflows/ci.yml) · [AI proposal browser test](../../e2e/ai-proposal.spec.ts) · [Tangent browser test](../../e2e/math-verification.spec.ts) · [Proposal decisions](../../e2e/proposal-decisions.spec.ts)

Keep all mandatory checks attached to the same candidate. Ensure the AI fixture group runs with its expected environment on a gating path and reports distinguishable results from skipped live tests. The temporary manual screenshot test `e2e/_look.spec.ts` sits in normal Playwright discovery. Move it outside routine discovery or turn it into assertions when the branch owner is ready. [Playwright configuration](../../playwright.config.ts)

**Accept when** a pinned release candidate passes the gating matrix, expected test groups actually execute, all bundled graphs compile, and representative native outputs pass their artifact and math assertions.

## 2. Make lesson completion and claim status accurate · P0

The lowering code currently checks whether any newly added block has a `control.verify` prefix. The review panel presents the resulting boolean as claim verification. A claim still needs evidence from the specific check, its graph inputs, and what appears in the video. Review can also become ready after a later beat fails or when the preview is missing. The interface derives several stage indicators from the overall run status. In one retry path, a first candidate containing hidden objects can survive a failed second attempt and get marked lowered without carrying those hidden-object findings. [Storyboard schema](../../services/api/app/pipeline/msir.py) · [Lowering and outcome](../../services/api/app/pipeline/orchestrator.py) · [Pipeline review panel](../../apps/web/src/components/pipeline/PipelineRunPanel.tsx)

1. Give required and optional claims stable IDs. Link supported claims to their typed check, exact graph inputs, and relevant timeline events. Report verified, disproved, unsupported, and skipped claims independently.
2. Persist outcomes for each generation attempt and beat. Give structural approval, render availability, and completed lesson separate statuses. Keep partial drafts editable and require clear acknowledgment before exporting one through the AI workflow.
3. Use the derivative lesson as the first acceptance case. Show one parabola and a tangent at x = 1, demonstrate slope 2, and verify that the drawn tangent and the checker use the same function and axes. Check the final timed frames for readability. Include deliberately incomplete cases and confirm their statuses survive reload.

**Accept when** the editor surfaces a dropped required beat, a failed required check, and a missing preview as distinct cases. Use a deterministic fixture to prove the behavior, then rerun the live calculus lesson before making claims about AI lesson reliability.

## 3. Make AI runs recoverable, cancellable, and bounded · P0

The start endpoint submits to an in-process executor and waits up to 15 seconds for the worker to create the tracked run. Under saturation, it can return 503 while the queued future can still start. A retry can then submit another run. The pipeline creates preview jobs before linking a matching preview at review publication. Stop operates on the linked job. The pipeline polling deadline can also expire while a child job is still running. Persisted progress supports client reload, while server restart and executor saturation still need defined behavior. [Pipeline endpoint](../../services/api/app/routers/pipeline.py) · [AI stop endpoint](../../services/api/app/routers/ai.py) · [Preview and polling](../../services/api/app/pipeline/orchestrator.py) · [Run records](../../services/api/app/proposal_runs.py)

1. Persist the run identity and immutable scene revision before dispatch. Make submissions idempotent, bound the queue, and define which runs resume or become explicitly interrupted at restart.
2. Track the active child render as soon as it is created. Propagate Stop and timeouts to queued and running work. Recheck cancellation before provider calls, render submissions, and publication.
3. Budget provider calls, attempts, patch operations, child renders, and elapsed time. Record amounts where the provider makes them observable. The documented Codex CLI path does not report token counts, so use observable caps and show the usage gap explicitly. [Pipeline verification](../adr/016-ai-animation-pipeline.md#verification)

**Accept when** concurrent requests, retries, queued and running cancellation, timeouts, browser reload, and API restart have reproducible tests. A stopped or expired run cannot later publish or leave an unmanaged render.

## 4. Close the visual repair loop on the final artifact · P1

The pipeline samples a native MP4, requests a visual review, can apply a bounded repair, and can render a confirming candidate. The confirmation path records a summary of the new render. It does not consistently regrade the original finding and requested objective on the confirming video. The documented live run also shows the limitation of a review without a graph node ID. [Pipeline inspection](../../services/api/app/pipeline/orchestrator.py) · [Vision reviewer](../../services/api/app/visual/vision_review.py)

Record the finding, severity, timestamp, related claim, affected nodes when known, and artifact digest. Expose the beat and candidate visible nodes at a sampled time so a repair can be narrowly scoped. Recheck the same measurement after repair, check for new severe findings, and record why a patch was kept or reverted. Test existing scene preservation for deterministic and model-based repair paths, including nodes, parameters, connections, timing, and scene settings. Tie every piece of review evidence to the candidate or final artifact it actually evaluated. [Graph patch ADR](../adr/002-transactional-graph-patches.md) · [Artifact manifests](../adr/009-render-cache-and-manifests.md)

**Accept when** an overlap that is fixed and an objective that still fails are correctly distinguished after render. An ambiguous finding can be reviewed manually using the relevant frames and original evidence.

## 5. Make simulation agree with native rendering where it claims coverage · P1

The lightweight evaluator and visual twin provide fast feedback. They can also drift from compiler behavior as each resolves scene and animation details. The twin uses configured camera values and nominal IR resolution, while the compiler supports a separate resolution block. The twin can assign a parent timing window to all children, so native ordering in `Succession` or `LaggedStart` needs conformance checks. The plotting compiler also records a TODO for respecting connected axes in `ImplicitFunction`. These are concrete areas to validate before expanding claims about verification coverage. [Visual twin](../../services/api/app/pipeline/visual_twin.py) · [Compiler](../../services/api/app/compiler.py) · [Plotting compiler](../../services/api/app/catalog/plotting_compiler.py) · [Temporal semantics](../adr/003-temporal-event-semantics.md)

Share resolved scene geometry and event lifetimes where possible. Compare native samples for nested timelines, replacement transforms, moved axes and attached tangents, implicit curves, camera and resolution precedence, and competing animations of the same object. Show when bounds or visibility are unknown. Label evidence by type so the author can distinguish deterministic math, approximate geometry, and actual pixels. Sample around meaningful events and measure the cost of long timelines.

**Accept when** conformance fixtures compare timing, framing, position, and visibility against native samples within documented tolerances, and the evaluator reports what it cannot assess.

## 6. Establish a live quality and retrieval benchmark · P1

The historical Codex CLI trials passed five single-proposal generation cases and four compiler repair cases. The three-beat calculus result measures a different operation. Retrieval measured 98.07% macro Recall@5 on a 304-query English registry fixture and 100% on the 41 positive queries of a curated bilingual fixture. The separate Russian paraphrase fixture measured 83.33% Recall@5 and gives a specific improvement target. [Intelligence baseline](../INTELLIGENCE_ENGINE_BASELINE.md) · [RAG and benchmarks](../RAG_PIPELINE.md)

Use a held-out set for calculus, visual geometry, linear algebra, motion, a longer sequence, and edits to an existing scene. Add ambiguity, unsupported requests, and English and Russian paraphrases. Pin prompts, seed scenes, registry, compiler, model, reasoning settings, and render profile. Report first-pass validity, success after repair, required beat completion, verification by claim, visual presentation, final artifact validity, regression after repair, and elapsed time by stage. Record provider usage where available. Repeat trials and publish the counts behind each percentage.

Retain the advanced brief’s gates for zero accepted invalid connections and unregistered executable operations, all examples compiling, at least 85% first-pass generation, at least 95% after repair, and curated Recall@5 of at least 95%. Add a separate complete-lesson metric. Keep live provider coverage explicit for Codex CLI, OpenAI API, and Ollama. Compare optional retrieval and reranking configurations on the same held-out set before adopting them. [Retrieval dependencies](../adr/006-typed-retrieval-dependencies.md) · [Evaluation and observability](../adr/015-evaluation-and-observability.md)

**Accept when** a reproducible report explains where failed lessons failed, whether repairs improved them, and which provider and language combinations have live evidence.

## 7. Finish the authoring and recovery workflow · P1

Validate the typed inspector and block documentation with real project tasks. Start from an empty scene or template, find a block by purpose, connect typed ports, enter point and table values, schedule nested events, resolve a compiler error, scrub preview, save, reopen, and export. Include keyboard access, operator entry, timeline drags, and labels on moved axes. Follow up on the reported React hook warnings with concrete stale-state tests, then split workspace state where the results justify it. [Editor integration](../adr/014-editor-integration.md) · [Node schema](../NODE_SCHEMA.md) · [Block editing tests](../../e2e/block-editing.spec.ts) · [Workspace integration](../../apps/web/src/App.tsx)

Exercise stale tabs, missing artifacts, API restart, project export and import, and revision recovery. If the current history path cannot restore a saved revision, add a restore-as-new-revision path. Verify where uploaded assets are usable inside scenes and which dependencies the artifact manifest records. Document generated Python and standalone Code Mode behavior from the actual supported entry points. [Persistence and submissions](../adr/013-persistence-and-render-submissions.md) · [API reference](../API.md)

**Accept when** representative manual and AI-assisted projects survive save, reopen, revision recovery, and export without stale preview associations or silent overwrites.

## 8. Consolidate release documentation and measurements · P1

Update the README, implementation plan, and handoff after the first green candidate. Generate catalog counts from the registry and clarify which metadata and compiler checks gate a release. Current documents describe different point-in-time counts and preview milestones. Preserve the feature tracker as historical QA evidence. The release record should name the supported installation, example projects, test commands, known feature limits, and exact commit. [README](../../README.md) · [Implementation plan](../IMPLEMENTATION_PLAN.md) · [Catalog verification](../CATALOG_VERIFICATION.md) · [Historical tracker](feature_tracker.csv)

Measure preview and export p50 and p95 by cold and warm cache, scene length, and hardware. Divide live lesson time into storyboard, beat generation, repair, native render, and review. Track latency and observable provider usage per correctly completed lesson. Measure user-facing editor load before changing bundle structure. Keep the existing native-seek benchmark as a regression case. [Performance and native preview baseline](../INTELLIGENCE_ENGINE_BASELINE.md)

**Accept when** the release record identifies a green commit, provides commands another person can run, and links to current demo, catalog, and performance evidence.

## 9. Prove shared deployment, ownership, and recovery · P2 locally

Compose recovery and the non-root render worker are a deployment foundation. The optional shared bearer token and rate limits address a controlled environment. A public release additionally needs browser identity, ownership for every user resource, tenant quotas, and verified runtime isolation for preview and export. [Hosted controls](../../services/api/app/hosted_controls.py) · [Security](../SECURITY.md) · [Worker isolation ADR](../adr/012-rendering-security.md)

Test ownership for projects, scenes, revisions, templates, runs, jobs, and artifacts with independent users. Provision tenant-aware limits for preview, model, render, media processing, and storage. Exercise PostgreSQL and real object storage through migration, backups, restore, retention, access scoping, and rollback. Test overload, queue backlog, worker loss, storage outage, and expired credentials. Set retention for prompts, generated code, frames, and provider telemetry. [Persistence and render submissions](../adr/013-persistence-and-render-submissions.md)

**Accept when** the intended deployment configuration passes staging evidence for ownership, bounded utilization, durable work recovery, and artifact restoration. Make this a release gate if the next milestone includes public access.

## 10. Keep expansion conditional on evidence

Evaluate distributed inference such as llm-d once a production-like workload identifies a serving bottleneck. Compare against the existing model gateway at an equivalent quality target and workload. Tie additional catalog blocks, retrieval services, rendering modes, and collaboration features to specific user workflows or measured constraints. The current catalog and native renderer can support the first release proof points. [Model gateway ADR](../adr/011-model-gateway.md) · [Architecture baseline](../INTELLIGENCE_ENGINE_BASELINE.md)

## What to pick up first

1. Reproduce the red CI tests and make the tangent fixture exercise the same math in the compiler, UI, and exported scene. Review the in-progress block editor work before choosing the release candidate.
2. Create a failing fixture where the tangent beat is missing and preview fails. Fix the persisted status and bind the required tangent claim to the actual curve.
3. Create a fixture that presses Stop while the AI run owns a render. Fix submission identity and child ownership, then exercise timeout and restart.
4. Rerun the live calculus lesson on that pinned build. Keep the graph, claim results, sampled frames, report, and final artifact together. Use that case as the benchmark seed and product demo.

The original MVP brief also calls for three demonstrations. Keep these as independent release smoke tests on the same pinned build.

| Workflow | Release demonstration |
| --- | --- |
| A · Manual | Create a project and scene, connect Circle to Create, set the duration, render, preview, and download a playable MP4. |
| B · AI | Ask for a parabola and the effect of adding 2, inspect retrieval, apply the editable graph, change a parameter, compile, then render and view the revised animation. Retain the derivative lesson as the stronger test of multi-beat AI verification. |
| C · Code | Inspect generated Manim Python, export it, and run it in a compatible environment outside Studio. Record the runtime and any asset dependencies needed to reproduce it. |

This ordering assumes the next milestone is a dependable local release and a reproducible demonstration. If public hosting comes first, mission 9 becomes a release gate alongside missions 1–3. This audit adds a roadmap to the repository and leaves application code and in-progress edits intact.

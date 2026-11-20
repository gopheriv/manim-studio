# Intelligence engine baseline and implementation stages

The inspected workspace contains 320 registered IDs, including one compatibility alias, and 15 bundled projects. The baseline used Windows with Python 3.14.4, Node 22.22.2, FastAPI 0.162.2, Pydantic 2.13.3, and ManimCE 0.21.0. `python -m pytest -q` passed 141 tests and 660 subtests. `npm test` passed 40 tests. The production build succeeded with a Vite warning about large chunks. Manim, FFmpeg, and LaTeX tooling were available. Docker was absent from the local PATH, so container inspection covered configuration and path behavior rather than running Compose.

At initial inspection, the workspace's Git branch had no commits and the source files appeared as untracked. Implementation proceeded in place without resetting the workspace.

| Stage | Existing evidence | Gap and next acceptance condition |
| --- | --- | --- |
| Canonical scene | Project JSON, typed ports, deterministic Manim lowering, engine adapter | Export and recompile versioned IR. Prove stable hashing and exact compatibility with all 15 bundled sources. |
| Transactional changes | Provider schemas, graph validation, client undo and redo | Stage changes for review, reject stale bases, apply atomically, and record project revision lineage. |
| Temporal semantics | Explicit Sequence predecessors, half-open resource intervals, and supported motion/style composition | Extend resource and lifetime precision for nested groups and camera actions as their semantics are verified. |
| Mathematical verification | Symbolic proofs with explicit domains, exact matrix results, authored point placement and tangent alignment, exact constant-force checks, and numerical path-position claims on typed ports | Expand physical-model coverage and link frame and visibility claims to the scene evaluator. |
| Knowledge and AI | Exact registry lookup, offline English and Russian retrieval, optional Qdrant, typed input relationships, version filtering, bounded evidence, localized corrective retrieval, and live generation and compiler repair benchmarks | Improve paraphrase recall, expand the verified repair corpus, evaluate optional reranking, and repeat live trials with a pinned model. |
| Preview and render | Approximate states, native preview reuse with dependency fingerprints, local and S3 artifact manifests, full video verification, mapped runtime diagnostics, idempotent submission, lifecycle stages, and bounded crash recovery verified in Linux Compose | Validate environment capture across deployment hosts. |
| Visual assessment | Sampled pixel, native annotation, and 2D layout checks, optional vision findings, and server-verified label and camera repair | Extend visual repair to more finding types and measure live vision review quality. |
| Hosted readiness | SQLite and PostgreSQL support, migrations, and live Linux Compose checks for worker isolation and crash recovery | Verify authorization, rate limits, and rollback in a hosted environment. |
| Distributed inference | Optional provider boundary | A distributed serving benchmark is conditional on a measured workload that justifies it. |

The Examples route used an absolute ancestor depth that does not exist in the Docker layout. The API and retrieval index now share a locator for the two layouts. The regression creates the flattened container filesystem layout locally.

The first implementation stage keeps existing project storage and compiler entry points. The IR follows the current feature set and records the existing point-on-curve constraint and explicit sequence dependencies. [ADR-001](adr/001-canonical-animation-ir.md)

The proposal stage adds draft review and an atomic save path for approved revisions. A saved revision keeps the patch, base and resulting fingerprints, previous accepted revision, and scene snapshot. The SQLite migration adds a table. Provider prompts and credentials remain under the existing provider boundaries. [ADR-002](adr/002-transactional-graph-patches.md)

## Verified increment

- The backend run passed 149 tests and 675 subtests. The IR regression preserved the exact generated source of every bundled example. API tests covered schema export, compilation, stale proposals, and saved revision lineage.
- The web suite passed 40 tests. Type checking and the production build passed. The build retained Vite's large-chunk warning.
- The Parabola browser lesson rendered and exported a decodable MP4 through the canonical compiler. The proposal browser test used a fixture for model output and the real preview, apply, and revision endpoints. It verified rejection, stale edits, one-step undo, saved history, and reload.
- The full local run used SQLite and ManimCE with Cairo. Compose execution and live inference are outside this increment's verification.

## Temporal scheduling and compiler diagnostics

Timeline analysis now checks resource conflicts and top-level object lifetimes. The original 15 examples retain their generated source hashes. A 16th example verifies a moving, recoloring dot and an independent marker across decoded video frames. [ADR-003](adr/003-temporal-event-semantics.md)

Generated source maps connect Python statements to scene blocks and events. Chromium coverage triggered a real renderer failure and followed the diagnostic from Logs to the responsible block and its generated code. [ADR-008](adr/008-compiler-source-maps.md)

The temporal and source-map increment passed 155 backend tests and 676 subtests, 40 web tests, type checking, and the production build. The build still reports the existing large-chunk warning.

## Mathematical verification

Verification blocks now persist claims in ordinary project graphs. They validate during compile, before render, and during transactional proposal application. The bundled cubic derivative uses the Function Graph's typed expression output. The editor report can select either the verification block or that input. [ADR-004](adr/004-mathematical-verification.md)

The increment passed 161 backend tests and 683 subtests, 40 web tests, and the production build. Chromium verified that a disproved derivative persists across reload and prevents a render request. The valid example produced a Manim MP4 with visible curve pixels in a decoded frame. Source digests for the earlier examples were preserved.

## Matrix checks and approximate preview

The matrix verifier reads connected calculation inputs and compares exact rational entries. The evaluator supplies approximate state at arbitrary timeline timestamps, including supported transforms and analytic physical-time motion. Native effects produce a fallback message. [ADR-004](adr/004-mathematical-verification.md), [ADR-005](adr/005-lightweight-scene-evaluator.md)

The full backend run passed 167 tests and 693 subtests. Subsequent targeted checks passed for affine transforms, three additional analytic path cases, live updater fallback, and exact matrix rank in both the verifier and the native diagram. All 40 web tests, type checking, and the production build passed. Three Chromium scenarios checked mathematical reports and approximate scrubbing with native fallback. Visual review corrected a clipped canvas timestamp. The existing Vite bundle-size warning remains.

## Native cache identity and artifact provenance

Native preview reuse now includes canonical IR, effective profile, compiler and dependency fingerprints, and verified video contents. MP4 jobs persist artifact manifests and expose them in preview controls and render history. Native preview failures carry the same block-mapped diagnostics as queued MP4 failures. [ADR-009](adr/009-render-cache-and-manifests.md)

Four Chromium scenarios covered the Parabola lesson export and manifest, overlapping animation output, and navigation from native preview and MP4 errors to the responsible block. The 40 web tests, type checking, and production build passed. The build retains its large-chunk warning.

The final backend run passed 175 tests and 696 subtests. The native typography export completed within its original test deadline after optimizing the Windows TeX inventory. The queued S3 adapter regression verified that the manifest preserves the original project ID after project deletion. The backend suite retains its existing Starlette TestClient deprecation warning.

## Typed retrieval dependencies

The editor's AI Search includes compatible input providers. Generation sends bounded candidate and evidence lists and persists the cited record IDs on the proposal. The compatibility rules come from the registry and the compiler still validates the complete candidate graph. [ADR-006](adr/006-typed-retrieval-dependencies.md)

The focused retrieval, provider, API, IR, and compiler run passed 95 tests and 675 subtests. A native integration test also rendered typed force and spring scenes. The 40 web tests, type checking, production build, and two Chromium scenarios passed. The browser verified local dependency search and the proposal review flow. Generation tests used fixture model outputs.

On the checked-in 304-query fixture, plain offline search returned 353 of 359 expected matches at 12 results. Dependency expansion returned 352 of 359. Both modes scored 92.28% macro Recall@1, 98.07% Recall@5, and 0.9812 MRR@12. At 10 results, macro recall was 99.07% for ranked search and 98.99% with expansion. nDCG@10 was 0.9792 and 0.9787. Median latency was 7.6 ms and 10.2 ms in the local Windows process. These measurements used the local corpus and excluded model and network calls.

## Bounded corrective retrieval

The compiler provides node, port, parameter, and event IDs for local repair. Generation can correct one invalid draft, and explicit repair proposes scoped edits based on the current scene. Review retains repair citations, preserves unrelated content, and requires user approval before applying. [ADR-007](adr/007-bounded-corrective-retrieval.md)

The backend run excluding the native render integration file passed 172 tests and 687 subtests. Three Chromium scenarios passed, including a local expression repair with a real Manim candidate preview and explicit apply. Model responses were fixtures. The 40 frontend tests, type checking, and production build passed. The build retains its large-chunk warning.

## Sampled visual assessment

Exports now include decoded frame observations, approximate geometry findings, and check coverage. The editor can seek to a finding and select its block in the matching revision. [ADR-010](adr/010-visual-assessment.md)

The backend run outside the native render integration file passed 175 tests and 687 subtests. Two native integration cases passed for an intentional fade-in opening and a dot crossing the viewport. Chromium verified that the Visual checks dialog seeks to the reported frame and selects the block. Reassessing that MP4 reproduced its saved report exactly, with 12 sampled frames and three findings in about 1.4 seconds on this host. The 40 frontend tests, type checking, and production build passed. The build retains its existing large-chunk warning.

## Native label assessment

Supported 2D Cairo exports record Manim label bounds and match them to decoded presentation timestamps. Visual checks report clipped, overlapping, undersized, and low-contrast labels. Bounds overlap is advisory. Size and contrast checks use settled labels, and contrast also requires a uniform nearby backdrop. The report preserves evidence and block IDs for inspection. Project import applies graph and renderer defaults before opening the editor. [ADR-010](adr/010-visual-assessment.md)

Three native integration tests passed, including label evidence, viewport crossings, and a typography example with animation boundaries between frame times. A focused rerun also verified that labels in a grouped fade count as animating until the subsequent hold. Chromium verified offscreen findings and imported overlapping labels through actual MP4 exports. The backend run outside the native render integration file passed 175 tests and 687 subtests. The 40 frontend tests, type checking, and production build passed. The build retains its existing large-chunk warning.

## Reviewable visual repair

Native label findings can propose one position, size, or color change on supported typography blocks. The editor requires a verified candidate export with evidence for the original finding before applying the patch. Draft autosave and render tracking use the same scene ID for imports. [ADR-010](adr/010-visual-assessment.md)

The native API fixture exercised clipping, overlap, size, and contrast proposals and rejected stale revisions and changed scene content. The backend run outside native render integration passed 175 tests and 687 subtests. All 43 frontend tests and the production build passed. Frontend checks cover missing per-label evidence, stale candidate identity, a recurrent finding, and a new overlap introduced by the candidate.

Three Chromium scenarios passed for compiler-guided repair, offscreen navigation, and visual repair of imported overlapping labels. The overlap workflow verified that autosave retained the queued scene ID. Both MP4s contained the two labels at 0.416667 seconds, and only the original reported the overlap. A focused rerun verified that the candidate player seeks to that timestamp before approval.

The draft apply and saved revision endpoints now verify visual repair evidence from both stored manifests. The native camera regression rejected missing proof, the original render supplied as the candidate, and altered operations. It then applied the verified edit and saved a revision containing the candidate render ID. The label proof regression rejected missing measurements, a recurrent overlap, and a new overlap involving the edited label. [API contract](API.md)

Both Chromium visual repair workflows passed through the API check. The camera candidate cleared all four original findings across 12 sampled frames. The label candidate cleared the overlap and retained both label measurements at the required timestamp. Its overall visual coverage was partial. The 55 focused backend tests, 44 frontend tests, and production build passed.

## Native layout assessment

The renderer captures projected bounds for stable 2D vector objects. The report compares earlier native samples and expected primitive poses, and links a finding to both frames when a sampled reference exists. Label repair review also checks for new layout findings on the edited block. [ADR-010](adr/010-visual-assessment.md)

A native regression injected a shift, resize, and disappearance into generated test source while retaining the authored scene IR. The verified MP4 report found all three discrepancies and accepted a scheduled scale on another block. All 12 native integration tests and nine subtests passed. The 177 backend tests outside native rendering passed, including 687 subtests. Both Chromium visual workflows, the focused frame-jump rerun, the 43 frontend tests, type checking, and the production build passed.

## Camera framing repair

Native bounds can propose a single edit to widen a 2D camera frame. The editor requires the measured target to fit at the original sample times, preserves the evidence needed to compare the two exports, and checks for new scene findings before enabling Apply. [ADR-010](adr/010-visual-assessment.md)

In the Chromium overlap lesson, setting Shift X to 12 left the dot outside the original 14.222-unit frame at all three stable observations. The candidate widened the frame to 19.17 units. All three observations fit, the report contained zero findings across 12 decoded samples, and the shift and timeline were preserved. Applying the approved proposal marked the prior export stale.

The native API benchmark exercised a scene whose frame came from a Configure Camera block. Its single parameter edit produced a decoded candidate with the expected IR digest, the dot framed at every original measurement, and zero findings. The Chromium suite also reran the overlapping-label repair successfully.

## Optional vision review

The editor can explicitly submit up to four verified export samples and a visual objective to OpenAI Responses or Ollama. The API saves validated advisory findings with the model, frame timestamps and hashes, and the verified export identity. The original manifest retains its deterministic and mathematical checks. [ADR-010](adr/010-visual-assessment.md)

The 181 backend tests outside native rendering passed with 687 subtests. Coverage includes provider request formats, altered artifacts, invalid frame references, concurrent review requests, and result reuse. Three Chromium scenarios passed, including an actual Manim export reviewed through a loopback provider fixture and a jump to the resulting frame. The 43 frontend tests, type checking, and production build passed. The build retains its large-chunk warning. Live model behavior remains unverified because neither an OpenAI API key nor an Ollama service was available on this host.

## Offline bilingual retrieval

The 46-query graded fixture reached 100% macro Recall@5 on its 41 positive queries, up from 27.24%. All 304 English registry queries kept their prior top-ten rankings. The separate Russian paraphrase fixture reached 83.33% Recall@5 and documents the remaining terminology gaps. [Benchmark details](RAG_PIPELINE.md#bilingual-retrieval-evaluation)

## Idempotent render submission

The render endpoint persists a request key alongside its job. Two simultaneous submissions with the same key and body returned one job ID and dispatched once on SQLite and PostgreSQL 18. A fresh manager replayed the cancelled job directly from storage. A conflicting revision returned HTTP 409. The PostgreSQL migration upgraded and downgraded a database seeded with an older job, which remained readable. [ADR-013](adr/013-persistence-and-render-submissions.md)

Chromium dropped the first response after the API queued the parabola lesson. The editor retried with the same key and received the original job ID. Saved project history contained one job and the downloaded 854×480, six-second MP4 decoded successfully.

## Queued render recovery

The API startup and periodic sweep recover committed, undispatched jobs. Celery dispatch retries broker connection errors with persisted backoff. A per-job execution lock prevents concurrent duplicate deliveries, and distinct media directories isolate separate runs. The verified manifest and successful status publish together. [ADR-013](adr/013-persistence-and-render-submissions.md)

A loopback API process exited immediately after committing the render. A fresh process replayed the same job ID and produced a 2,262-byte MP4 that passed full decode and matched the manifest hash. A separate live connection-refusal probe kept the Celery job queued for recovery. SQLite and PostgreSQL 18 passed the persisted retry, legacy task ID, and duplicate-delivery checks with a broker fixture.

The native restart, camera framing, and label assessment tests passed. The Chromium parabola workflow also passed the dropped-response retry, saved history check, and MP4 decode.

## Interrupted local render recovery

A private pipe ties the native renderer to its worker. Recovery waits for execution and native-process locks to clear, then restarts the saved scene once under the original job ID. Both attempts use separate media directories. A second interruption exhausts the persisted attempt budget. [ADR-013](adr/013-persistence-and-render-submissions.md)

On Windows, the integration test forced the API process to exit after its first native subprocess signaled readiness. The job log showed that the supervisor stopped the first subprocess before attempt two. The second attempt produced a fully decoded MP4 whose downloaded bytes matched the manifest hash. Four native tests passed, including queued recovery, camera framing, and label assessment. The API fixture verified that recovery skips either held lock and launches no renderer after the attempt budget is exhausted.

## Render lifecycle stages

Render polling and history expose the current stage and attempt. The Scene preview and candidate review show live progress. A native render recorded `running`, `encoding`, and `verifying` before publishing `completed` with the manifest. A separate Manim run signaled encoding with geometry capture disabled. The API regression checked preparation and verification, including the lack of an artifact during verification. Chromium showed progress in the parabola export and the camera repair candidate.

## Live broker and worker recovery

The loopback test used PostgreSQL 18.3, the Redis 8.2.10 Windows port, and Celery 5.7 with the solo pool. The API kept a job queued while Redis refused connections. After Redis came online and received the task, the test terminated Redis and restarted it on the same append-only files with `appendfsync always`. A Celery worker acknowledged the restored task and produced a verified MP4. [Redis for Windows release](https://github.com/redis-windows/redis-windows/releases/tag/8.2.10)

The test then killed a worker with one unacknowledged delivery and a live native subprocess. The supervisor stopped that subprocess before the replacement began attempt two. The original job ID produced a fully decoded MP4 in 44.94 seconds from replacement worker launch, and the download matched the manifest SHA-256. The broker used its default visibility timeout. The focused regression also checks that recovery respects all three locks, publishes once after they clear, and ends the job after a second interruption. [ADR-013](adr/013-persistence-and-render-submissions.md)

A disposable Ubuntu 24.04 WSL2 instance ran the Linux Compose stack with Docker Engine 29.1.3 and Compose 2.40.3. The PostgreSQL migration completed, the web proxy reached the API, and the API container reached Qdrant's readiness endpoint. The test found two startup issues and verified the fixes. The web service now joins the bridge that publishes its port, and the npm lockfile includes the Linux native dependencies alongside the existing Windows dependencies.

The API queued a job while Redis was down and published it after reconnecting. A Redis restart preserved that delivery in the append-only log. The worker completed it on attempt one. The test then killed the Celery prefork child while its native renderer was live. The supervisor stopped that renderer before attempt two. The same worker container completed the original job, and replaying the request key returned the same completed job. Both 320×180 MP4s passed full decode and matched their manifest SHA-256 values. The test confirmed the worker's non-root UID, read-only root, dropped effective capabilities, `no-new-privileges`, and internal-only network. [Compose recovery smoke test](../services/api/scripts/verify_compose_rendering.py)

The 185 backend tests outside native rendering passed with 694 subtests. The API rejected two unsupported qualified component requests before invoking a generator. A Russian projection prompt passed the existing structured generation and compiler boundary with a fixture model response. Chromium verified English dependency search and Russian offline search through the editor, including adding a returned block. The 43 frontend tests and production build passed.

## Correlated operational telemetry

The API assigns an `X-Request-ID` and emits structured stage timings. Render submissions and replays link to the worker through the existing job UUID. The worker reports the first queue delay, attempt duration, MP4 verification, and visual assessment. The API records native preview cache decisions. OpenAI Responses and Ollama emit numeric token usage when supplied by the provider. [ADR-015](adr/015-evaluation-and-observability.md)

A loopback Uvicorn instance with fresh SQLite state rendered a 320×180 Manim scene. A replay returned the same job under a new request ID. Both IDs appeared in the live server log, and the downloaded MP4 matched the fully decoded manifest SHA-256. That run recorded 95 ms of queue delay, 30,953 ms in native rendering, and 41,649 ms for the whole attempt. The API regression confirmed that authored content, caller-supplied request IDs, provider error text, and raw URLs stayed out of the new records.

An in-process Alembic upgrade had disabled application loggers during the combined suite. The migration now preserves caller logging, and the standalone CLI still emits migration progress. The ordered migration, telemetry, and native render checks passed together, including a preview cache miss, hit, and invalidation. The 191 backend tests outside native rendering also passed with 694 subtests.

## Live generation benchmark

The November 12 Codex CLI run used the provider default model and offline retrieval. It passed the five fixture cases on the first attempt. Each proposal reapplied and compiled to the same IR, and all 17 draft nodes were registered and retrieved. The cases checked circle timing, a parabola shift, a verified cubic derivative, Russian vector projection, and a change that preserved an existing scene. The median response took 15.01 seconds and the slowest took 23.75 seconds. [Reproduction command and metric definitions](RAG_PIPELINE.md#live-generation-evaluation)

The regression fixture verified that a single successful repair counts toward final validity and that a valid patch with the wrong radius fails the task check. The live generation sample used zero repairs. Automatic repair after live generation, token usage and cost for Codex, and human acceptance remain unmeasured.

## Live compiler repair benchmark

Four invalid scenes reproduced their declared compiler diagnostics before provider calls. The default Codex CLI model corrected an invalid radius, connected a required input, replaced an unregistered component, and restored linear easing for a projectile. Each repair used one model call and one patch operation. All four patches reapplied and compiled, and the grader verified exact preservation of the other graph, timeline, and scene settings. Median proposal latency was 8.35 seconds. [Reproduction command and criteria](RAG_PIPELINE.md#compiler-repair-benchmark)

All four 320×180 MP4s matched the repaired IR and the manifest SHA-256 after full decode. The projectile had complete visual assessment. The three circle reveals had partial assessment because Create requires native execution and the approximate evaluator supplied no geometry estimates for those samples. The decoded pixel checks reported zero findings across the four renders. [Approximate evaluator coverage](adr/005-lightweight-scene-evaluator.md)

## Persisted proposal runs

The editor tracks model proposals by run UUID and scene revision. Cancellation and scene edits record terminal status and release the editor. The API checks the recorded state before and after provider calls and before publishing the candidate. A late response after cancellation, supersession, or expiry cannot trigger corrective retrieval or publish a proposal. A second API process retrieved a completed live Codex proposal from the same SQLite database and confirmed its IR digest and base revision. [Run API](API.md#versioned-scene-and-proposal-endpoints)

The SQLite migration upgraded, downgraded, and upgraded again while preserving render submissions. The targeted backend suite passed 59 tests. Chromium verified both terminal states against the real stop and status endpoints, and exercised expression repair through a native Manim frame preview and application of the patch.

Model proposal reviews now record rejection, draft approval, or a committed revision. The browser test uses a local model fixture and real retrieval, compilation, and persistence. It verified that rejection leaves the canvas untouched, draft approval can be undone without changing the saved scene, and a committed revision survives reload. Backend tests verified that concurrent rejection and commit produce one decision and that a rejected commit leaves the saved project and revision history intact. [Review API](API.md#versioned-scene-and-proposal-endpoints)

The browser review rendered a candidate MP4 and displayed the report before committing. Two submissions returned the same job ID. The manifest matched the reviewed IR and recorded successful decoding of the 854×480 video and 11 sampled frames. Visual coverage was partial because some geometry checks lacked supported observations. No vision model ran. The run retained the render and revision references after commit. A backend test also confirmed one dispatch for two concurrent submissions and cancellation on rejection. [Candidate render API](API.md#versioned-scene-and-proposal-endpoints)

Chromium verified a visual repair from a tracked proposal through two native Manim renders. The first manifest reported overlapping labels. The linked repair changed one label's position and kept the original timeline and editor base revision. Both reports sampled 11 frames. The second report confirmed native coverage at the original finding time and recorded zero findings with partial overall coverage. The server rejected approval without the repaired render and with the original render supplied as proof. Approval after verification added both labels to the draft. [Repair API](API.md#versioned-scene-and-proposal-endpoints)

Tracked OpenAI and Ollama runs share a configurable output allowance across generation and corrective repair. The API tests exercised both adapters at their HTTP boundary. A 125-token run charged 90 reported tokens for generation, limited the repair to 35, and recorded 110 output tokens after the repair. Missing usage kept the entire reservation. A provider response reporting more tokens than requested exhausted the run without publishing a proposal. [Budget API](API.md#versioned-scene-and-proposal-endpoints)

Linked candidate jobs use a persisted 240-second default deadline from the first worker claim through sampled assessment. Recovery tests exercised the local and Celery paths with the original deadline. The worker stopped a subprocess that exceeded a three-second budget and exposed neither an MP4 nor a manifest. Chromium completed a real Manim candidate in about 41 seconds. A fresh API process confirmed that its decoded artifact and 11-frame report finished before the saved deadline. [Budget API](API.md#versioned-scene-and-proposal-endpoints)

Tracked OpenAI Responses calls can reserve model cost from the provider's input-token count and the allowed output. Backend tests verified a repair within the remaining balance, an unaffordable repair blocked before inference, and conservative charging when usage is missing. Chromium exercised three review decisions with the local Responses fixture and a real Manim candidate render. A fresh API process recovered the configured limit and charge for each run. The fixture used synthetic rates and token counts. [Cost API](API.md#versioned-scene-and-proposal-endpoints)

Chromium verified proposal recovery after reloading during delayed generation on an unsaved draft, during a native render on a saved scene, and before verifying a linked visual repair. The delayed generation issued one proposal POST. The saved scene resumed the same render job and committed its revision. The linked repair retained its original finding and completed verification before draft approval. Cancellation, supersession, and recovery of a missing project's local draft also passed. [Run API](API.md#versioned-scene-and-proposal-endpoints)

## Visual proposal review

The proposal review can open a read-only candidate graph before approval. It highlights added and modified blocks and affected connections. While the current scene matches the proposal base, the Original view shows prior block values and marks removals. The graph can fit the full scene or focus on the affected blocks. [Review UI](API.md#versioned-scene-and-proposal-endpoints)

Chromium verified the added blocks and connection in a generated circle proposal, and compared the corrected and original expression in a repair proposal. Both workflows produced native Manim output. The tests verified that opening and closing the graph leaves the editor canvas unchanged until approval. The 44 frontend tests and production build passed.

## Workspace draft recovery

When a saved project is absent from the server's project list, the editor restores its browser draft as an unsaved copy with a fresh project ID. The copy retains every scene, the active scene, and pending edits. Browser drafts hold scene data, while project asset files live in server storage. Chromium verified recovery after two reloads, saving both scenes, and zero requests for the missing project after reload.

## Editor diagnostic navigation

Validation diagnostics focus named fields in Properties. Mathematical verification links to the expected result and the connected expression when those fields are present. A type mismatch focuses the selected connection and frames both ends. A timeline overlap opens Timeline, highlights both tracks, and moves the playhead to the overlap. The later event's Start control receives focus. These highlights follow the scene revision that produced the diagnostic.

Chromium exercised a range error that points to two fields, an imported type mismatch, a false derivative, and an overlap that compiled successfully after moving one event. A real Manim render failure mapped back to the expression and its generated Python line. The 48 focused backend tests, 44 frontend tests, and production build passed.

## Generated compiler invariants

The backend suite runs 600 reproducible Hypothesis cases across ten test configurations. They check canonical IR and Python across reordered graphs, ordered multi-input ports, illegal cycles, mismatched port types, half-open timeline intervals, legacy event IDs, patch replay and stale revisions, and combined geometric and exact matrix claims. The focused run passed 15 tests and 18 subtests, including the bundled Python source hashes. The backend run outside the native integration file passed 231 tests and 694 subtests. A native integration test separately verified the decoded MP4, its manifest and sampled pixels, and preview cache reuse and repair. [Reproduction command](adr/015-evaluation-and-observability.md)

## Physical path position

Verify Path Position adds a canonical claim for the expected position on a projectile, constant-acceleration, harmonic, or spring path at one physical time. The numerical check shares the approximate preview model and reports the authored tolerance in meters. The focused backend suites compared the four models with Manim playback, checked forged IR and legacy source hashes, and verified preflight rejection for false and out-of-range claims. Chromium blocked the projectile export with an incorrect expected position, then exported and decoded the MP4 after correction. The decoded frame showed the dot near the predicted position at the corresponding playback time. The production build and 44 frontend tests passed. [Mathematical verification](adr/004-mathematical-verification.md)

## Tangent alignment

Verify Tangent Alignment checks the drawn line's contact and direction on the Function Graph's explicit axes. It uses a finite two-sided derivative at an interior point and accounts for axis offsets and unequal scales. Chromium confirmed that changing a line endpoint blocked export and that restoring it produced a decodable Manim MP4 with visible curve and tangent pixels. The native render took 85.6 seconds including preparation and verification. The targeted backend run passed 64 tests and 698 subtests, including all bundled Python source hashes. The production build and 44 frontend tests passed. [Mathematical verification](adr/004-mathematical-verification.md)

## Approximate framing at the playhead

Fast geometry reports whether estimated bounds are inside, crossing, or outside the frame, and whether an object is hidden. The evaluator uses the output aspect ratio to derive frame height and treats exact boundary contact as inside. A native Cairo camera confirmed the effective height for a custom 4:3 profile. Chromium checked an object moving across and beyond the frame, selected its block from the report, and scrubbed back to see it inside. A second browser workflow captured a native still frame through fallback. The production build and 44 frontend tests passed. [Evaluator contract](adr/005-lightweight-scene-evaluator.md)

## Native preview frame seeking

Preview extraction now seeks on the FFmpeg input with accurate seeking and holds the per-key cache lock until the PNG is read. The final-frame window now scales with the frame rate. The previous fixed 0.25-second window returned no frame at the end of a 1 fps preview. New stage records time dependency capture, cache lookup, native rendering on a miss, and extraction. [ADR-009](adr/009-render-cache-and-manifests.md#still-frame-extraction)

A probe of synthetic H.264 clips from 1 to 30 fps, including one-frame videos, found identical PNG bytes from the previous and new commands at every frame time, every midpoint between frames, and times past the end. The new tail window returned the true last frame in each clip. `tests/test_render_cache.py` passed 11 tests. These include non-keyframe equivalence against a frame-index decode, the 1 fps final frame for one- and three-frame videos, the output-seeking fallback, and the lock held during extraction. The two native integration tests for manifest and preview reuse and for the final frame at the timeline end passed in 120 seconds.

From `services/api`, `python scripts/benchmark_preview_seek.py --repeats 5` encoded an 854×480, 24 fps, 60-second clip with FFmpeg 8.1.2. Hashes matched at all six timestamps. Median extraction at 57.1875 seconds took 2.07 seconds with the previous command and 0.49 seconds with input seeking. Other timestamps were 1.75 to 2.84 times faster. Other sessions' Manim and browser processes were running on the eight-core host during the measurement.

## API admission controls

The API caps non-upload request bodies at 8 MiB by default, including chunked bodies. It can also require a shared bearer token and limit render and model POST requests per client address. Rejections keep a request ID and CORS headers and log only their reason. [ADR-012](adr/012-rendering-security.md#api-admission-controls)

`tests/test_hosted_controls.py` passed six tests. They cover configuration parsing, route classification, per-class and per-client windows with `Retry-After` and reopening, bearer validation with a public health check, and declared and streamed oversize bodies with the upload exemption. A request to the full Studio app checked the 413 status, CORS header, request ID, and telemetry record. This is not user authentication, project authorization, or tenant isolation, and it has not run in a hosted environment.

With the controls installed on the Studio app, the backend run outside the native render integration file passed 250 tests and 714 subtests in 8 minutes 27 seconds. Ruff found no issues in the changed Python files. The frontend was unchanged, so its tests and build were not rerun.

## Specification audit (2026-11-13)

This table lists the sections of the master specification that are not fully covered by the increments above, with their current state. Sections not listed have implementation and test evidence earlier in this document.

| Specification area | State | Evidence or remaining work |
| --- | --- | --- |
| §5 Temporal model | Partial | Half-open intervals, resource conflicts, lifetimes, and native group lowering are covered. Resource precision for nested groups and camera actions is open. |
| §6.7 Physics verification | Partial | Dimension-typed inputs, constant force, projectile, constant acceleration, harmonic, and spring path claims. Conservation-based models (energy, momentum) have no claim type. |
| §8.5 Optional reranking | Not measured | No cross-encoder is integrated. Russian paraphrase Recall@5 is 83.33%. |
| §9.3 Workflow states | Partial | Proposal runs persist generation, repair, candidate render, review decision, cancellation, supersession, expiry, and budget exhaustion. Automatic render evaluation followed by automatic repair is user-triggered, not a closed loop. |
| §12.3 Vision Critic | Partial | Structured advisory findings through OpenAI Responses or Ollama with a loopback fixture. Live model quality is unmeasured because no API key or Ollama service is available here. |
| §12.4 Visual repair | Partial | Label position, size, color, and camera framing repairs with verified candidates. Other finding types report without a repair proposal. |
| §13 Model gateway and llm-d | Boundary only | [ADR-011](adr/011-model-gateway.md). A compatible endpoint, routing policy, and distributed-serving benchmark are unmeasured and deferred by the adoption criteria. |
| §14.3–14.4 Hosted security | Partial | Compose worker isolation verified on Linux. API size caps, an optional shared token, and rate limits are tested locally. User accounts, project authorization, quotas, audit logging, and per-job sandboxes are not implemented. |
| §15.3 Workload separation | Partial | MP4 jobs use a dedicated queue and worker. Native previews run in the API process, one at a time per process. Model calls run in request threads without a separate concurrency budget. |
| Phase 8 Load and deployment | Not done | No load test, hosted deployment, or hosted rollback rehearsal. Deployment requires separate user direction. |
| §23 ADRs | Complete | ADR-001 through ADR-015 exist. [ADR-011](adr/011-model-gateway.md) and [ADR-014](adr/014-editor-integration.md) were added in this increment. |
| §24 CI | Running | `.github/workflows/ci.yml` runs on GitHub for pull requests, pushes, and a nightly full browser suite. The full suite runs only on pushes and the schedule. A Nov 19 run failed when an Ubuntu mirror returned HTTP 503. The package install now retries apt downloads, and the whole step up to three times. |

Known test limit: `test_render_integration.py::test_native_labels_report_clipping_overlap_size_and_contrast_at_decoded_times` polls for 120 seconds, and its post-render checks can exceed that on this host.

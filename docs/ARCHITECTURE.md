# Architecture

## Boundaries

```text
React Flow editor
      │ normalized project/graph JSON
      ▼
FastAPI + Pydantic
  ├─ SQLAlchemy project and render-job repositories
  ├─ component registry and hybrid BM25/vector retrieval
  ├─ optional schema-constrained LLM proposals and explicit review
  ├─ graph validator and port checker
  ├─ typed scene IR and ManimCE code generator
  ├─ versioned project JSON storage
  └─ local thread queue or Celery/Redis dispatch
       │ allowlisted generated source and durable job id
       ▼
isolated ManimCE worker → FFmpeg MP4 → verified shared artifact
```

The frontend's XYFlow nodes and edges are mapped into the normalized `NodeGraph` request before an API call. Backend schemas do not import React Flow types. The registry is the source of truth for port types, parameters, categories, compiler operation kinds, and mapped documentation symbols. Retrieval indexes attributed seed records, installed ManimCE API docstrings, registry definitions, and examples in memory for BM25; it optionally persists dense vectors in Qdrant and reranks candidates with component metadata. The embedding provider and vector store sit behind small adapters.

## Backend layout

`services/api/app` is organised by responsibility:

| Path | Contents |
| --- | --- |
| `main.py` | App factory: middleware, exception handlers, lifespan (startup validation, render recovery, graceful shutdown), router registration |
| `config.py` | Typed Pydantic v2 `StudioSettings` and `validate_startup_config()` for all environment configuration |
| `observability/` | Structured JSON/text logging (`logging.py`), request correlation IDs, and zero-dep Prometheus metrics registry (`metrics.py`, exposed at internal `GET /metrics`) |
| `routers/` | HTTP routes: `system` (`/api/health`, `/api/ready`, `/metrics`), `account`, `catalog`, `ai`, `pipeline`, `graphs`, `projects`, `renders` |
| `api_support.py` | Process-wide `render_manager` and `animation_engine`, request id parsing; routers read the render manager through this module so tests can swap it |
| `catalog/` | Block families (`algebra`, `physics`, `plotting`, …) and their compiler operations; `release.py` is the release gate |
| `retrieval/` | Knowledge index, seed records, Russian aliases, embeddings, Qdrant adapter, upstream ManimCE docs |
| `verification/` | Symbolic, matrix and safe-expression checks; `symbolic_worker` runs in a subprocess |
| `visual/` | Sampled visual assessment, label/layout checks, visual repair, optional vision review |
| top level | Registry, validator, compiler, IR, graph patches, proposals, rendering, render cache/identity, storage, sandbox broker transport, Celery tasks |

Rendering, Celery and subprocess entry points (`rendering.py`, `render_tasks.py`, `render_supervisor.py`, `native_label_capture.py`) stay at the top level on purpose: worker task names, subprocess launch paths and `celery -A app.render_tasks.celery_app` refer to them. `render_identity.compiler_version()` fingerprints every module in the package tree, including subpackages, so a compiler change anywhere invalidates cached previews.

## Providers and admission

Model providers implement one structured-output contract behind a configured adapter, so the compiler never depends on a provider's message format. [ADR-011](adr/011-model-gateway.md) Request admission (body size, optional shared token, per-client render and model rate limits) runs before any route handler. [ADR-012](adr/012-rendering-security.md#api-admission-controls) The editor's review, preview, and diagnostic modules map onto these API contracts. [ADR-014](adr/014-editor-integration.md)

## Graph and compiler flow

1. Pydantic validates the outer versioned graph shape.
2. The validator resolves component IDs, fills defaults, checks scalar bounds and structured values, parses mathematical expressions with an AST allowlist, validates connection handles/types/cardinality, checks required ports and dependency cycles, and validates timeline references.
3. The compatibility adapter normalizes the graph into `m2m.ir.v1`, with typed wire endpoints, timed events, renderer information, and supported constraints. The emitter lowers this canonical format into its private Manim dataclasses. [ADR-001](adr/001-canonical-animation-ir.md)
4. The engine registry selects an `AnimationEngine` adapter. `ManimCEEngine` exposes graph validation, typed compilation, and a quality-aware render command; the API and render worker use this same boundary. The adapter maps each supported registry kind through a fixed generator. It does not concatenate arbitrary Python or use UI-specific node internals.
5. Timeline events use seconds and carry an allowlisted easing key. The editor exposes duration, start time, easing, zoom, and a playhead linked to the MP4 preview's current time. The compiler maps easing keys to ManimCE rate functions. Analytic projectile travel requires linear easing to preserve physical time in the constant-gravity model. The temporal analyzer checks resource access over half-open intervals before lowering. Independent events can overlap at different start times. Supported primitives can move and change style concurrently through property-specific animations. Sequence and Parallel control blocks validate relationships between scheduled nodes. Delay lowers to Wait, and Repeat expands transient emphasis animations into `Succession`. [ADR-003](adr/003-temporal-event-semantics.md)
6. The compiler returns generated Python with a source map. The Code panel can reveal the statement for the selected block. A failed MP4 job retains structured diagnostics and logs, and its editor can use mapped diagnostics to select the affected block. [ADR-008](adr/008-compiler-source-maps.md)
7. Verification blocks contribute typed constraints to the IR. Graph validation runs bounded symbolic analysis and exact geometry and SI checks before emission or proposal application. The editor shows the result, assumptions, and a counterexample when available. [ADR-004](adr/004-mathematical-verification.md)
8. The evaluator computes the supported scene subset at a requested time and returns transforms, bounds, visibility, and capability warnings. `scene_evaluator.py` handles time, bindings and animations, `scene_shapes.py` has one function per kind of block, `path_geometry.py` builds and cuts paths, and `expression_values.py` works out expressions. Fast geometry uses those states for the preview canvas. Unsupported scenes direct the user to a native frame render. [ADR-005](adr/005-lightweight-scene-evaluator.md)
9. Native preview reuse checks a content-addressed render identity and verified artifact manifest. MP4 exports persist that provenance with the output. Both paths run full video decoding and compare the actual dimensions and frame rate with the selected profile. [ADR-009](adr/009-render-cache-and-manifests.md)

## Persistence and jobs

Project documents use schema version `1.0.0` and live as JSON payloads in SQLAlchemy's `projects` table. Each project contains named scenes, an active-scene ID, asset metadata, and source-version metadata; the root graph/timeline fields remain a snapshot of the active scene for compatibility. SQLite with metadata-based initialization is the zero-configuration local default; PostgreSQL uses Alembic migrations. Existing JSON project files in `data/projects` are imported into the database without deleting their source files. Render job state, request metadata, task ID, cancellation flag, and artifact/log locations live in `render_jobs`; generated source and logs live in a UUID-named directory under `data/renders`. Scene assets and verified MP4 output use a storage adapter that persists locally by default or to an S3-compatible bucket when configured; object-store downloads stream through the API.

Approved AI proposals can be applied to a draft or saved as scene revisions. Saving uses a project compare-and-set and records the accepted patch and snapshot in the same transaction. [ADR-002](adr/002-transactional-graph-patches.md)

The local development queue uses an in-process thread pool and starts a bounded subprocess using the selected engine adapter's render command. Compose uses Redis-backed Celery dispatch to a separate `render-worker` service (`Dockerfile.api` multi-stage runtime image with compilers stripped). In hosted mode (`docker-compose.hosted.yml`) and private-renderer mode (`docker-compose.renderer.yml`), the API and worker delegate every render over a private Unix socket (`/run/manim-studio/sandbox.sock`) to the host sandbox broker (`deploy/systemd/manim-studio-broker.service`), which starts a disposable, network-less, read-only container per job. For workstations without local LaTeX/Manim, `MANIM_STUDIO_RENDER_QUEUE=remote` sends compiled scenes to an isolated `MANIM_STUDIO_ROLE=renderer` host over Tailscale or a loopback tunnel (see [`private-renderer.md`](private-renderer.md) and [`COLAB_GUIDE.md`](COLAB_GUIDE.md)). Internal Prometheus metrics are served at `GET /metrics` (blocked externally by `deploy/nginx.conf` and scraped by the optional `docker-compose.observability.yml` overlay). The API and renderer coordinate cancellation through the database; the renderer checks that durable flag while running and terminates the process group. The Manim subprocess receives only runtime/path and rendering configuration variables, never API, database, or broker credentials. The worker shares the artifact volume and internal service network, has no external network route, runs non-root with a read-only root filesystem, and is bounded by container CPU/memory/process limits.

Render requests can carry an idempotency key. The API commits the render snapshot and hashed key in one database transaction before dispatch. A database uniqueness constraint resolves concurrent submissions, and replays read the existing job from storage. Startup and periodic recovery resume committed jobs that still need dispatch. Celery producers and workers use per-job advisory locks on the shared render volume, and the job record publishes success and verified artifact metadata together. [ADR-013](adr/013-persistence-and-render-submissions.md)

## Deliberate first-slice choices

- SQLite keeps first-run setup usable without Postgres or Docker; PostgreSQL and Alembic provide the relational deployment path.
- The renderer invokes only compiled, registry-backed graph output. Arbitrary user Python is not accepted or executed by the API.
- Retrieval combines version-matched installed ManimCE API docstrings, attributed seed docs, component metadata, verified examples, and a manually refreshed, version-pinned official Sphinx API manual. The crawler uses a bounded page count and response size, validates the official docs host, caches successful records locally, and reports partial failures. Optional OpenAI embeddings and Qdrant provide dense retrieval and rank fusion. Cross-encoder reranking and a larger evaluation corpus remain future work.
- AI graph generation uses retrieved registry IDs and schema-constrained JSON through provider adapters for OpenAI Responses, local Ollama, and the optional Codex CLI. OpenAI credentials plus a model, or an Ollama model, must be configured. Codex uses the saved CLI login and runs from a temporary read-only workspace; use it only with a trusted local API. Existing graph nodes and timeline are preserved; final graph validation is still authoritative.
- Generated Python is a read-only view with a `.py` download. The editor does not provide bidirectional Python-to-node conversion or custom code execution.
- ManimCE is the only registered engine adapter. The `AnimationEngine` protocol keeps validation, compilation, and render-command selection behind a stable boundary; ManimGL is not supported.

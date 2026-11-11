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

## Graph and compiler flow

1. Pydantic validates the outer versioned graph shape.
2. The validator resolves component IDs, fills defaults, checks scalar bounds and structured values, parses mathematical expressions with an AST allowlist, validates connection handles/types/cardinality, checks required ports and dependency cycles, and validates timeline references.
3. The compatibility adapter normalizes the graph into `m2m.ir.v1`, with typed wire endpoints, timed events, renderer information, and supported constraints. The emitter lowers this canonical format into its private Manim dataclasses. [ADR-001](adr/001-canonical-animation-ir.md)
4. The engine registry selects an `AnimationEngine` adapter. `ManimCEEngine` exposes graph validation, typed compilation, and a quality-aware render command; the API and render worker use this same boundary. The adapter maps each supported registry kind through a fixed generator. It does not concatenate arbitrary Python or use UI-specific node internals.
5. Timeline events use seconds and carry an allowlisted easing key. The editor exposes duration, start time, easing, zoom, and a playhead linked to the MP4 preview's current time. The compiler maps easing keys to ManimCE rate functions. Analytic projectile travel rejects non-linear easing because easing would change the physical time parameter and invalidate the constant-gravity model. Sequential events are emitted in stable start/node order. Events sharing a start time compile as an `AnimationGroup` with each animation's configured run time. Partial overlaps with different start times are rejected because the current scheduler does not model those intervals yet. Sequence and Parallel control blocks validate explicit relationships between scheduled nodes; Delay is a scheduled Wait; Repeat expands transient emphasis animations into `Succession`.

## Persistence and jobs

Project documents use schema version `1.0.0` and live as JSON payloads in SQLAlchemy's `projects` table. Each project contains named scenes, an active-scene ID, asset metadata, and source-version metadata; the root graph/timeline fields remain a snapshot of the active scene for compatibility. SQLite with metadata-based initialization is the zero-configuration local default; PostgreSQL uses Alembic migrations. Existing JSON project files in `data/projects` are imported into the database without deleting their source files. Render job state, request metadata, task ID, cancellation flag, and artifact/log locations live in `render_jobs`; generated source and logs live in a UUID-named directory under `data/renders`. Scene assets and verified MP4 output use a storage adapter that persists locally by default or to an S3-compatible bucket when configured; object-store downloads stream through the API.

Approved AI proposals can be applied to a draft or saved as scene revisions. Saving uses a project compare-and-set and records the accepted patch and snapshot in the same transaction. [ADR-002](adr/002-transactional-graph-patches.md)

The local development queue uses an in-process thread pool and starts a bounded subprocess using the selected engine adapter's render command. Compose uses Redis-backed Celery dispatch to a separate `render-worker` service. The API and renderer coordinate cancellation through the database; the renderer checks that durable flag while running and terminates the process group. The Manim subprocess receives only runtime/path and rendering configuration variables, never API, database, or broker credentials. The worker shares the artifact volume and internal service network, has no external network route, runs non-root with a read-only root filesystem, and is bounded by container CPU/memory/process limits.

## Deliberate first-slice choices

- SQLite keeps first-run setup usable without Postgres or Docker; PostgreSQL and Alembic provide the relational deployment path.
- The renderer invokes only compiled, registry-backed graph output. Arbitrary user Python is not accepted or executed by the API.
- Retrieval combines version-matched installed ManimCE API docstrings, attributed seed docs, component metadata, verified examples, and a manually refreshed, version-pinned official Sphinx API manual. The crawler uses a bounded page count and response size, validates the official docs host, caches successful records locally, and reports partial failures. Optional OpenAI embeddings and Qdrant provide dense retrieval and rank fusion. Cross-encoder reranking and a larger evaluation corpus remain future work.
- AI graph generation uses retrieved registry IDs and schema-constrained JSON through provider adapters for OpenAI Responses, local Ollama, and the optional Codex CLI. OpenAI credentials plus a model, or an Ollama model, must be configured. Codex uses the saved CLI login and runs from a temporary read-only workspace; use it only with a trusted local API. Existing graph nodes and timeline are preserved; final graph validation is still authoritative.
- Generated Python is a read-only view with a `.py` download. The editor does not provide bidirectional Python-to-node conversion or custom code execution.
- ManimCE is the only registered engine adapter. The `AnimationEngine` protocol keeps validation, compilation, and render-command selection behind a stable boundary; ManimGL is not supported.

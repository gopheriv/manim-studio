# API

FastAPI publishes the OpenAPI document at `/openapi.json` and interactive docs at `/docs`.

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/health` | API, ManimCE, FFmpeg, LaTeX, registry, and optional AI/RAG configuration status |
| GET | `/api/components` | List blocks; optional `?category=` filter |
| GET | `/api/components/{component_id}` | Read one stable registry definition |
| GET | `/api/library/components` | List saved reusable graph components and searchable metadata |
| POST | `/api/library/components` | Validate and explicitly save a named graph fragment with tags and timeline |
| GET | `/api/library/components/{id}` | Read a saved graph component including graph and timeline |
| DELETE | `/api/library/components/{id}` | Delete a saved graph component and remove it from the live lexical index |
| POST | `/api/ai/search-components` | Hybrid semantic/BM25 retrieval (or BM25 fallback) of existing registry components with evidence |
| POST | `/api/ai/suggest-animation` | Retrieve registered Animation blocks matching a prompt, with source evidence |
| POST | `/api/ai/explain-node` | Explain one registered block and its validated parameter values using retrieved evidence and the configured LLM |
| POST | `/api/ai/reindex` | Reload versioned docs, registry definitions, examples, and cached upstream docs; optionally refresh the official manual and embed changed content |
| POST | `/api/ai/generate-graph` | Retrieve relevant blocks, request structured additions from the configured provider, then validate the merged graph |
| POST | `/api/ai/repair-graph` | Ask the configured provider for a complete graph repair; return it only after registry, graph, and compiler validation |
| POST | `/api/graphs/validate` | Validate normalized graph and timeline |
| POST | `/api/graphs/compile` | Validate and compile graph, timeline, and optional scene settings to deterministic ManimCE Python |
| GET / POST | `/api/projects` | List or create project documents |
| GET / PUT / DELETE | `/api/projects/{id}` | Read, update, or delete a project |
| GET / POST | `/api/projects/{id}/scenes` | List scenes or create a named scene in a project |
| GET / PUT / DELETE | `/api/projects/{id}/scenes/{scene_id}` | Read, update, or delete one scene; projects retain at least one scene |
| GET / POST | `/api/projects/{id}/assets` | List asset metadata or upload an asset into configured storage |
| GET / DELETE | `/api/projects/{id}/assets/{asset_id}` | Download or delete an uploaded project asset |
| GET | `/api/projects/{id}/renders` | List persisted render history for a project |
| POST | `/api/renders` | Validate, compile, and enqueue an asynchronous render |
| GET | `/api/renders/{id}` | Read render state and artifact/log URLs |
| GET | `/api/renders/{id}/logs` | Read retained render logs |
| POST | `/api/renders/{id}/cancel` | Cancel a queued/running render |
| GET | `/api/renders/{id}/artifacts` | Download verified MP4 output |

Invalid graphs return structured validation issues. Render creation returns HTTP 202 for a queued job and HTTP 422 for an invalid graph.

Saved graph components store a versioned graph fragment, its scheduled events, a name, description, and tags in the relational database. Create rejects graphs that fail the normal validator. New records become available to BM25 search immediately; when semantic retrieval is configured, run `/api/ai/reindex` to explicitly send changed corpus text to the embedding provider and update Qdrant. Retrieval evidence maps saved compositions back to their existing registry block IDs, so these records never introduce executable custom Python or compiler component IDs.

Scene configuration blocks form a single typed `scene` port chain rooted at `scene.create`. Camera frame dimensions, background color, output pixel resolution, and frame rate override the corresponding `scene` request fields during compilation. Pixel width and height must be configured together; when present, Manim's command line quality is retained as a fallback while the explicit dimensions are applied by the generated scene.

Control blocks are statically checked before compilation. Sequence inputs are ordered by connection creation order and require their scheduled events to follow that order without overlap. Parallel inputs require a shared start time and compile together as an `AnimationGroup`. Delay is a timeline Wait event. Repeat wraps a scheduled `Indicate`, `Wiggle`, `Flash`, or `Circumscribe` event and divides its total duration evenly among fresh animation instances; unsupported repeat sources are rejected. The existing `geometry.group` block groups Mobjects.

The browser's portable project export uses a `manim-studio-project` version 1 envelope around the regular versioned project document and embeds attached asset bytes as base64. Importing an envelope creates a new project and uploads each asset through the normal asset endpoint, so storage locations are regenerated for the new project. Older plain project JSON files remain importable; if they contain asset metadata without embedded bytes, users must upload those files again.

Component search accepts optional `category`, `tags`, and `manimVersion` filters. Every result includes matched terms and source evidence with the source URL, source version, retrieval date when available, supported ManimCE versions, and a short excerpt. `POST /api/ai/reindex` accepts an optional body. A bodyless request reloads the installed API docstrings, checked-in knowledge records, cached upstream docs, registry, and example projects without making network requests. To refresh the official ManimCE manual, send `{"includeUpstream": true, "maxPages": 800}`. `maxPages` is optional and bounded from 1 to 2,000. Reindex status reports `upstreamVersion`, discovered inventory pages, successfully downloaded pages, fetch or parse failures, and pages omitted by the page or total-text cap. Successfully parsed pages replace their cached records; failed and skipped pages retain their previous cache. The crawler follows the installed Manim version, reads its Sphinx `objects.inv`, accepts pages only from `docs.manim.community`, and stores a versioned cache under `MANIM_STUDIO_DATA_DIR/upstream_docs/`. Some inventory builds omit their version header; the loader then trusts the requested versioned docs path. A failed inventory request or an empty parsed crawl returns HTTP 502; individual page failures are logged and reflected in the partial counts.

Animation suggestions use the same local retrieval index, restricted to registered blocks in the `Animation` category; they do not call an LLM. Node explanations require the configured LLM provider. The request contains the selected component ID, current parameter values, and optional question; parameter names and values are checked against the registry before the request is sent. The provider receives the component definition and up to six retrieved evidence records. The response includes the explanation, parameter notes, caveats, and source citations.

When `OPENAI_API_KEY` and `MANIM_STUDIO_QDRANT_URL` are configured, search embeds the query and fuses Qdrant's dense ranking with BM25 using weighted reciprocal-rank fusion. Run `POST /api/ai/reindex` after changing the corpus to upsert new or changed vectors; content/model fingerprints let it skip unchanged records. Its response reports whether semantic retrieval is configured and how many vectors were updated. Search falls back to BM25 if the provider or Qdrant is unavailable. Each result labels its active mode as `hybrid` or `bm25`.

Graph generation returns HTTP 503 when the provider/model are unavailable, HTTP 422 when a proposed graph fails registry/compiler validation, and HTTP 200 with the merged graph, timeline, summary, and retrieved components on success. Configure `MANIM_STUDIO_LLM_PROVIDER=openai`, `OPENAI_API_KEY`, and `MANIM_STUDIO_LLM_MODEL` for OpenAI; `MANIM_STUDIO_LLM_PROVIDER=ollama` and `MANIM_STUDIO_LLM_MODEL` for a local Ollama server; or `MANIM_STUDIO_LLM_PROVIDER=codex` to use Codex CLI sign-in. The Codex CLI must be installed and authenticated under the API server's OS account. `MANIM_STUDIO_LLM_MODEL` is optional for Codex and defaults to the model selected by that CLI. Requests run with `codex exec --ephemeral --sandbox read-only` in an empty temporary working directory; the app does not read or copy `auth.json` tokens. The Ollama API URL defaults to `http://127.0.0.1:11434` and can be changed with `MANIM_STUDIO_OLLAMA_URL`. The user's prompt, existing graph/timeline metadata, component definitions, and retrieved evidence are sent to the configured provider; the browser never receives provider credentials.

Graph repair accepts the current graph, timeline, validation/compiler messages, and an optional prompt. It returns HTTP 503 when the provider is unavailable, HTTP 422 when the proposed full replacement graph still fails validation, and HTTP 200 with the repaired graph and summary when it compiles. The Code panel exposes this action for invalid graphs when graph generation is configured; applying a repair is recorded as one undoable graph change.

Node explanations also return HTTP 503 when no compatible LLM provider is configured and HTTP 422 for unknown or invalid node parameters. The Inspector shows the retrieved source citations alongside the generated explanation. The browser never receives the provider API key.
# Versioned scene and proposal endpoints

- `POST /api/graphs/ir` takes the regular graph, timeline, and scene payload with optional `projectId` and `sceneId`. It returns `m2m.ir.v1` and its SHA-256 digest. Invalid graphs return structured issues.
- `POST /api/ir/compile` accepts a scene IR exported by the API. It validates the document against the registry and produces the same Manim source as `/api/graphs/compile`.
- `POST /api/ai/proposals` takes a graph, timeline, scene, project and scene IDs, `mode` (`generate` or `repair`), and a prompt. Repairs include `issues` from compilation. The result contains a validated `m2m.patch.v1` proposal and a candidate scene for preview.
- `POST /api/graph-patches/apply` accepts the current editor scene, its identity, and the patch. It returns the validated new draft. A stale or different scene returns HTTP 409.
- `POST /api/projects/{projectId}/scenes/{sceneId}/revisions` takes `expectedUpdatedAt` from the saved project and `patch` from a reviewed proposal. It atomically updates the saved scene and records a revision. `GET` on the same path lists the latest 30 accepted revisions and their scene snapshots.

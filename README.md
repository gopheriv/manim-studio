# Manim Studio

Manim Studio is a mathematical animation workspace built around Manim Community Edition. It turns a typed node graph into deterministic Manim Python, then renders that generated scene in a bounded process.

## Quick start

You need [Node.js](https://nodejs.org) 22.12 or newer, [uv](https://docs.astral.sh/uv/getting-started/installation/) 0.11 or newer, which also brings Python, and FFmpeg. LaTeX is optional: without it, formulas are drawn by the built-in typesetter.

On Windows, install what is missing and open a new terminal afterwards:

```powershell
winget install OpenJS.NodeJS.LTS
winget install astral-sh.uv
winget install Gyan.FFmpeg
```

On macOS, run `brew install node uv ffmpeg cairo pango pkg-config`. On Debian or Ubuntu, install Node.js and uv from the links above, then run `sudo apt install ffmpeg build-essential python3-dev libcairo2-dev libpango1.0-dev pkg-config`.

Then start Manim Studio from this folder:

```
npm start
```

In a Windows PowerShell that blocks npm scripts, use `npm.cmd start`. The first start downloads ManimCE and the editor packages and takes a few minutes; later starts take a few seconds. When it says that Manim Studio is ready, open <http://localhost:5173>. Press Play to watch the first scene, then choose **Start the first lesson**: it takes you to a finished MP4 in three steps. `Ctrl+C` in the terminal stops everything. Your projects and videos stay in the `data` folder.

| If | Then |
| --- | --- |
| Port 5173 or 8000 is already in use | `npm start -- --port 5180 --api-port 8010` |
| A render says that FFmpeg is missing | Install FFmpeg, open a new terminal and start again |
| Formulas should look like LaTeX | Install MiKTeX or TeX Live with `dvisvgm`, then start again. An earlier choice under **File**, **Renderer and GPU settings** stays until you change it |
| A render stops with an error | The message above the preview names the block and what to change. **Open the full log** shows what Manim printed |
| A render is stopped because it took too long | Use the buttons in the message: preview quality, or only a part of the scene. The log is kept. On your own computer the limit is 15 minutes; `MANIM_STUDIO_RENDER_MAX_SECONDS` in `.env` changes it |
| A block is missing from the live picture | Some blocks can only be drawn by Manim. Select the block: its description says so and has a **Preview frame** link |
| The finished MP4 is not what you see now | You changed the scene after rendering. The notice under the preview says so; **Show the MP4** still opens the older video. Render again for a new one |
| Windows says that Python was not found, or opens the Store | You do not need to install Python: uv brings it. Start with `npm start`, not with `python` |
| Browser tests say that Chromium is missing | `npx playwright install chromium` |
| Browser tests say that Python lacks the API's packages | `uv sync --project services/api`, or set `MANIM_STUDIO_E2E_PYTHON` to the interpreter to use |
| Many backend tests fail with "needs LaTeX" | They test LaTeX itself. Install MiKTeX or TeX Live with `dvisvgm`, or run `npm run test:api:fast` |

To work on the code, see [Run for development](#run-for-development).

## Current implementation

- React + TypeScript + Vite editor with a React Flow canvas and **327 blocks (326 distinct operations)** for ManimCE 0.21.0. Browse by category or subcategory, search by teaching intent, and connect typed inputs for axes, equations, trackers, and quantities with units. Inspect parameters, edit the timeline, preview a frame, and export Python or MP4. The editor includes recoverable drafts, render history, local save/open, undo/redo, and a reusable graph library.
- The Examples picker opens 20 editable lessons, including a verified matrix inverse and cubic derivative, overlapping motion and color changes, matching equation terms, a moving secant, a grid shear, vector projection, a histogram, breadth-first traversal, a camera orbit, staggered reveals, a traced point, and a force diagram. The guided parabola lesson walks through an edit, preview, and MP4 export.
- Verification blocks check symbolic claims under explicit assumptions, exact matrix results with fractional entries, authored point placement, and constant-force relationships with typed SI inputs. The Code panel links findings and exact counterexamples to their blocks. Disproved claims block preview and export.
- Fast geometry previews evaluate supported shapes, transforms, fades, trackers, functions, and analytic motion at the timeline playhead. Select Fast geometry in the preview mode menu to scrub an approximate canvas preview. Effects that need Manim show a fallback message, and Preview frame captures the actual rendered scene.
- FastAPI + Pydantic API with SQLAlchemy project/render-job persistence, SQLite for local development, PostgreSQL migrations through Alembic, graph validation, deterministic IR-backed compilation, an attributed knowledge index, component retrieval, and render-job endpoints.
- **Create animation** (in the **Ask** panel) turns one prompt into a reviewed candidate. The model first plans a typed mathematical storyboard (MSIR) of beats, objects, timing and claims. Each beat is then built from registered blocks and compiled, with claims verified. A Manim-free *visual twin* checks framing, overlaps and empty frames before anything renders. A preview is rendered and inspected by sampled frame checks and GPT Vision, and targeted repairs fix what they find. You review and apply the result once, then render the final 1080p MP4. **Check layout** in the preview panel runs the twin on any scene. [ADR-016](docs/adr/016-ai-animation-pipeline.md)
- Optional OpenAI Responses API, Codex CLI, or local Ollama proposals use retrieved registry evidence. Review the proposed operations, preview the candidate, and explicitly apply or reject it. Applying to a saved scene can record a revision under History. Animation suggestions use local retrieval and only return registered animation blocks.
- Local ManimCE rendering uses an asynchronous in-process queue. Docker Compose switches to Celery/Redis and a separate non-root renderer container with no external network route. Both modes use per-job directories, a time limit that grows with the scene (at most 15 minutes on your own computer, 240 seconds on a shared queue unless configured), process cleanup, cancellation, retained logs, and MP4 signature verification.
- Project/job metadata is stored in SQLite locally or PostgreSQL in Compose. Generated source, logs, verified videos, and artifact manifests use per-job folders under the persistent data directory. Manifests record source and IR hashes, environment fingerprints, selected render settings, and output verification. Preview reuse checks these dependencies and the cached video's content hash.
- Retrieval combines BM25 with curated math/animation synonyms over attributed Manim documentation records, registry components, verified examples, validated fixes, and user-saved graph templates. Saved templates can be inserted into the active scene; their nodes and timeline are rekeyed and appended. When configured, OpenAI embeddings and Qdrant add dense retrieval with rank fusion; saved-template text is embedded only after explicit reindex. Graph generation, repair, and node explanations are disabled until an LLM provider and model are configured.
- GitHub Actions runs fast PR quality gates (`lint` with Ruff, ESLint, TypeScript, production build + DOMPurify check, runtime `npm audit`, Compose/Nginx validation, and Trivy lockfile/secret scan; `unit-fast` with Vitest, hardening tests, and PostgreSQL 18 Alembic round-trip) alongside full Manim/LaTeX/FFmpeg/Playwright smoke tests and Docker Compose render recovery.

See [developer workflow & onboarding](docs/DEVELOPMENT.md) for local setup, unified root scripts, and Windows-without-LaTeX workflows (including [Google Colab GPU/TeX offloading](docs/COLAB_GUIDE.md) and [`notebooks/`](notebooks/README.md)). See [catalog verification](docs/CATALOG_VERIFICATION.md) for the count by family, example proofs, and retrieval results. The [intelligence engine baseline](docs/INTELLIGENCE_ENGINE_BASELINE.md) records the versioned IR, proposal review, temporal scheduling, and source mapping. See [implementation status](docs/IMPLEMENTATION_PLAN.md), [architecture](docs/ARCHITECTURE.md), and [security notes](docs/SECURITY.md) for the rest of the system.

## Requirements

- Node.js 22.12 or newer. Vite 8 requires Node 20.19+ or 22.12+; see the [Vite guide](https://vite.dev/guide/).
- Python 3.12 or newer (containers and CI use 3.12; 3.14 is also tested locally) and [uv](https://docs.astral.sh/uv/) 0.11 or newer.
- FFmpeg with `ffprobe` for videos and still frames. ManimCE 0.21.0 is installed with the backend dependencies. On macOS and Linux it needs Cairo and Pango, as in the quick start.
- LaTeX and `dvisvgm` are optional. With them, formulas are typeset by LaTeX; without them, by the built-in typesetter. The full backend test suite needs them.
- Backend dependencies are declared in `services/api/pyproject.toml` and locked in `services/api/uv.lock`, including SQLAlchemy 2.1.8, Alembic 1.20.1, Celery 5.7.0, psycopg 3.3.6, and boto3 1.43.126. Compose pins PostgreSQL 18.6 and Redis 8.2.11; local development uses SQLite.
- Docker Compose is optional for local development. The Linux stack and render recovery were verified with Docker Engine 29.1.3 and Compose 2.40.3.

### What is tested, and where

| Setup | State |
| --- | --- |
| Windows 11, editor and renders on the same computer | Main development setup, tested with and without a graphics card |
| Linux, editor and renders on the same computer | Backend and browser tests run in CI |
| macOS | Should work with the packages above; nobody has tested it |
| Docker Compose | Checked in CI on Linux |
| Invite-only hosting | Beta: see the [hosted beta guide](docs/HOSTED_BETA.md) |
| Private Linux renderer | Beta: see [private renderer](docs/private-renderer.md) |
| Google Colab renderer | Experimental: the protocol is tested against a stand-in, not in a live Colab session |

The built-in typesetter covers school and early university notation. A formula that it cannot draw stops the render and is reported with its block, never left out; LaTeX draws the rest.

## Run for development

`npm start` is meant for using the app. To change the code, install the locked dependencies once and run the API and the editor in two terminals. Both reload when a file changes, and the commands are the same on every system:

```
uv sync --project services/api
npm install
npm run dev:api
```

```
npm run dev
```

Optional settings, such as an AI provider, go into a `.env` file made from `.env.example`. `npm start` reads it when it exists. For development, start the API with it like this:

```
uv run --project services/api uvicorn app.main:app --app-dir services/api --reload --port 8000 --env-file .env
```

Open <http://localhost:5173>. FastAPI OpenAPI docs are at <http://localhost:8000/docs>. Local development creates `data/manim_studio.db` automatically. Existing project JSON files under `data/projects/` are imported the first time they are read and remain in place.

The first visit opens an editable circle transformation example. Click a block in the Blocks panel to add it, or drag it onto the graph; with a block selected, the new one is wired to it. Edit its settings under Properties, and adjust animation start, duration, easing, and zoom in the Timeline tab. Drag either vertical divider to resize the side panel or the properties; focus a divider and use the arrow keys to adjust it by 8 pixels (Shift + arrow uses 24 pixels). Widths are saved in this browser. Select blocks and choose **Make block** to use them as one reusable block with the settings you pick, or use **Save graph for reuse** at the foot of the Blocks panel to save the selected blocks (or the whole graph if nothing is selected) as they are. Both appear under **Your blocks**, are found by the search there, and can be inserted into another scene. They are validated and indexed for local retrieval. The Physics category includes projectile, constant-acceleration, and ideal harmonic-oscillation paths; analytic physics motion stays linear to preserve physical time. The History tab reopens prior renders for the active project, including their logs and verified MP4 downloads. The playhead scrubs the rendered video preview. **Compile** shows generated source; **Render** runs ManimCE and places a verified MP4 in Scene preview. Save stores the project locally. Export and Import use versioned JSON envelopes that include project asset bytes; asset data is base64 encoded, so exports are larger than their source files.

## Tests and build checks

From the repository root, use the unified npm scripts (use `npm.cmd` in PowerShell if script execution policy restricts `.ps1`):

```powershell
npm run check          # lint:all, typecheck, test:web, test:deploy, build, dompurify:check
npm run test:api:fast  # fast TeX-free backend suite (22 unit/IR/hardening/deploy/ops suites; ~35s on Windows)
npm run test:api       # full backend suite (requires local LaTeX + dvisvgm)
npm run e2e:smoke      # Playwright real-render smoke suite
npm run e2e            # full Playwright suite
npm run catalog:release
```

On Windows machines without local LaTeX/`dvisvgm`, run `npm run test:api:fast` locally and use either Docker Compose, a [private Linux renderer](docs/private-renderer.md), or the [Google Colab guide](docs/COLAB_GUIDE.md) ([`notebooks/01_colab_remote_renderer.ipynb`](notebooks/01_colab_remote_renderer.ipynb) and [`notebooks/02_mathtex_catalog_test_runner.ipynb`](notebooks/02_mathtex_catalog_test_runner.ipynb)) for full MathTex renders and catalog verification. See [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) for the complete script table and developer workflow.

To change a backend dependency, edit `services/api/pyproject.toml` and run `uv lock`. If you need a plain requirements file for another tool, run `uv export --frozen --no-dev -o requirements.txt` from `services/api`.

`npm run catalog:release` (`python -m app.catalog.release`) fails if any block is missing editor presentation (an icon, a node-card summary, and a label, help text, group and control for every parameter). It reports the block count but does not require one. After changing a block, run `npm run docs:blocks` to regenerate [docs/BLOCKS.md](docs/BLOCKS.md).

The backend suite validates, compiles, and executes a fixture for every registry entry. It also tests timeline and scene behavior, project storage, retrieval, AI provider contracts, deploy invariants, and real render jobs. The Playwright suite starts the API and web app with temporary project data, authors and reopens lessons in Chromium, and checks still previews and downloaded MP4s with FFmpeg. GitHub Actions runs on pushes to `main`, release tags, pull requests, and manual dispatches (no scheduled triggers): `lint` (Ruff, ESLint, TypeScript, production build + DOMPurify check, `npm audit`, Compose/Nginx validation, and Trivy repo scan), `unit-fast` (Vitest, hardening/deploy tests, and PostgreSQL 18 Alembic upgrade/downgrade round-trip), `test` (full backend suite + Playwright smoke and AI/vision fixtures), `compose-render-recovery` (Linux Docker Compose build + Celery recovery), plus `e2e-full` and `image-scan` on pushes/tags/manual runs, and hosted release gates on release tags and manual dispatches. Tagged releases with fewer than 300 qualifying blocks are rejected.

Block shortcuts: `Shift+A` or `Ctrl/Cmd+K` add a block by name, `Shift+T` tidy the graph, `Shift+M` mute, `Shift+S` solo, `Delete` remove, `N` go to the next problem (`Shift+N` the one before). Playback: `Space` play or pause, arrow keys step one frame (ten with `Shift`), `I` and `O` set the loop. Views: `1` stage, `2` split, `3` graph.

Editor shortcuts: `Ctrl/Cmd+Z` undo, `Ctrl/Cmd+Shift+Z` or `Ctrl/Cmd+Y` redo, `Ctrl/Cmd+C` copy selected nodes, `Ctrl/Cmd+V` paste, `Ctrl/Cmd+D` duplicate, `Ctrl/Cmd+S` save, and `Ctrl/Cmd+Enter` compile. Text inputs keep their normal undo/copy/paste behavior.

## Docker Compose

With Docker Compose installed, run `docker compose up --build` and open <http://localhost:5173>. Compose starts PostgreSQL, Redis, Qdrant, the API, a Celery render worker, and the web front door. `Dockerfile.api` uses a multi-stage build so compilers and `-dev` headers never ship in the runtime image. The web image serves the production `npm run build` bundle from an unprivileged nginx (`deploy/nginx.conf` + `deploy/nginx-security-headers.conf`) that proxies `/api` to the API and blocks external access to `/metrics`; it does not run the Vite dev server. Optional overlays support local reload (`docker-compose.dev.yml`), internal Prometheus metrics scraping (`docker-compose.observability.yml`), invite-only hosted HTTPS (`docker-compose.hosted.yml`), and an isolated tailnet renderer (`docker-compose.renderer.yml`). The API port is published on `127.0.0.1:8000` only, for local debugging. Alembic migrations run before the API and worker start. Project/job metadata and artifacts use persistent volumes. The API can reach Qdrant and has outbound access for configured OpenAI calls. A local Ollama server can be reached through the configured host-gateway URL (disabled in hosted and renderer overlays). The renderer shares only the internal service network and has no external network route. API and worker containers run as non-root, drop Linux capabilities, enable `no-new-privileges`, use read-only container roots, and apply CPU, process, and memory limits.

On a Linux Docker daemon with Compose 2.24.4 or later, run `python3 services/api/scripts/verify_compose_rendering.py` to exercise render recovery. The script creates a disposable Compose project on a loopback port, restarts Redis with a queued render, interrupts a Celery prefork child, and verifies both downloaded MP4s. It removes that test project's containers and volumes on exit. The Linux CI job runs the same command.

## Configuration

For invite-only hosting with browser accounts and per-job containers, use the [hosted beta deployment guide](docs/HOSTED_BETA.md). For offloading renders to a second Linux machine or Google Colab, see [private renderer](docs/private-renderer.md) and the [Google Colab guide](docs/COLAB_GUIDE.md).

Copy `.env.example` to `.env` for local overrides. All backend settings are typed and validated in `services/api/app/config.py` (`StudioSettings`); `.env.example` lists every supported key (including database pool tuning, `MANIM_STUDIO_LOG_FORMAT`/`MANIM_STUDIO_LOG_LEVEL`, `MANIM_STUDIO_CORS_ORIGINS`, `MANIM_STUDIO_REDIS_RATE_LIMITS`, `MANIM_STUDIO_CELERY_MAX_TASKS_PER_CHILD`, hosted quotas, retention windows, and remote-renderer settings). Key variables:

- `MANIM_STUDIO_DATA_DIR` — project, render-job, logs, and local artifacts directory.
- `MANIM_STUDIO_ARTIFACT_STORE` — `local` (default) or `s3`. S3 mode uploads verified MP4 files and streams them from object storage through the API.
- `MANIM_STUDIO_S3_BUCKET`, `MANIM_STUDIO_S3_ENDPOINT_URL`, `MANIM_STUDIO_S3_REGION`, and `MANIM_STUDIO_S3_PREFIX` — S3 bucket and optional S3-compatible endpoint settings. Set `MANIM_STUDIO_S3_ADDRESSING_STYLE` to `path` for compatible services that need path-style bucket addressing.
- `MANIM_STUDIO_S3_ACCESS_KEY_ID`, `MANIM_STUDIO_S3_SECRET_ACCESS_KEY`, and `MANIM_STUDIO_S3_SESSION_TOKEN` — optional explicit credentials; otherwise boto3 uses its standard AWS credential chain. Keep credentials server-side. In Compose, the render worker must be able to reach the configured S3 endpoint; its default network is internal-only.
- `DATABASE_URL` — optional SQLAlchemy connection string. Defaults to SQLite under the data directory. In Compose the API and render worker connect as the restricted `manim_app` role with `MANIM_STUDIO_DB_APP_PASSWORD`; only the one-shot `migrate` service uses `POSTGRES_USER` and `POSTGRES_PASSWORD`.
- `MANIM_STUDIO_AUTO_CREATE_SCHEMA` — create SQLite tables from ORM metadata for local development (default `true`). PostgreSQL deployments set it to `false` and apply schema changes with Alembic before starting API and workers.
- `MANIM_STUDIO_RENDER_QUEUE` — `local` for the in-process development queue or `celery` for distributed worker dispatch.
- `MANIM_STUDIO_REDIS_URL` — Celery Redis broker URL. Compose supplies `redis://redis:6379/0`.
- `MANIM_STUDIO_RENDER_WORKERS` — concurrent local render subprocesses (default `1`).
- `MANIM_STUDIO_RENDER_TIMEOUT_SECONDS` — time limit of a render (default `240`). On your own computer it rises with the length of the scene up to `MANIM_STUDIO_RENDER_MAX_SECONDS` (default `900`).
- `MANIM_STUDIO_MAX_ASSET_BYTES` — maximum project asset upload size (default `104857600`, or 100 MiB).
- `MANIM_STUDIO_LLM_PROVIDER` and `MANIM_STUDIO_LLM_MODEL` — select `openai`, `codex`, or `ollama` for graph generation, graph repair, and node explanations. OpenAI needs `OPENAI_API_KEY`; the key stays server-side. Codex needs the Codex CLI installed and logged in under the same OS account as the API server; it reuses that CLI login without copying `auth.json` into the app. The model setting is optional for Codex and defaults to the CLI's selected model. Requests send the prompt, current graph parameters and timeline, validation messages when repairing, or the selected component and its parameter values when explaining; retrieved registry metadata and evidence may also be sent. OpenAI Responses use `store: false`. Codex CLI requests follow the active Codex account's data and billing terms, so use this provider only for a trusted local API that is not exposed to untrusted users.
- `MANIM_STUDIO_LLM_MODEL` defaults to `gpt-6.1-sol` for OpenAI. `GET /api/ai/model` (and every Create animation run) checks it against the API's model list. If the key cannot use it, the first available id in `MANIM_STUDIO_LLM_MODEL_FALLBACKS` (default `gpt-5.2,gpt-5.1,gpt-5`) is used instead. `MANIM_STUDIO_REASONING_EFFORT` (`high` by default; `off` disables it) is sent with each OpenAI call, and a model that rejects it is retried without it. `MANIM_STUDIO_REASONING_OUTPUT_TOKENS` (24000) reserves output for reasoning, and `MANIM_STUDIO_OPENAI_TIMEOUT_SECONDS` (300) bounds each call.
- Create animation runs use `MANIM_STUDIO_PIPELINE_REPAIR_ROUNDS` (2, at most 4 per stage) and `MANIM_STUDIO_PIPELINE_TIMEOUT_SECONDS` (1800) and run on `MANIM_STUDIO_PIPELINE_WORKERS` (2) background threads. Vision review in the pipeline uses `MANIM_STUDIO_VISION_MODEL` when set, otherwise the resolved OpenAI model. `MANIM_STUDIO_PIPELINE_VISION=off` stops sending preview frames.
- `MANIM_STUDIO_VISION_PROVIDER` and `MANIM_STUDIO_VISION_MODEL` enable optional review from **Visual checks** after an export. Choose `openai` or `ollama` and a model that supports multiple input images and structured output. OpenAI uses the server's `OPENAI_API_KEY`. Ollama uses `MANIM_STUDIO_OLLAMA_URL`. Leave the vision model empty to disable new requests. Clicking **Send frames for review** shares up to four decoded images, their sample and block context, and the optional objective with the configured provider.
- `MANIM_STUDIO_CODEX_CLI` and `MANIM_STUDIO_CODEX_TIMEOUT_SECONDS` — optional path to the Codex executable and its request timeout (default `300` seconds). Codex runs with ephemeral session files, a read-only sandbox, and an empty temporary working directory.
- `MANIM_STUDIO_PROPOSAL_OUTPUT_TOKENS` sets the shared output allowance for tracked OpenAI and Ollama generation and repair. It defaults to `60000` when reasoning effort is enabled and `4600` without reasoning. The run status reports charged allowance and provider token counts.
- `MANIM_STUDIO_PROPOSAL_COST_LIMIT_USD` enables a shared cost ceiling for tracked OpenAI Responses calls. Set both `MANIM_STUDIO_MODEL_INPUT_USD_PER_MILLION` and `MANIM_STUDIO_MODEL_OUTPUT_USD_PER_MILLION` to the rates for the configured model. The provider must support input-token counting. [Budget API](docs/API.md#versioned-scene-and-proposal-endpoints)
- `MANIM_STUDIO_CANDIDATE_RENDER_SECONDS` sets the time budget for a linked proposal render, including video verification and visual checks. It defaults to `240`. Worker recovery keeps the original deadline.
- `MANIM_STUDIO_OPENAI_BASE_URL` — optional OpenAI-compatible Responses API base URL (default `https://api.openai.com/v1`).
- `MANIM_STUDIO_OLLAMA_URL` — local Ollama server URL (default `http://127.0.0.1:11434` for local API development; Compose defaults to `http://host.docker.internal:11434`). Ollama uses its native `/api/chat` endpoint with JSON Schema output and needs no API key.
- `MANIM_STUDIO_OLLAMA_TIMEOUT_SECONDS` — Ollama request timeout in seconds (default `300` to allow time to load a local model).
- `MANIM_STUDIO_EMBEDDING_PROVIDER`, `MANIM_STUDIO_EMBEDDING_MODEL`, and `MANIM_STUDIO_EMBEDDING_DIMENSIONS` — optional semantic search configuration. The default model is `text-embedding-3-small` at 1,536 dimensions. Running `POST /api/ai/reindex` sends indexed docs, registry metadata, and example text to the embedding provider; each search sends its query text. Do not enable this if that data flow is not acceptable.
- `MANIM_STUDIO_QDRANT_URL`, `MANIM_STUDIO_QDRANT_API_KEY`, and `MANIM_STUDIO_QDRANT_COLLECTION` — Qdrant connection. Compose supplies `http://qdrant:6333`; local development can point to `http://127.0.0.1:6333`.

After configuring semantic retrieval, run `POST /api/ai/reindex` once to create the collection and upload corpus vectors. To refresh version-matched official ManimCE API pages as well, use **Refresh Manim docs** in the **Ask** panel or send `{"includeUpstream": true, "maxPages": 800}` to the same endpoint. This fetch is explicit; startup and bodyless reindex calls use the local cache and do not contact the docs site. The response reports vector and upstream page counts. Without both an OpenAI key and Qdrant URL, indexed search stays local and uses BM25. See [`docs/RAG_PIPELINE.md`](docs/RAG_PIPELINE.md) for loader limits and attribution details.

To run AI generation locally without an OpenAI account, install Ollama and pull a model with structured-output support (for example, `ollama pull llama3.1:8b`). Set `MANIM_STUDIO_LLM_PROVIDER=ollama` and `MANIM_STUDIO_LLM_MODEL=llama3.1:8b` in `.env`. Local API development uses Ollama on `127.0.0.1:11434`. With Compose, set `MANIM_STUDIO_OLLAMA_URL=http://host.docker.internal:11434` and make sure the Ollama server accepts connections from Docker; the API container has a host-gateway mapping.

The Vite dev server (`npm run dev`) reads `MANIM_STUDIO_API_TARGET` for its `/api` proxy; the production image uses nginx instead. Copy `.env.example` to `.env` for Vite and Docker Compose; add `--env-file .env` when launching Uvicorn to use the same file.

For a PostgreSQL installation outside Compose, set `MANIM_STUDIO_AUTO_CREATE_SCHEMA=false` and run `uv run python -m app.provision_database` from `services/api` with `DATABASE_URL` pointing at the schema owner and `MANIM_STUDIO_DB_APP_PASSWORD` set. It applies migrations, then creates or repairs a `manim_app` role that can read and write rows but cannot change the schema. Start the API with a `DATABASE_URL` for `manim_app`. The command is idempotent; run it on every deploy and after restoring a backup.

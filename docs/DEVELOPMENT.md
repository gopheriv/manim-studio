# Developer Workflow & Onboarding

This guide covers local setup, Windows-without-LaTeX workflows, unified root commands, Docker overlays, database migrations, and CI quality gates.

## Prerequisites

- **Node.js `22.22.2`** (see `.node-version`; minimum `>=22.12` for Vite 8)
- **Python `3.12+`** (see `.python-version`; CI and containers run `3.12`) and **[uv](https://docs.astral.sh/uv/)** `>=0.11`
- **FFmpeg** for video decoding/verification
- **LaTeX + `dvisvgm` + Fontconfig** (optional locally — required only for native `MathTex`/`Tex` renders; see [Windows without local LaTeX](#windows-without-local-latex))
- **Docker Engine + Compose v2** (optional — required for full PostgreSQL/Redis/Celery/Nginx stack verification)

## Quick Start

1. Copy the environment template (safe defaults for local SQLite + in-process rendering):

   ```bash
   cp -n .env.example .env
   ```

   On PowerShell:

   ```powershell
   if (-not (Test-Path .env)) { Copy-Item .env.example .env }
   ```

2. Install locked dependencies:

   ```bash
   uv sync --project services/api
   npm ci
   ```

3. Start the API and Vite editor in two terminals:

   ```bash
   npm run dev:api   # FastAPI + reload on http://127.0.0.1:8000
   npm run dev       # Vite editor on http://localhost:5173
   ```

## Root Scripts (`package.json`)

| Command | Purpose |
| --- | --- |
| `npm run dev` / `npm run dev:api` | Run Vite frontend / FastAPI backend with hot reload |
| `npm run lint:web` / `npm run lint:api` / `npm run lint:all` | ESLint (web) and Ruff (backend, `deploy/windows`, `.github/scripts`) |
| `npm run typecheck` | TypeScript strict check (`tsc -b`) |
| `npm run test:web` | Vitest frontend unit/component suite |
| `npm run test:api` | Full backend pytest suite (requires local LaTeX/`dvisvgm`) |
| `npm run test:api:fast` | Fast TeX-free backend suite (22 unit, IR, presentation, hardening, deploy, and ops suites; runs cleanly on Windows without LaTeX) |
| `npm run test:deploy` | Compose & Nginx security invariant tests (`services/api/tests/test_deploy_config.py`) |
| `npm run build` / `npm run dompurify:check` | Build production web bundle and assert every shipped DOMPurify copy matches `package.json` |
| `npm run compose:validate` | Validate `docker-compose.yml`, `dev`, and `observability` overlays with Compose |
| `npm run catalog:release` / `npm run docs:blocks` | Run catalog presentation release gate / regenerate `docs/BLOCKS.md` |
| `npm run check` | Full local verification gate (`lint:all`, `typecheck`, `test:web`, `test:deploy`, `build`, `dompurify:check`) |
| `npm run e2e:smoke` / `npm run e2e` | Playwright browser smoke or full E2E suite (auto-detects `services/api/.venv` Python) |

> **PowerShell note:** If Windows PowerShell execution policy blocks `npm.ps1`, invoke `npm.cmd` and `npx.cmd` instead.

## Windows Without Local LaTeX

ManimCE's `MathTex`, `Tex`, `Matrix`, and numbered axes require `latex` and `dvisvgm`, and preview caching requires `fontconfig`. On a Windows machine without MiKTeX/TeX Live installed, you have three clean paths:

1. **Fast local tests (no TeX required):** Run `npm run test:api:fast` and `npm run check` to verify API logic, compiler/IR, quotas, storage, frontend, and deploy invariants locally.
2. **Google Colab Linux + TeX Live (recommended when Docker isn't installed):** Follow [`docs/COLAB_GUIDE.md`](COLAB_GUIDE.md) and the notebooks in [`notebooks/`](../notebooks/README.md):
   - [`notebooks/01_colab_remote_renderer.ipynb`](../notebooks/01_colab_remote_renderer.ipynb) — connect your local Windows editor to an ephemeral Colab Linux + TeX Live remote renderer (`MANIM_STUDIO_RENDER_QUEUE=remote`).
   - [`notebooks/02_mathtex_catalog_test_runner.ipynb`](../notebooks/02_mathtex_catalog_test_runner.ipynb) — run the full MathTex + 327-block catalog suite on Colab.
   - [`notebooks/03_gpu_rag_and_llm_benchmark.ipynb`](../notebooks/03_gpu_rag_and_llm_benchmark.ipynb) — run GPU-backed LLM/VLM and RAG benchmarks.
3. **Docker Compose or Private Linux Renderer:** Run `docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build`, or connect an always-on Linux machine over Tailscale ([`docs/private-renderer.md`](private-renderer.md)).

## Docker Compose Overlays

| Overlay | Command | Purpose |
| --- | --- | --- |
| Base stack | `docker compose up --build` | PostgreSQL 18, Redis 8, Qdrant, Alembic `migrate`, API, Celery `render-worker`, unprivileged Nginx `web` |
| Development | `docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build` | Mounts `services/api/app` and `examples` read-only with `uvicorn --reload` |
| Observability | `docker compose -f docker-compose.yml -f docker-compose.observability.yml up -d` | Adds loopback-only Prometheus (`127.0.0.1:9090`) scraping internal `http://api:8000/metrics` with `deploy/observability/alerts.yml` |
| Hosted beta | `docker compose -f docker-compose.yml -f docker-compose.hosted.yml up -d` | Invite-only HTTPS stack with host sandbox broker, Redis rate limits, and quotas ([`docs/HOSTED_BETA.md`](HOSTED_BETA.md)) |
| Private renderer | `docker compose -f docker-compose.yml -f docker-compose.renderer.yml up -d` | Tailnet-bound render-only API + sandbox worker ([`docs/private-renderer.md`](private-renderer.md)) |

## Configuration & Database Migrations

- All backend environment variables are typed and validated in `services/api/app/config.py` (`StudioSettings`) and documented in `.env.example`.
- Never commit `.env`, `.env.*`, `renderer.env`, `renderer.token`, or TLS keys (`.gitignore` excludes them).
- To test Alembic migrations locally against PostgreSQL (mirrors CI `unit-fast`):

  ```bash
  cd services/api
  DATABASE_URL=postgresql+psycopg://manim:password@127.0.0.1:5432/manim_studio \
    MANIM_STUDIO_AUTO_CREATE_SCHEMA=false \
    uv run python -m alembic upgrade head
  ```

## CI Quality Gates (`.github/workflows/ci.yml`)

- **`lint` (every PR & push):** Ruff (`services/api`, `deploy/windows`, `.github/scripts`), ESLint, TypeScript, Vite production build + pinned DOMPurify verification, `npm audit --omit=dev --audit-level=high`, `docker compose config --quiet` across all overlays, `nginx -t` syntax verification, and Trivy repository lockfile & secret scan.
- **`unit-fast` (every PR & push):** Fast ~2-minute gate with Vitest, deploy/DB/hardening pytest suites, and an Alembic `upgrade head → downgrade base → provision_database` round-trip on PostgreSQL 18.
- **`test` (every PR & push):** Full ManimCE + TeX Live backend suite, production build, and Playwright browser smoke + AI/vision fixture tests.
- **`compose-render-recovery` (every PR & push):** Full Linux Docker Compose build, role privilege probe (`manim_app`), Nginx sign-in rate-limit check, Redis restart persistence, and worker crash recovery.
- **`e2e-full` & `image-scan` (pushes to `main`, tags, manual):** Complete Playwright suite and Trivy container vulnerability scans (failing on fixable `CRITICAL` findings).
- **`hosted-disposable-stack` & `hosted-release-gate` (tags & manual dispatch):** End-to-end hosted beta release verification (`x64` / `arm64`) and staging sign-off.

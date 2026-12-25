# Google Colab Guide for Manim Studio

This guide documents how to connect **Google Colab** (via `google-colab-cli`, `colab-mcp`, and the turnkey notebooks in [`notebooks/`](../notebooks/)) to **Manim Studio** on Windows, why Colab eliminates the heaviest local development bottlenecks, and how to match Manim Studio workloads to Colab CPUs, GPUs, and TPUs.

> **Experimental.** The remote render protocol is covered by automated tests with a stand-in renderer. The steps below have not been checked in a live Colab session for this release.

---

## 1. Why Use Google Colab with Manim Studio?

A standard Windows development workstation without Docker or a native TeX distribution hits four concrete bottlenecks in Manim Studio:

1. **Missing TeX & Fontconfig toolchain (`latex`, `pdflatex`, `dvisvgm`, `kpsewhich`, `fc-match`, `fc-conflist`)**:
   - Causes **83 MathTex/TeX-dependent backend tests** (out of 599 collected tests across 61 test files and 327 catalog fixtures) to fail locally.
   - Blocks rendering any scene using `MathTex`, `Tex`, `Matrix`, `BraceLabel`, `DecimalNumber`, `Integer`, `MathTable`, `BulletedList`, `Title`, `BarChart`, or numbered `NumberLine` (`services/api/app/render_identity.py`).
   - Missing `fc-match` / `fc-conflist` forces `RenderEnvironment.cacheable = False`, disabling native preview cache reuse on Windows.
2. **Remote renderer protocol implemented but awaiting a Linux host**:
   - Manim Studio already ships a hardened remote renderer protocol (`MANIM_STUDIO_ROLE=renderer` + `MANIM_STUDIO_RENDER_QUEUE=remote` in `services/api/app/remote_renderer.py` and `services/api/app/remote_rendering.py`) with idempotent submission, stage mirroring, cancellation forwarding, and SHA-256 + IR-digest manifest verification.
   - `validate_renderer_url()` restricts remote renderers to **Tailscale** (`100.64.0.0/10`, `fd7a:115c:a1e0::/48`, `https://<host>.<tailnet>.ts.net`) or **loopback tunnels** (`http://127.0.0.1:<port>`). An ephemeral Colab Linux VM tunneled over Tailscale or SSH satisfies this policy with zero security relaxation.
3. **CPU-only Cairo rendering and long CI feedback loops**:
   - `ManimCEEngine.render_command()` (`services/api/app/engine.py`) renders with `--renderer cairo` and `MANIM_STUDIO_RENDER_WORKERS=1`. Full GitHub Actions test runs (`ci.yml`) take 45–90 minutes (`test` + `e2e-full`).
   - Colab gives fast multi-core Linux VMs (plus T4/L4 GPUs for future OpenGL 3D & NVENC video encoding) for on-demand branch verification in minutes.
4. **Local GPU constraints for open-weight LLMs, VLMs, and Multilingual RAG**:
   - Evaluating `scripts/benchmark_generation.py`, `scripts/benchmark_lessons.py` (MSIR + visual twin + preview render + Vision review), and lifting Russian paraphrase retrieval recall above the offline BM25 baseline (**83.33% Recall@5** on `rag_russian_paraphrases.json`, see `docs/RAG_PIPELINE.md`) requires a CUDA GPU with 16–40 GB VRAM.

---

## 2. Local Windows Prerequisites & Installation (PowerShell 5.1)

Manim Studio development on Windows already uses `uv` (0.11+). Note that on restricted PowerShell ExecutionPolicy hosts, invoke `npm.cmd` / `npx.cmd` instead of `npm.ps1` / `npx.ps1`.

### Install `google-colab-cli`

Run in a regular PowerShell window (outside any restricted sandbox):

```powershell
uv tool install google-colab-cli
uv tool update-shell
```

Reopen PowerShell so `$env:USERPROFILE\.local\bin` is on `PATH`, then verify (`google-colab-cli 0.8.1` uses the `version` subcommand):

```powershell
colab version
```

*(Alternative without global install: `uvx --from google-colab-cli colab version`, or install into a dedicated workspace directory by setting `UV_TOOL_DIR`, `UV_TOOL_BIN_DIR`, and `UV_CACHE_DIR` before running `uv tool install google-colab-cli`.)*

### Authentication Options

`google-colab-cli` supports two authentication providers via `--auth`:

#### Option A — Built-in OAuth2 (Fastest; no `gcloud` required)

Default mode (`--auth oauth2`). Caches tokens securely in the Windows Credential Manager (OS keyring):

```powershell
# Opens browser OAuth2 consent once, then prints Colab compute-unit balance:
colab usage

# Verify cached non-interactive access:
colab sessions
```

#### Option B — Google Cloud Application Default Credentials (`--auth adc`)

Recommended for scripted, headless, and agent-driven workflows. Requires Google Cloud SDK (`gcloud`):

```powershell
# 1. Install Google Cloud CLI (reopen PowerShell afterward)
winget install Google.CloudSDK

# 2. Mint ADC credentials with the required colaboratory scope
gcloud auth application-default login --scopes=openid,https://www.googleapis.com/auth/cloud-platform,https://www.googleapis.com/auth/userinfo.email,https://www.googleapis.com/auth/colaboratory

# 3. Verify non-interactive ADC access to Colab
colab --auth adc usage
colab --auth adc sessions
```

ADC credentials are stored at `$env:APPDATA\gcloud\application_default_credentials.json`. **Never commit credential files or bearer tokens to git.**

### Connectivity Smoke Test (Non-Blocking After Login)

```powershell
colab --auth adc new -s m2m-smoke --gpu T4
colab --auth adc exec -s m2m-smoke -c "import torch; print(torch.cuda.get_device_name(0))"
colab --auth adc stop -s m2m-smoke
```

*(Omit `--auth adc` if you authenticated with Option A OAuth2.)*

### Optional: Configure `colab-mcp` (Interactive Browser-Bridged MCP Server)

For MCP clients that support `notifications/tools/list_changed` and local browser orchestration, add `googlecolab/colab-mcp` to your client's `mcpServers` config:

```json
{
  "mcpServers": {
    "colab-mcp": {
      "command": "uvx",
      "args": ["git+https://github.com/googlecolab/colab-mcp"],
      "timeout": 30000
    }
  }
}
```

---

## 3. Turnkey Workflows (`notebooks/`)

### Workflow 1: Ephemeral Colab Linux + TeX Live Remote Renderer

**Notebook:** [`notebooks/01_colab_remote_renderer.ipynb`](../notebooks/01_colab_remote_renderer.ipynb)

1. Open the notebook in Colab (or push via `colab exec -s m2m-render -f notebooks/01_colab_remote_renderer.ipynb`).
2. Keep `USE_DRIVE_CACHE = True` to cache `uv` wheels in Google Drive and cut warm restarts from ~3 min to <20 seconds.
3. Ensure **compiler parity**: `remote_renderer.py` compares `compilerVersion` (LF-normalized SHA-256 of `services/api/app/**/*.py`). Either check out the exact same git commit (`GIT_REF`) or upload a tarball of your local working tree (`SYNC_MODE = "upload_tarball"`), writing the archive to `$env:TEMP` so `tar` never archives itself inside the repo:
   ```powershell
   tar --exclude=.git --exclude=node_modules --exclude=.venv --exclude=data -czf "$env:TEMP\manim-studio-sync.tar.gz" .
   colab --auth adc new -s m2m-render
   colab --auth adc upload -s m2m-render "$env:TEMP\manim-studio-sync.tar.gz" /content/manim-studio-sync.tar.gz
   ```
4. The notebook installs the Manim/TeX/fontconfig apt packages inline (matching `.github/scripts/install-manim-system-deps.sh`), syncs locked Python dependencies, generates a 64-character bearer token (`/content/renderer.token`), launches `uvicorn app.main:app` with `MANIM_STUDIO_ROLE=renderer`, and runs a live `MathTex` preview-frame smoke test.
5. Download the token to Windows (creating the target folder if it does not exist yet):
   ```powershell
   New-Item -ItemType Directory -Force "$env:LOCALAPPDATA\Manim Studio Local" | Out-Null
   colab --auth adc download -s m2m-render /content/renderer.token "$env:LOCALAPPDATA\Manim Studio Local\renderer.token"
   ```
6. Connect over a **private tunnel** accepted by `validate_renderer_url()`:
   - **Direct Loopback SSH Tunnel via `colab ssh --proxy-mode` (zero Tailscale / zero jump host required; built into `google-colab-cli 0.8.1`)**: Forward remote port `8000` directly to Windows `127.0.0.1:18000` over Colab's authenticated WebSocket-SSH bridge using Windows OpenSSH:
     ```powershell
     ssh -N -L 127.0.0.1:18000:127.0.0.1:8000 -o "ProxyCommand=colab ssh --proxy-mode -s m2m-render" root@colab
     ```
     Then in another PowerShell window, point the Windows editor to loopback:
     ```powershell
     $env:MANIM_STUDIO_RENDER_QUEUE = "remote"
     $env:MANIM_STUDIO_RENDERER_URL = "http://127.0.0.1:18000"
     $env:MANIM_STUDIO_RENDERER_TOKEN_FILE = "$env:LOCALAPPDATA\Manim Studio Local\renderer.token"
     $env:MANIM_STUDIO_RENDERER_NAME = "colab-ssh-tunnel"
     ```
     *(If using a custom jump host instead, forward remote `127.0.0.1:8000` to local `127.0.0.1:18000` over SSH.)*
   - **Tailscale (tailnet-only)**: Store an **ephemeral, single-use** Tailscale auth key in Colab Secrets as `TAILSCALE_AUTHKEY` and run Cell 6a (`TAILSCALE_SERVE_MODE="http_8000"` runs `tailscale serve --bg --http=8000 http://127.0.0.1:8000` for `http://<tailscale-ip>:8000`; `"https_443"` serves `https://<hostname>.<tailnet>.ts.net` when Tailscale HTTPS certs are enabled), then set:
     ```powershell
     $env:MANIM_STUDIO_RENDER_QUEUE = "remote"
     $env:MANIM_STUDIO_RENDERER_URL = "http://100.x.y.z:8000"   # or https://manim-studio-colab.<your-tailnet>.ts.net for https_443
     $env:MANIM_STUDIO_RENDERER_TOKEN_FILE = "$env:LOCALAPPDATA\Manim Studio Local\renderer.token"
     $env:MANIM_STUDIO_RENDERER_NAME = "colab-renderer"
     ```
7. Start the local Windows API (`uv run --project services/api uvicorn app.main:app --app-dir services/api --port 8000`) and editor (`npm.cmd run dev`). The header will report **Renderer online** with full LaTeX support.

> **Security warning:** **Never** expose the Colab renderer over public or unauthenticated tunnels (`tailscale funnel`, `ngrok`, `cloudflared` Quick Tunnels, or public reverse proxies). Colab VMs run without a Docker daemon, so `01_colab_remote_renderer.ipynb` sets `MANIM_STUDIO_RENDER_SANDBOX=off` (unsandboxed Manim execution inside an ephemeral single-user dev VM), and `validate_renderer_url()` refuses public addresses by design. For multi-user or hosted rendering, keep `MANIM_STUDIO_RENDER_SANDBOX=required` on a Linux host with the container sandbox broker (see [`docs/private-renderer.md`](private-renderer.md) and [`docs/HOSTED_BETA.md`](HOSTED_BETA.md)).

---

### Workflow 2: Automated MathTex & 327-Block Catalog Test Runner

**Notebook:** [`notebooks/02_mathtex_catalog_test_runner.ipynb`](../notebooks/02_mathtex_catalog_test_runner.ipynb)

Executes the suites blocked on Windows without TeX Live:
- **Catalog & MathTex suite**: `test_compiler.py` (all 327 mobject/animation/control/value fixtures), `test_formula_tex.py`, `test_anchored_labels.py`, `test_axes_following.py`, `test_tangent_at_x.py`, `test_trustworthy_lessons.py`, `test_*_catalog.py`, `test_presentation.py`.
- **Render & Visual Integration suite**: `test_render_integration.py`, `test_render_cache.py`, `test_visual_assessment.py`.
- **Optional full 599-test backend suite**: set `M2M_TEST_PROFILE=full_backend`.
- **Quality gates**: `python -m app.catalog.release` and `ruff check .`.
- **Sample MathTex renders**: renders `algebra_parabola.json`, `algebra_match_equation_terms.json`, `calculus_riemann_rectangles.json`, and `typography_highlight_a_product_term.json` and verifies MP4 hashes, manifests, and `cacheable=True`.

Headless run from Windows:

```powershell
tar --exclude=.git --exclude=node_modules --exclude=.venv --exclude=data -czf "$env:TEMP\manim-studio-sync.tar.gz" .
colab --auth adc new -s m2m-ci
colab --auth adc upload -s m2m-ci "$env:TEMP\manim-studio-sync.tar.gz" /content/manim-studio-sync.tar.gz
colab --auth adc exec -s m2m-ci -f notebooks/02_mathtex_catalog_test_runner.ipynb
colab --auth adc download -s m2m-ci /content/manim-studio-test-artifacts.tar.gz .
colab --auth adc stop -s m2m-ci
```

---

### Workflow 3: GPU LLM/VLM & Multilingual RAG Benchmark Harness

**Notebook:** [`notebooks/03_gpu_rag_and_llm_benchmark.ipynb`](../notebooks/03_gpu_rag_and_llm_benchmark.ipynb)

Runs two GPU workloads against Manim Studio's real evaluation scripts and fixtures:

1. **Open-weight structured-output LLM & VLM benchmarks (Ollama or vLLM)**:
   - Serves `qwen2.5-coder` / `qwen2.5vl` (or any structured-output model) locally on Colab GPU via Ollama (`/api/chat` with JSON Schema) or vLLM (`MANIM_STUDIO_OPENAI_BASE_URL`).
   - Runs `services/api/scripts/benchmark_generation.py` in both `generate` (`generation_eval.json`) and `repair` (`repair_eval.json`, optionally with `--render`) modes.
   - Optionally runs `services/api/scripts/benchmark_lessons.py` (`lesson_eval.json`) for end-to-end MSIR storyboarding, lowering, visual twin, preview render, and VLM inspection.
2. **Multilingual RAG Embeddings & Cross-Encoder Reranking**:
   - Embeds all **1,205 built-in corpus records** (`builtin_index()`) on GPU with `BAAI/bge-m3` and reranks top-25 candidates with `BAAI/bge-reranker-v2-m3`.
   - Benchmarks **BM25 vs Dense vs Hybrid RRF vs Hybrid RRF + Reranker** across `rag_russian_paraphrases.json`, `rag_bilingual_eval.json`, `rag_lesson_queries.json`, and `rag_eval.json` (307 queries).
   - Optionally batch-upserts precomputed vectors into Qdrant using `QdrantVectorStore.upsert_records()` (`services/api/app/retrieval/vector_store.py`) with exact `uuid5` point IDs and `contentHash` metadata.

---

## 4. Hardware Sizing & GPU/TPU Roadmap for Manim Studio

Verified `google-colab-cli 0.8.1` accelerator flags: `--gpu` (`T4`, `L4`, `G4`, `H100`, `A100`), `--tpu` (`v5e1`, `v6e1`), and `--high-mem`.

| Workload | Best Colab Accelerator | Why | Status |
| --- | --- | --- | --- |
| Remote ManimCE Cairo + TeX rendering (`01`) | **CPU (High-RAM)** or **T4** | Cairo rasterization & TeX Live are CPU/RAM-bound; GPU not needed for 2D Cairo | Ready (`notebooks/01_*`) |
| MathTex + 327-block catalog CI (`02`) | **CPU (High-RAM)** | Fast multi-core Linux pytest + full TeX Live + Fontconfig | Ready (`notebooks/02_*`) |
| RAG embeddings + reranker eval (`03`) | **T4 (16 GB)** | `BAAI/bge-m3` + `bge-reranker-v2-m3` embed 1,205–3,200 records in seconds | Ready (`notebooks/03_*`) |
| Open-weight 7B–8B generation/repair (`03`) | **T4 (16 GB)** | Fits quantized 7B–8B models in Ollama/vLLM | Ready (`notebooks/03_*`) |
| 14B–32B LLM + VLM MSIR lesson eval (`03`) | **L4 (24 GB)** or **A100 (40/80 GB)** | Holds LLM + VLM concurrently with headroom for multi-beat MSIR JSON schemas | Ready (`notebooks/03_*`) |
| **Future:** 3D OpenGL backend + `h264_nvenc` batch rendering | **T4 / L4** | Accelerates the 24 3D blocks (`catalog/three_d_compiler.py`) via headless EGL/ModernGL + hardware video encoding for `examples/` & `video/` Remotion reels (keeping Cairo as deterministic 2D default) | Proposed P1 |
| **Future:** Large-corpus embedding sweeps & MSIR LoRA fine-tuning | **TPU (`v5e1` / `v6e1`)** or **A100** | High-throughput JAX/PyTorch batch encoding (up to 2,000 upstream Sphinx pages) or LoRA fine-tuning a compact storyboard/patch model on verified `examples/` + benchmark traces. *(Note: ManimCE, Cairo, and FFmpeg do **not** run on TPUs.)* | Proposed P2 |
| **Future:** Interactive `.ipynb` lesson export ("Open in Colab") | Free Colab CPU | Export any Manim Studio scene/example as a self-contained notebook with ManimCE 0.21.0 + TeX setup, `@param`/`ipywidgets` sliders, SymPy verification checks, and inline video playback | Proposed P2 |
| **Future:** Per-family memory & preview-seek profiler | **CPU High-RAM** | Calibrate the 2 GiB sandbox cap (`sandbox_transport.py`) across all 327 blocks using `benchmark_preview_seek.py` & `measure_export_preview.py` | Proposed P3 |

---

## 5. Operational Guardrails

- **Never expose unsandboxed Colab renderers publicly**: Do not run `tailscale funnel`, `ngrok`, `cloudflared` Quick Tunnels, or public proxies in front of `01_colab_remote_renderer.ipynb`. Keep renderer traffic strictly on your private Tailscale tailnet (with ephemeral single-use keys) or a loopback SSH tunnel.
- **Always tear down sessions when finished**: Run `colab --auth adc stop -s <session>` and monitor compute units with `colab --auth adc usage`.
- **Keep secrets out of git and notebook outputs**: Pass `MANIM_STUDIO_RENDERER_TOKEN`, `TAILSCALE_AUTHKEY`, and `MANIM_STUDIO_QDRANT_API_KEY` via Colab Secrets (`google.colab.userdata`) or runtime environment variables; never paste tokens into committed `.ipynb` cells.
- **Keep `compilerVersion` aligned**: Whenever you modify `services/api/app/**/*.py` locally, re-sync the archive or commit to the Colab renderer before sending remote render jobs from the Windows editor.

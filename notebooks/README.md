# Manim Studio Google Colab Notebooks

Turnkey nbformat v4.5 notebooks for offloading TeX/ManimCE rendering, full MathTex & catalog test runs, and GPU AI/RAG benchmarking from a Windows development host to Google Colab. They are experimental: they are not run in a live Colab session for each release.

The notebooks fetch the code at `GIT_REF`. For the remote renderer it must be the commit your editor runs (`git rev-parse HEAD`), or upload your working tree with `SYNC_MODE = "upload_tarball"`.

See [docs/COLAB_GUIDE.md](../docs/COLAB_GUIDE.md) for `google-colab-cli` installation, OAuth2 / Google ADC login, `colab-mcp` setup, and the full GPU/TPU architecture roadmap.

## Notebook Index

| Notebook | Purpose | Recommended Runtime | Typical Runtime | Outputs / Artifacts |
| --- | --- | --- | --- | --- |
| [`01_colab_remote_renderer.ipynb`](01_colab_remote_renderer.ipynb) | Runs `uvicorn app.main:app` with `MANIM_STUDIO_ROLE=renderer`, TeX Live, `dvisvgm`, Fontconfig, FFmpeg, and ManimCE `0.21.0`, with optional Drive cache and private Tailscale / loopback SSH tunnel wiring for the Windows editor | CPU (High-RAM) or **T4** | ~3 min cold / <20s warm (Drive cache) | Live `/api/renderer/identity`, `/api/renders`, `/api/graphs/preview-frame`, `/content/renderer.token` |
| [`02_mathtex_catalog_test_runner.ipynb`](02_mathtex_catalog_test_runner.ipynb) | Runs the 83 MathTex/TeX tests, all 327 catalog execution fixtures, `test_render_integration.py`, `app.catalog.release`, Ruff, and renders bundled MathTex lessons from `examples/` | CPU (High-RAM) or **T4** | ~6–12 min (targeted) / ~18 min (full 599 tests) | `/content/manim-studio-test-artifacts.tar.gz` (JUnit XML, logs, `summary.json`, sample MP4s & manifests) |
| [`03_gpu_rag_and_llm_benchmark.ipynb`](03_gpu_rag_and_llm_benchmark.ipynb) | Hosts open-weight LLMs & VLMs (Ollama or vLLM) for `benchmark_generation.py` & `benchmark_lessons.py`, and benchmarks GPU multilingual embeddings (`BAAI/bge-m3`) + cross-encoder reranking (`BAAI/bge-reranker-v2-m3`) against `rag_bilingual_eval.json` & `rag_russian_paraphrases.json`, with optional Qdrant batch upsert | **T4 (16 GB)** for 7B + RAG · **L4 (24 GB)** / **A100** for 14B–32B + MSIR lessons | ~5–25 min depending on enabled stages | `/content/benchmark-artifacts.tar.gz` (JSON benchmark reports, RAG comparison table, lesson evidence) |

## Quick Headless Execution (`google-colab-cli`)

Run from the repository root in PowerShell after installing and authenticating `google-colab-cli` (see [docs/COLAB_GUIDE.md](../docs/COLAB_GUIDE.md)):

```powershell
# Package local working tree outside the repo root (avoids self-archiving and untracked files)
tar --exclude=.git --exclude=node_modules --exclude=.venv --exclude=data -czf "$env:TEMP\manim-studio-sync.tar.gz" .

# Example: run the MathTex + 327-block catalog test suite on Colab
colab --auth adc new -s m2m-ci
colab --auth adc upload -s m2m-ci "$env:TEMP\manim-studio-sync.tar.gz" /content/manim-studio-sync.tar.gz
colab --auth adc exec -s m2m-ci -f notebooks/02_mathtex_catalog_test_runner.ipynb
colab --auth adc download -s m2m-ci /content/manim-studio-test-artifacts.tar.gz .
colab --auth adc stop -s m2m-ci
```

*(If using built-in OAuth2 keyring login instead of ADC, omit `--auth adc`. `google-colab-cli 0.8.1` supports `colab version`, `--gpu` (`T4`, `L4`, `G4`, `H100`, `A100`), `--tpu` (`v5e1`, `v6e1`), `--high-mem`, and direct OpenSSH loopback forwarding via `colab ssh --proxy-mode`.)*

## Validating Notebooks Locally

Verify that every notebook is valid nbformat v4.5 JSON and every Python code cell parses cleanly:

```powershell
uv run --project services/api python -c "import ast, json, pathlib; [ast.parse('\n'.join(l for l in ''.join(c['source']).splitlines() if not l.lstrip().startswith(('!', '%')))) for p in sorted(pathlib.Path('notebooks').glob('*.ipynb')) for c in json.loads(p.read_text(encoding='utf-8'))['cells'] if c['cell_type'] == 'code']; print('All notebooks valid')"
```

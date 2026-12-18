# Phase 1: render fingerprint and preview performance

Comparison base: the pre-phase source (commit `775a75b` for the touched backend files).
The Windows timings below are stage measurements, not end-to-end render or hosted latency.
Linux used a separate, synthetic resource-tree fixture.

| Workload | Before | After | Ratio |
| --- | ---: | ---: | ---: |
| Windows render environment capture, warm median (7 calls) | 990.573 ms | 72.219 ms | 13.72x |
| Windows first process capture (not cold disk) | 1347.104 ms | 1278.751 ms | 1.05x |
| Linux resource tree, 32 files / 8 MiB, paired warm median | 0.429 ms | 0.052 ms | 8.25x |
| Windows verified cache hit, 2.67 MB MP4, interleaved median | 6.414 ms | 4.752 ms | 1.35x |
| Windows preview extraction, 6 requests, final paired run with other checks active | 2875.305 ms | 428.344 ms | 6.71x |

The final frame benchmark matched decoded RGB pixels on every request. A hot
frame-cache sweep took 0.570 ms; the compared stage excludes artifact verification
and scene rendering. The earlier unpaired legacy run was 1023.87 ms. Avoid
comparing raw elapsed time across different machine loads.

## Repeat the measurements

Use the same pinned environment and fixtures on both revisions, with no other
benchmarks or builds running. Keep cold and warm samples separate. The first
unpaired observations are not the speedup comparison if a paired run is available.

- From the API directory, run `python -B scripts/benchmark_render_identity.py`
  on each revision (copy the runner to the baseline checkout if needed).
- See `scripts/benchmark_preview_cache.py --help` for the baseline API path and
  fixture or manifest arguments.
- Run `python scripts/benchmark_verified_preview_frames.py --repeats 3` from
  the API directory; it compares legacy FFmpeg with the native path and checks
  decoded pixel equality.

## Integrity and fallback rules

- Compiler fingerprint memoization is per process. Restart production workers
  after deploying code; use `--reload` or `MANIM_STUDIO_DEV_RELOAD=1` for live edits.
- Executable versions use the resolved resource identity and tool environment.
  Resource changes invalidate executable and directory caches. The POSIX cache
  revalidates nested files and directories, rather than just the top directory.
- A cache hit never trusts size or timestamps alone. For small videos on mutable
  storage, compare the current contents with a previously verified in-memory
  snapshot; otherwise retain streaming SHA-256. This saves repeated hash work,
  not full-file reads. Manifest checks and account-specific paths stay in place.
- The frame cache is bounded. Native decode uses a digest-matching byte snapshot
  for supported local previews outside required sandbox mode. Unsupported,
  large, changed, or unverified inputs, and required-sandbox requests, retain
  the existing FFmpeg route. Native decode is limited by media size/format,
  frame count, and time checks; it does not provide the same hard deadline
  as a subprocess.
- No frontend, full export, database, or later-phase speedup is claimed here.

## Phase gate results

- npm run check: passed (134 web tests, 3 deploy tests, production build, and DOMPurify 3.5.1 verification).
- npm run test:api:fast: passed (241 tests, 1 skipped).
- Focused Phase 1 regressions: 35 passed, 2 platform-specific skips. A separate Linux fixture verified nested resource invalidation.
- Browser smoke: 9/9 across two fixture-only runs (8 UI cases and the native parabola MP4 case, with verified temporary TeX on PATH). The MP4 was downloaded and decoded independently; manifest, idempotency, and history checks passed.
- Compose: the same three config --quiet commands passed with the official standalone Compose binary. The npm wrapper requires Docker on PATH, which this Windows PC does not have globally.
- Phase 2 was not started.

# Timeline playback benchmark

This measures a single editor interaction at default (1×) zoom: moving a mounted timeline's playhead through its full range. It builds the production React component and its real dock stylesheet twice, runs both in the same headless Chromium process, and checks that the ruler and representative track playheads reach their expected positions. A run does **not** measure video export, loading a project, dragging clips, GPU paint, FPS, or the whole workspace.

From the repository root, with the lockfile dependencies installed (`npm ci`), a Playwright Chromium install (`npx playwright install chromium`), Git and tar:

```sh
node scripts/performance/timeline.mjs 775a75b 120
node scripts/performance/timeline.mjs 775a75b lesson
```

To use an existing Chrome installation instead of downloading Chromium, set `$env:BENCH_BROWSER_CHANNEL='chrome'` in PowerShell (or `BENCH_BROWSER_CHANNEL=chrome` in a POSIX environment). The runner only uses local code, launches a temporary browser profile, and does not touch a running browser or Git checkout.

- **Dense fixture:** 120 animation clips, 120 target objects, one analytic path, plus one voiceover clip. The workload mixes Create, Fade In, Wait, and Move Along Path, with fixed data and callbacks; only the time and transport prop change. This is a deliberately large synthetic timeline, not the typical bundled lesson.
- **Bundled fixture:** the baseline commit's `examples/algebra_parabola.json`: nine graph nodes, five scheduled animation clips, no audio. It uses the file's timing, graph edges and node kinds in both variants. This is still a component measurement, not an end-to-end lesson export.
- **Comparison:** baseline editor sources and styles are extracted from the requested Git commit into a temporary directory. The candidate is the current working tree's editor. Both use identical installed dependencies, fixture code, browser, viewport (1440 × 900) and mounted timeline dimensions. Bundling and mounting are outside the timer.
- **Sampling:** five fresh pages per variant, running in alternating baseline/candidate order. Each page receives eight warm-up ticks, then 60 measured synchronous React updates. Each tick includes style/layout reads checking the playhead positions, not just scheduling a state update. The report gives all five per-tick means and their median; the speedup is the ratio of baseline median to candidate median.
- **Decision:** the dense case exits 1 below the 2× target. The bundled control exits 1 for a median more than 20% slower than baseline; its normal costs are small and noisier. Either workload fails for an incorrect displayed position or missing clips. Compare the same fixture on the same machine. A result for a dense timeline must not be used as a claim that all projects are twice as fast. Use both fixture commands for a more complete picture.

Useful iteration loop: run the baseline comparison, profile one hotspot, make a focused change, run the same fixture and then the bundled control, and run the web tests/typecheck before shipping. Avoid timing while other large jobs are running. Record the commit/ref, output bundle hashes, Chrome version, raw timings and workload with review notes.

## Full-workspace transport benchmark (Phase 2)

`workspace-playback.mjs` measures a different workload: normal, continuously playing transport in the real workspace. The production profiling build loads the bundled parabola lesson, full component registry, open Blocks drawer, React Flow, and Timeline dock. The Manim preview has no render job; the test uses offline API fixtures, not a renderer. It never opens a personal project or contacts an account. It needs the web and API dependencies installed (the latter to read the public component registry).

1. **Before editing**, run `node scripts/performance/workspace-playback.mjs` from the repository root and retain the printed temporary build directory (copy outside the temp folder if retaining long term).
2. **After editing**, pass that directory as the sole argument to the same command. The runner builds the new candidate and alternates five trials per variant in the same browser. Alternatively, use `--compare-only <baseline-dir> <candidate-dir>` to compare two already captured builds.
3. Both sides wait for startup autosave to settle. Per trial, ten real display frames warm up the transport, followed by 40 measured frames. React Profiler actualDuration is the sum of React render work, **not** paint, total frame time, hardware FPS or Manim export time. The report separates work per display frame and per tick of the transport's clock, plus component invocation counts and actual playhead vs wall-clock progress.
4. On paired runs the command exits nonzero if the median render work per display frame does not improve by **2×** from the pre-Phase-2 baseline, static panels render on time-only updates, a measured panel no longer exists, or live playback drifts outside the clock tolerance. The build IDs and complete five-trial samples are saved in the candidate directory's `result.json`.

## Repeat native renders (Phase 5)

Run the same script and Python environment against two trusted local checkouts. No backend service is
needed: the script starts the actual FastAPI app against a fresh disposable SQLite database and drives
the same native preview and render endpoints as the editor. It refuses configured external databases,
remote renderers and hosted/sandbox setups. These measurements are **local Cairo** results, not hosted
service, GPU, browser paint, editing or browser network timings.

From the repository root, with the API's development dependencies, Manim, FFmpeg and ffprobe on PATH:

```sh
python services/api/scripts/benchmark_repeat_render.py --repo /path/to/clean-baseline --output before.json
python services/api/scripts/benchmark_repeat_render.py --repo . --output after.json --compare before.json
```

The bundled "Stagger two reveals" example has a 2 s animation followed by a still hold. For each of four
requests the 320 × 180, 12 fps settings and animation stay fixed; the final hold is .50, .75, 1.00 or 1.25 s.
Each API path must see four different IR digests. Edit 0 is the first request for that path; the reported
speedup uses the median of edits 1–3, which are whole-artifact misses. The timer covers POST through PNG
delivery for preview, and POST through observation of completed status (polled every 50 ms) for export.
File download, checks and independent FFmpeg RGB decoding happen outside the timer; the harness adds no
simulated think time unless explicitly requested. All decoded frame pixels **and timestamps** are checked
against the baseline, not just frame count or one screenshot. The PNG shown on the canvas is separately
checked. Each manifest must match the downloaded MP4 SHA-256 and show successful independent production
verification. The harness never equates an MP4 byte difference between versions with a visual change.

Use `--mode preview` or `--mode render` in separate fresh runs to isolate a path. For warm-standby
tests, set `MANIM_STUDIO_WARM_RENDERER=1`; distinguish immediate repeats from `--wait-ready`,
which times a user deliberately waiting for standby **separately**. The report includes both values; do
not claim that waiting time disappeared. For native preview section tests, use `--saved-preview` on
both sides and set `MANIM_STUDIO_PREVIEW_SECTIONS=1` on the candidate, `0` on the control. This uses one locally owned saved
project and scene per disposable run. PR31's preview endpoint does not accept saved context; for this
one ablation use the same candidate with the feature disabled as control. Keep the independent worker option
the same in both runs. Inspect recorded events for actual cache hits or worker use rather than assuming a
feature was exercised. Use `--min-speedup 2` only on the target workload you intend to gate; failure
to meet a threshold is distinct from a parity failure.

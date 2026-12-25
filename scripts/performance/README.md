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

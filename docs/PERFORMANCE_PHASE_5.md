# Phase 5: warm Manim workers and incremental previews

## Recorded before implementation

Base: green PR #31, commit afc3d839b485395055b09818b028e5f33f63d67b.
Measurements used disposable Windows data, the bundled two-dot Cairo
fixture, 320×180 at 12 fps, a 2-second common animated prefix and edited
tails of 0.50, 0.75, 1.00, and 1.25 seconds. Each revision had a distinct
identity and forced a real native render, not a whole-artifact cache hit.

| Measurement | Baseline |
| --- | ---: |
| Fresh Python process (median of three) | 0.120 s |
| Fresh Python process plus Manim import (median of three) | 3.070 s |
| First preview | 4.258 s |
| Edited previews | 3.902, 3.783, 3.481 s; median 3.783 s |
| First export | 6.088 s |
| Edited exports | 5.705, 6.292, 6.697 s; median 6.292 s |

All eight outputs passed manifest verification. Independent FFmpeg decoding
matched preview/export frame hashes for each edit (30, 33, 36, 39 frames).
The same 24 animated prefix frames matched across all edits and were all
distinct. These are fixture timings, not an application-wide speed claim.
Preloading, per-render work and combined latency will be reported separately;
idle or background imports aren't counted as free work.

The standalone baseline called the current preview API without any added
section-scope fields. Comparisons will keep that original case for native
startup and use the same saved scene fixture for the section-cache case.

The initial eager preload took 5.424 s for edited previews and 7.959 s for
edited exports on immediate Windows repeats. With idle scheduling, the same
immediate workload measured 3.979 s and 6.387 s, respectively. The baseline
was 3.783 s / 6.292 s. All eight outputs still matched exactly. No import
started during the immediate sequence after the fix; the seven requests
after cold start took the existing native path.

## Paired Linux recheck after idle scheduling

Same checkout base, host, fixture, and four edits per path; medians use the
three changed requests. The readiness row excludes deliberate wait from
request time and shows it separately.

| Mode | Preview request | Export request | Separate ready wait (preview / export) |
| --- | ---: | ---: | ---: |
| Pre-Phase 5 | 1.077 s | 1.600 s | None |
| Immediate, warm only | 1.067 s | 1.555 s | None |
| Immediate, warm and sections | 1.218 s | 1.506 s | None |
| Standby ready, warm and sections | 0.380 s (2.83×) | 0.962 s (1.66×) | 2.148 s / 2.042 s |

The standby-ready path took 2.526 s / 3.056 s for the median when adding
deliberate wait to each observation. It helps when the time spent editing
already covers that wait; the immediate path never waits for standby.
Each edited cached preview reused one of two sections. Every output matched
the clean baseline's decoded frame pixels and timestamps, and each PNG and
output manifest verified. These numbers are not a 2× end-to-end export claim.

## Execution and invalidation

- Set MANIM_STUDIO_WARM_RENDERER=1 in the local editor environment to opt
  into a single standby. After native success, it waits until active
  preview and export operations (including verification) have finished
  and the renderer has been idle for 1.5 seconds. A new operation cancels
  a pending or unready standby without waiting. The standby supervisor
  needs an explicit admission before it starts Manim. A ready, compatible
  standby exits after its first job. The startup limit is 30 seconds and
  the idle limit 60 seconds. This shifts import work into idle time; it
  does not eliminate it. Existing native process-tree cancellation,
  per-job locking, render timeouts and the 64 MiB frame-queue budget
  remain in force.
- Hosted and account-owned exports, sandbox-required or private-renderer
  services, remote and Celery workers, OpenGL, dev reload, custom Manim
  configuration and unattested inputs use the existing cold path. A used
  worker is never retried through a second interpreter. Telemetry records
  warm readiness, mode and cold fallbacks. This does not require changing
  the production image or sandbox launcher.
- Incremental native preview sections are eligible only for a validated
  saved scene in the local editor and a narrow deterministic subset of
  compiler-produced Cairo code. Native export and its label capture are
  not section-cached. Set MANIM_STUDIO_PREVIEW_SECTIONS=1 to opt in without
  changing the regular verified whole-preview cache. Immediate repeats of
  a small scene paid more for staging and verification than they saved
  in raster work, so section reuse stays off by default until larger scene
  measurements show when it helps.
- The namespace includes owner, saved project and scene. Keys also cover
  the renderer, compiler/dependency fingerprint, render profile, every
  setup statement and the complete preceding operation prefix. The cache
  stores at most 192 immutable entries / 32 MiB per manager, with 4 MiB per
  clip and 16 MiB per attempt. It is process-local; restart simply misses.
- A hit is staged privately for the attempt and checked before use. The
  scene still simulates its animations. The renderer omits only the
  rasterization and encoding of the matching play. The whole MP4 is
  still decoded and verified before it is served and recorded in a
  fresh manifest. Unknown code, changed fingerprints, changed earlier
  animation state or invalid bytes cannot create a hit. If verified
  dependencies change during a reused attempt, no speculative result is
  published or served: the request reports the failure instead of
  silently starting a second full-timeout render.

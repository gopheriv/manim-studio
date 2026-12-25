# Phase 2: frontend performance

The release artifacts used as the baseline are the production web build from
the end of Phase 1. The playback baseline was an immutable, instrumented
production build of that same checkout. These results are local workload
measurements, not a guarantee of 60 fps on all devices.

| Windows workload | Before | After |
| --- | ---: | ---: |
| Full workspace React rendering per display frame, five paired Chrome trials | 6.8075 ms | 0.3475 ms |
| Workspace-root renders over 40 display frames at steady state | 40 | 0 |
| Code viewer .js/.css assets, independently gzip-compressed | 801795 B | 2836 B |
| Entire emitted JS/CSS distribution (gzip per file) | 1063064 B | 265258 B |
| Warm list of 24 local drafts (872 KiB of project data) | 7.894 ms | 0.142 ms |
| Full project reads and JSON parses per warm draft list | 24 | 0 |
| 24 layout-only edits, 200-node, 70-event fixed microbenchmark | 200.72 ms | 19.74 ms |
| Expensive identity calculations during the layout fixture | 96 | 4 |

Draft and layout timings are measurements of fixed microbenchmarks under
concurrent CPU activity. Cold migration intentionally validates legacy
payloads once (13.91 ms before, 14.46 ms after in the 24-draft fixture);
the warm result is not a cold page-load speedup. A second run measured 11.385 to 0.092 ms warm and 6.93 to 14.95 ms cold, with the same operation counts. A draft is always validated
when reopened. Metadata is account-scoped, non-authoritative and recoverable;
missing, stale or quota-constrained sidecars cannot destroy the full draft.

Playback used a real bundled lesson and 327 registry entries in Chrome 159.
The recorded root/header/library/dock render counts exclude initial setup.
The old implementation fed delayed React time back into the clock; the new
playhead advanced with wall time. The measured duration includes React
rendering work, not video encoding, GPU paint or guaranteed frame rate.

Canvas layout stays in save/dirty and AI proposal identity. Only the display
position on a graph node is excluded from the source/render revision.
Semantic parameters still invalidate outputs. Saved historical outputs need
an exact legacy identity match before being treated as current; the original
manifest revision remains the value used to verify visual repair.

The code viewer renders syntax as escaped React text, with numbered lines,
source-line jumps and native selection/copy. Monaco, its Python grammar asset,
and its worker are no longer shipped. The release verifier retains the pinned
DOMPurify policy and tests rejection of stale or unauthorized vendored copies.

Reproduce:
- `node scripts/performance/workspace-playback.mjs <baseline-build-directory>`
- `node scripts/performance/bundle.mjs <before-assets> <after-assets>`
- Run node scripts/performance/editor-state.mjs 775a75b for the valid-draft baseline and node scripts/performance/editor-state.mjs for the current working tree.

No Phase 3 work, commits, pushes or PR updates were made in this phase.

## Phase gate results

- npm run check passed on the final revision (154 web tests, 13 deploy/policy tests, production build, and sanitizer-policy verification).
- npm run test:api:fast passed (241 tests, 1 skipped); the final callback-ref fix was confined to the web preview component.
- All 9 official browser smoke cases passed again on the exact final revision, with fixture-only AI and temporary TeX on PATH. This includes actual native MP4 export, file download, FFmpeg decode, artifact manifest, and retry idempotency.
- All 8 targeted browser contracts passed, including playback through an already displayed still, seeking both ways, source-line jump and keyboard copy, long source, legacy draft/account isolation, layout-only drag, and legacy render freshness.
- All three exact Compose configurations passed using the verified standalone executable; the standard Docker CLI is not installed globally.

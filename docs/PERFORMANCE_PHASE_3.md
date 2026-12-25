# Phase 3: real-time preview evaluation and render updates

## Before changes

Measurements taken on the Phase 2 worktree on Windows. These are distinct
fixtures; their timings are not added or treated as an application-wide gain.

| Fixture | Baseline |
| --- | ---: |
| Built-in reactive orbital trace, 24 frames over the evaluation API, median of seven runs | 471.943 ms |
| Same fixture, direct route | 434.850 ms |
| Scene lowerings / underlying expression parses / trace-center evaluations | 24 / 7,185 / 2,347 |
| Chrome 159, parabola, 1.60 s playback at fixed 40 ms fixture latency (initial trial) | 27 per-frame POSTs; last evaluated scene at 1.50 s |
| Active render in Chrome, 4.5 s | 5 polling GETs; zero streams |
| Unchanged running job via real API and isolated SQLite, t=0 through t=9 s | 11 GETs / 11 render SELECTs / 5,544 body bytes |
| Same status GET, median in-process TestClient | 27.481 ms (not network latency) |

The full-geometry orbit baseline response digest was
`f596d0dd514b0101c9483cd48baae4c0ac55424e151ff98480e982525dcf1656`.
The baseline `npm run check` passed (154 web tests, 13 deploy/policy tests,
production build and exact DOMPurify pin); `npm run test:api:fast` passed
(241 passed, 1 skipped). All three Compose configurations validated using
the verified standalone Compose v5.6.0 executable.

## Stage evaluation results

| Same 24-frame orbit fixture | Before | After |
| --- | ---: | ---: |
| HTTP and JSON decode, median of seven runs | 471.943 ms | 78.658 ms (6.00× faster, three batches) |
| HTTP single-frame path, median of seven runs | 471.943 ms | 200.889 ms (2.35× faster, 24 requests) |
| Direct route work | 434.850 ms | 67.844 ms |
| Graph validation and lowering | 24 | 1 |
| Actual expression parses, cleared cache for each trial | 7,185 | 6 |
| Trace-center evaluations | 2,347 | 1,335 |

The full serialized output digest was unchanged. An independent fixture
compared 120 full responses across eight scenes or variants with the
unmodified single-frame API; all matched exactly, including warnings,
irDigest, frame sizes, trace geometry and timing. Cases included seeks in
both directions, duplicates, event boundaries and parameter/timeline edits.

The API accepts one to eight finite times per batch and returns frames in
request order. It retains up to 16 process-local IR entries, scoped by
account and a digest of graph, timeline and scene inputs. Source and canonical
IR larger than 256 KiB bypass retention. Canvas position is not a lowering
input. Explicit timeline IDs remain significant; generated parser IDs are
not hashed. Validation errors are not cached. The evaluator privately copies
lowered IR and stores at most 2,048 exact trace centers per entry. Backward
time resets history; a changed digest or changed base geometry prevents
reuse. The parse cache holds up to 256 expression/variable pairs and does
not retain source longer than 1,024 characters.

Reproduce from `services/api`:
`./.venv/Scripts/python.exe scripts/benchmark_stage_evaluation.py --trials 7`.
Pass `--api-root PATH` for a retained pre-Phase-3 API tree with its environment.

## Browser read-ahead and live render status

| Paired benchmark | Before | After |
| --- | ---: | ---: |
| Chrome preview POSTs during 1.6 s, median of three runs | 18 single | 7 batch (2.57× fewer) |
| Chrome active-job status over 4.5 s, each run | 5 polling GETs | 1 SSE connection; 0 polling GETs |
| Commit to HTTP receipt, same process, median of five transitions | 541.42 ms | 57.88 ms (9.35× faster) |
| Commit to HTTP receipt, separate worker with shared volume | 541.42 ms | 170.98 ms (3.17× faster) |
| Idle job, nine seconds: HTTP requests / render SELECTs / body bytes | 11 / 11 / 5,544 | 1 / 4 / 526 |

The Chrome benchmark used the production editor and a deterministic
40 ms geometry fixture. It measures requests, not FPS or Manim rendering.
The status latency benchmark used a real loopback API and measures HTTP
receipt, not browser paint. An external database writer that bypassed
notifications was observed in 2,516 ms; reconciliation is a correctness
fallback, not a latency gain.

Playback requests up to eight adjacent frames and retains up to 16. Exact
paused scrubs still use the single-frame API. Seek or scope changes discard
obsolete in-flight responses; the client never paints future frames.
Unsupported or oversized batch requests fall back only for the same
scope; authorization, validation and cancellation aren't bypassed.

The browser opens at most two same-origin streams, prioritizing the selected
job. It switches to ordinary 900-ms polling on a disconnect, invalid stream
or missing initial status after 3.5 s; overflow jobs also poll. Each stream
revalidates hosted session ownership and reads the existing owner-scoped
job row. Log reads are bounded to 8 KiB at a time; the client retains only
the last 32,768 characters. Status remains authoritative in the database.
Same-process commits send wakeups. On shared-volume deployments a single
bounded table stores only opaque wake tokens; the server checks a slot
every 200 ms while streaming. Collisions or a bad/missing hint never
supply data and never replace the owner-scoped row check. Durable reads
also cover updates that do not signal, as well as logs written independently. Reconnect sends the latest snapshot, not a durable replay; fast transitions can coalesce, and the full saved log remains available.

Reproduce: run `node scripts/performance/stage-status.mjs <dist-dir>` on
each retained production build. From `services/api`, run
`./.venv/Scripts/python.exe scripts/benchmark_render_events.py`.

## Final verification

- `npm run check`: 165 web tests, 13 deploy/policy tests, lint, TypeScript,
  and the production build passed; the exact DOMPurify pin is retained.
- `npm run test:api:fast`: 255 passed, one skipped. The new stage evaluator and
  render-event regression files are included in the fast suite.
- `npm run e2e:smoke`: all nine passed on the final implementation with the
  original timeouts (2.3 minutes), including the real parabola MP4 export,
  an independent FFmpeg decode, provenance manifest and idempotent retry.
  The final suite was run by itself after a concurrent run exceeded an
  existing native preview assertion by about one second.
- Three focused browser scenarios passed: a held batch could not overwrite
  a newer seek and scene edit, a real streaming job completed without status
  GETs, and polling recovered from a forced disconnect and completed a real
  verified render. A separate real-socket hosted check verified owner scope,
  session revocation, two-process notifications and reconciliation without a hint.
- All three Compose configurations passed with standalone Compose v5.6.0
  (Docker CLI not installed). No Phase 4 changes, commits, pushes or PR updates.

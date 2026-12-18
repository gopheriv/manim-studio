# Phase 4: lean database reads and event-driven recovery

Measurements used disposable Windows SQLite databases on the Phase 3
working tree. These independent fixtures are not summed or reported as
whole-application speedups. No user data was migrated.

## Before changes

| Fixture | Baseline |
| --- | ---: |
| Real project list API, 24 four-scene projects, median of nine | 52.406 ms, 350,799 bytes, 24 documents loaded, one SELECT |
| Storage usage, same fixture | 14.042 ms, 24 documents decoded, two SELECTs |
| Real render history API, 180 jobs, each with 64 KiB of manifest evidence, median of seven | 79.525 ms, 122,871 response bytes, 11,868,400 JSON-column bytes transferred to Python, two SELECTs |
| Equal-work history fixture, 50 jobs | 36.915 ms, 34,093 response bytes, 3,296,748 JSON-column bytes transferred to Python, two SELECTs |
| Sequential SQLite reads, 224 sessions | 224 physical connections and 224 WAL-mode statements; 154.436 ms median per 32 reads |
| Idle recovery, 3.25 seconds | Four sweeps, 12 SQL SELECTs excluding connection pre-ping |
| Durable enqueue whose direct dispatch was suppressed | 844.959 ms to recovery in the baseline observation |

Separate SQLite fetch plans (3,200 projects, 12,000 renders, 32 owners):
a one-owner listing took 1,415 VM instructions and required a temporary
sort. A one-owner queued count took 1,894 instructions. The queued recovery
lookup took 1,572 instructions and the running scan took 862; both used
temporary sorts.

## Paired results

| Same fixture | Before | After |
| --- | ---: | ---: |
| Project list latency: 24 projects, four scenes each | 67.379 ms | 9.839 ms (6.85×) |
| Project list response bytes | 350,799 | 2,751 |
| Storage-usage latency: same 24 projects | 9.871 ms | 2.030 ms (4.86×) |
| Render history latency: 180 stored jobs, first page after change | 79.525 ms | 17.505 ms (4.54×) |
| Render history latency: equal-work 50-job fixture | 36.915 ms | 18.629 ms (1.98×) |
| Complete render metadata crossing DBAPI: equal-work 50 jobs | 3,296,748 bytes | 0 bytes |
| Complete render metadata crossing DBAPI: 180-job dataset | 11,868,400 bytes | 0 bytes |
| SQLite, median of seven batches of 32 read sessions | 154.436 ms | 8.251 ms (18.7×) |
| New SQLite physical connections / WAL statements during 224 warm reads | 224 / 224 | 0 / 0 |
| Idle recovery, 3.25 seconds, SQL reads excluding connection pre-ping | 12 | 3 (startup reads only) |
| Commit to recovery when the primary dispatch was deliberately suppressed | 844.959 ms | 4.760 ms |

Final project and quota timings use nine alternating warm trials per mode on the original fixture. The initial pre-edit timings remain in the baseline table. The picker and quota improvements do not require fetching the document.
The history comparison on 180 jobs is deliberately a first-page measurement; the 50-job comparison is equal work. The first 50 returned objects matched
exactly in both fixtures. The database still evaluates its JSON field
expressions; the app does not receive or deserialize complete metadata
blobs. Project summaries and storage totals read metadata columns instead
of the full project document. The simple WAL comparison excludes the one
initial configuration for the new pool.

For the indexed SQLite statement fixtures, one-owner project listing dropped
from 1,415 to 714 VM instructions, owner queued count from 1,894 to 27,
queued recovery LIMIT 1 from 1,575 to 39, and running recovery from 865 to
533. Three temporary sorts were eliminated. These are query-plan work
counts, not application wall time.

## Compatibility and invalidation

- The original full-project list and detail representations are still
  available. The editor can request only the summary and fetch the selected
  project document when it is needed. The summary includes ID, name, update
  time and scene count, with account visibility unchanged.
- Project writes maintain both the scene count and the BIGINT asset-byte
  total inside the same transaction. Upgrade backfills from stored documents,
  including the older single-scene format and null asset sizes. Tests check
  both numerical integrity and preservation of original document data.
- Render history returns a list of at most 50 by default (maximum 100).
  Its opaque continuation cursor uses descending creation time with an ID tie-break
  as implemented in the repository: clients should treat it as opaque and
  follow X-Next-Cursor. A removed boundary job must not strand later pages.
- Recovery still scans on startup and periodically reconciles durable work
  every 15 seconds even without a local wake. A successful commit or a newly
  available worker can trigger earlier recovery; observed wake latency is
  not an upper bound for an unrelated process lacking a wake signal.
- File SQLite uses bounded pooling. WAL is established once per engine;
  each connection still applies its own foreign-key and timeout settings.
  Memory databases preserve their existing test lifetime.

Reproduce from services/api with the existing virtual environment and
scripts/benchmark_project_lists.py, scripts/benchmark_render_history.py,
scripts/benchmark_recovery_db.py, and scripts/benchmark_phase4_indexes.py.
Only disposable data is used by these harnesses.

### Deep pages and PostgreSQL

The bound SQLite cursor moved from scanning a project prefix to seeking
on the indexed (created_at, id) pair. At a deep position in a 60,000-job
fixture with timestamp ties, both queries returned the same 51 rows.
The SQLAlchemy projection median was 44.470 ms with the original OR
boundary and 0.914 ms with the tuple seek (16 alternating warm trials).
This is not browser or HTTP latency. Reproduce with
scripts/benchmark_history_cursor.py from services/api.

In disposable PostgreSQL 18.6 the oldest-queued lookup reduced shared
buffer accesses from 121 to 3; the queued account count from 8 to 3.
A tied-timestamp deep page returned the same 51 IDs and used 12 buffers
with the tuple seek versus 791 with the OR boundary. PostgreSQL still
preferred old indexes for the unbounded owner list and full running-job
scan on that fixture. No universal planner change is claimed.

The production migration backfills in the database within one revision;
it is not an online chunked rollout. Before applying it to a live
database, back up, stop old writers, and budget a window for the
backfill and index locks. No live migration was run here.

## Final verification

- Full check: 165 web tests, 13 deployment/policy tests, lint, TypeScript
  and the production build passed. The DOMPurify pin remains enforced.
- Fast API suite: 284 passed, 3 skipped. Additional Phase 1 cache and
  preview checks: 35 passed, 2 skipped. Platform-specific fork and
  optional PostgreSQL cases were also checked separately where supported.
- Real disposable PostgreSQL 18.6 and SQLite: ten focused migration tests
  passed. The PostgreSQL check preserved populated rows through upgrade,
  downgrade and re-upgrade, rolled back malformed input, and kept storage
  totals exact above 4 GiB.
- Browser: 9/9 official smoke and 6/6 targeted Phase 3–4 cases passed
  with original timeouts. These covered native MP4 export, independent
  FFmpeg decode, idempotent retry, dropped-stream polling, preservation
  of dirty edits after a failed switch, lazy project selection, history
  pagination and reopening an older verified MP4. On Windows the AI
  repair fixture explicitly closes its temporary SQLite pool before
  removing the temporary directory.
- All three Compose configurations passed with standalone Compose 5.6.0.
  No live database was migrated and no deployment was performed.

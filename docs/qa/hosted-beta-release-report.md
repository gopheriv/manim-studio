# Hosted beta release report (invite-only Linux pilot)

Date: 2026-12-04, refreshed 2026-12-08. Audit baseline: `0f295129`. Release candidate: `main` at `4955214`
(PRs #10–#25). Implementation and integration: this report's author. Independent verification and recovery evidence: the
release-checks agent; its raw evidence is in
[`hosted-beta-release-evidence-2026-12-04.md`](hosted-beta-release-evidence-2026-12-04.md) and `docs/qa/evidence/`.

## Decision

**NO-GO for inviting external creators until private staging passes its acceptance checklist. The code is GO.**

1. **Staging is not deployed** (BLOCKED, external): no always-on Linux host exists yet, so the release gate's
   final-address run (`check_hosted_release.py config --final`, the hosted specs and the evidence `--final` requires)
   has not run. The ingress is designed (Tailscale HTTPS, #23) and the steps are in
   [`staging-acceptance.md`](staging-acceptance.md). Every check below ran on disposable Linux stacks in GitHub Actions.
2. **`worker_restart_retry`: resolved.** After a hard
   worker-container kill, attempt 2 rendered every frame and was then OOM-killed at the sandbox's 2 GiB limit. This
   failed in 3 of 3 hosted runs since `d9e57c2` (47365415680, 47366250461, 47375797112). The last of those already had
   the busy-slot wait from `9ada357`, so a busy broker was not the cause. `605131f` named the OOM kill on 47382030188.
   The cause is D-20: ManimCE 0.21 queued every 1080p frame for its encoder. With the queue bounded, hosted runs
   47389857783 (`f547265`), 47393293475 (`682c9df`) and the arm64 run 47486819768 passed; the retry peaks below
   600 MiB and publishes one MP4. The hosted run on the candidate itself, `4955214` (48000501743), passed too.

When staging passes, invite 5–10 creators with live AI disabled and public signup off. Opening public signup needs the
additional evidence in [Before public signup](#before-public-signup).

## Candidate identity

| Item | Value |
| --- | --- |
| Commit | `main` `4955214` |
| API image | `sha256:457ea2dfa8819ef7263a6096c5defbb1c2e20de04b56865545995c0d0e805da2` (scan 47499436153; images are rebuilt per commit, so staging must record the IDs of the images it runs) |
| Web image | `sha256:d1c5cdd62510231f7b2c6f138c142d7bb4690d47e85bdc3bc4a2ab8fcf648d17` (same run) |
| Python / npm runtime lock | unchanged since PR #10 (pins below), plus dev-tool bumps in `b739df1` |

## Missions

| # | Mission | Status | Evidence |
| --- | --- | --- | --- |
| 1 | Baseline and findings register | PASS | Register below; CI history on `main`; second agent's register (D1–D5, A1–A5, C1–C6, G1–G7) merged in |
| 2 | Dependency advisories | PASS | Runtime npm audit 0, runtime and dev pip-audit 0, npm audit (all deps) 0 after `b739df1`; Trivy on both images: 0 fixable critical on every scan, last on `4955214` (47499436153); on `902da2b` the API image had 13 critical, all `fix_deferred` upstream (A-05), and the web image 0 high or critical (47369609501); the bundle ships DOMPurify 3.5.1 only |
| 3 | Access, authorization, DB credentials, account lifecycle | PASS on disposable stacks; final-address origin check BLOCKED | Route review below; isolation and lifecycle hosted specs; `manim_app` role verified on PostgreSQL 18 and in Compose CI |
| 4 | Quota, storage and queue | PASS | Render deletion and storage view (#11), retention sweep (`c789ee1`), upload bounds (`6f58f52`), worker fairness (`7558608`), queue position and limit messages (`a225ccf`); recovery checks (queued quota 4 accepted / 2 refused, concurrent uploads 201/429, storage refusal at publication, deletion reclaims, previews refused while the slot is busy) in 47393293475 |
| 5 | Render boundary and private staging | Boundary PASS on GitHub runners (x64 and arm64); deployment BLOCKED; benchmark on the intended host BLOCKED | Limits incl. swap (memory.swap.max 0, OOM at 1984 MiB), pids, CPU, file size, no network, read-only root, uid 10001, no capabilities; wall-clock 124 after 5.5 s; Docker restart + broker SIGKILL recovery 19.8–21.4 s (broker under systemd `Restart=always`); certificate renewal with nginx reload: 0 of 49 requests failed; runner benchmark: export 12.8 s, idle preview 4.6 s (`measure_export_preview.py`); readiness and alerts implemented (#15) |
| 6 | Migration, backup, restore, rollback | PASS on disposable stacks; production store BLOCKED | Rehearsal phases legacy → premigrate-backup → upgrade (0005 → 0007, legacy workspace assigned to one account, second assignment refused) → backup → downgrade → restore → rollback all pass (47393293475). Restic restore into a clean stack: data loaded at 8.3 s, first verified MP4 at 42.2 s, all verified at 42.7 s (47365415680); rollback 28.1 s. Operator backup to restic: snapshot recorded, `lastError` null |
| 7 | Product validation and live-AI gate | Product PASS; live AI BLOCKED (no approved access or budget) | Guided lesson and full browser suite pass (nightly on `4955214`); every feature tested as a user story, fixed and retested in the 4–5 Dec cycle (#24, `errors_log.csv`); timeline test fixed at its cause and repeated ×10 without retries (47360873228, 47369626451); shared AI cap and model-check throttle in place; AI stays disabled by default. Pilot material: [`PILOT_GUIDE.md`](../pilot/PILOT_GUIDE.md), [`PRIVACY_NOTICE.md`](../pilot/PRIVACY_NOTICE.md) (support and operator contacts left for the operator); AI disclosure: [`AI_DATA.md`](../AI_DATA.md) |
| 8 | Release gate | Gate PASS; final-address run BLOCKED | `config --final` refuses an empty staging config (exit 1); `report` fails on any skipped, flaky or missing required hosted test; `--final` also requires lifecycle, recovery, limits, operations and backup (< 26 h) evidence tied to the deployed commit and running image IDs, and uploads evidence only after a clean secret scan (#20); ordinary CI independent |

## Findings register

Each item: evidence → fix → verification. Commits are on `main` unless marked *release PR*.

### Confirmed defects

| ID | Finding | Fix | Verification |
| --- | --- | --- | --- |
| D-01 | DOMPurify override never reached the browser; Monaco bundles its own 3.4.15 | Vite resolver sends Monaco's import to the pinned package; build fails if it stops matching (#10) | Bundle contains only 3.5.1; sanitizer exercised in Chromium |
| D-02 | Nightly `reactive-catalog` ("timeline editor") failure: edits landed in the project being replaced while an example opened | Workspace locked while an example opens; spec waits for the fresh copy (#11); failed opens report and keep the copy (#13) | Full suite; reactive-catalog ×10 with no retries |
| D-03 | Deleted projects' MP4s kept counting against quota with no way to find them | Storage view lists every MP4 including orphans; `DELETE /api/renders/{id}` (#11) | `test_render_storage.py`; hosted `render_deletion_reclaims_storage` |
| D-04 | All users shared one rate-limit bucket behind nginx | nginx forwards `$remote_addr`; API trusts the proxy (#11) | Unit test through uvicorn's proxy middleware |
| D-05 | Killed workers left `media-N` with possibly full MP4s outside quota | Retry removes earlier attempts in hosted mode (#11) | `leftoverAttemptDirectories = 0` |
| D-06 | Sporadic 502 on Save/Render: nginx kept idle upstream connections longer than uvicorn | `keepalive_timeout 4s` (#13) | Compose CI through nginx |
| D-07 | Health returned 200 with the database down | `/api/ready` returns 503; Compose healthcheck uses it (#15) | `test_readiness.py` |
| D-08 | API and worker connected as the PostgreSQL superuser | `manim_app` row-only role provisioned on every deploy (#15) | PostgreSQL 18 test; Compose CI probe `manim_app False True` |
| D-09 | db, redis and qdrant did not restart after a reboot or daemon restart | `restart: unless-stopped` (#15) | `restart_recovery` healthy in 21.4 s |
| D-10 | No account lifecycle beyond operator-typed passwords | Invites, recovery, sign out everywhere, export, deletion; signup flag off (#16) | `test_account_lifecycle.py`; hosted lifecycle spec |
| D-11 | Account deletion left the account's preview cache | Removed with the account (`f624187`) | Lifecycle test |
| D-12 | `GET /api/ai/model` forced a provider call per request | 60-second reuse, single flight (`577003e`) | 8 concurrent requests → 1 provider call |
| D-13 | Uploads bypassed every size check and could fill `/tmp` | 413 above the asset limit + 1 MiB; at most 3 concurrent uploads (`6f58f52`) | `test_hosted_controls.py` |
| D-14 | Only an in-process login limiter | nginx `limit_req` on login, redeem and signup with JSON 429 + `Retry-After` (`5c2d4c7`) | Compose CI bursts sign-in through nginx |
| D-15 | One account's queue could keep the worker to itself | Accounts take turns (`7558608`) | `test_render_fairness.py` |
| D-16 | No bound on logs, previews, failed-job files, exports, temp uploads, sessions or links | Log rotation (#15); daily retention sweep (`c789ee1`) | `test_retention.py` |
| D-17 | No ceiling on AI spend across accounts | `MANIM_STUDIO_AI_MICROUSD_PER_DAY_TOTAL` under a PostgreSQL advisory lock (`6e276ac`) | Concurrent reservations on PostgreSQL as `manim_app` never overshoot |
| D-18 | After a worker-container kill, the retried render fails as "ManimCE exited with code 1" (3/3 hosted runs) | `9ada357` added a busy-slot wait (kept, narrowed to the broker's explicit busy reply in #20: D-22), but the failure persisted with it. The retried sandbox renders every frame and then exits 1 with no message. The cause was the sandbox's memory limit: see D-20 | Hosted `worker_restart_retry` PASS on 47389857783, 47393293475 and arm64 47486819768 (D-20) |
| D-19 | Web image regression (Alpine nginx swapped in) broke the Compose build | Keep nginx.org's build (`d9e57c2`) | Compose CI green |
| D-20 | The retried 1080p render after a worker restart was OOM-killed at the sandbox's 2 GiB limit with no MP4 (confirmed by the cgroup's `oom_kill` on 47382030188; 47365415680, 47366250461 and 47375797112 failed the same way before the sandbox named the cause). ManimCE 0.21's serial encoder queues frames without a limit, so a scene that Cairo draws faster than libx264 encodes holds most of its 8 MB frames at once (240 frames at 1080p30 = 2 GiB). | The render wrapper bounds the queue to 64 MB of frames (8 at 1080p), so the renderer waits for the encoder. The sandbox reports its memory peak per phase (rendering, encoding, collecting), the worker logs it as `render_memory`, and the recovery checks require each retry to peak below 1.5 GiB. | Hosted 47389857783 (`f547265`): `worker_restart_retry` PASS, attempt 2, one verified MP4, sandbox peak 560 MiB (rendering 560, encoding 150, collecting 16 MiB), no OOM. `pool_interruption_retry` 560 MiB. `render_memory_profile`: bounded 566 MiB; same scene with ManimCE's unbounded queue 1922 MiB (94% of the limit). `clean_final_state` PASS. Locally on 2 CPUs: 2.43 GiB unbounded vs 1.05 GiB bounded (Windows commit charge), same MP4. `test_render_memory.py`, `test_sandbox_transport.py` |

| D-21 | The recovery harness missed the API's 429s (`"detail": "…"` has a space after the colon), so a rate-limited replay was misreported as "Replay created a second job" | Detection matches the API's JSON; the replay check now proves the original job and exactly one MP4 (#20) | Recovery checks in 47393293475 (`replayStatus 202`, same job) |
| D-22 | `9ada357` retried any bare status from the broker, so a broker that could not start a render (status 125 or 1) looked busy for two minutes | Only the explicit busy status 75 is retried; other statuses fail at once (#20) | `test_sandbox_transport.py` |
| D-23 | Editor issues found by the user-story cycle: hosted sign-in and account focus, hosted labels, edits while an example opens, parabola-lesson friction | Fixed and retested (#24, #25) | `errors_log.csv`; full browser suite on `4955214` |

### Dependency advisories

| ID | Package (affected → fixed) | Disposition | Verification |
| --- | --- | --- | --- |
| A-01 | DOMPurify 3.4.17 → 3.5.1 (GHSA-hrxw-jjj6-2g2j, GHSA-qm7q-q8h9-jg8q) | Fixed (#10, D-01) | npm audit 0; bundle check |
| A-02 | Pillow 12.2.0 → 13.0.0; AnyIO 4.13.0 → 4.14.2; idna 3.13 → 3.21; Soup Sieve 2.8.3 → 4.1.4; urllib3 2.6.3 → 2.8.0 (88 advisories, aliases deduplicated by package) | Fixed (#10) | pip-audit 0; 399 backend tests, renders, MP4 export, full browser suite |
| A-03 | Web image nginx 1.30.6 (4 critical, 1 high) and Alpine 3.21.3 (78 high/critical) | Fixed: nginx 1.30.8 on Alpine 3.24, upgraded except nginx (`d9e57c2`) | Trivy 0 fixable critical |
| A-04 | uv binary in the API image (zip crate CVE-2026-115905) | Fixed: uv mounted only at build time | Trivy 0 fixable critical |
| A-05 | Debian ffmpeg and related (≈13 critical, upstream `fix_deferred`); PyAV's bundled FFmpeg | Operator decision 2026-12-04: accepted for the invite-only pilot with option D (per-account preview rate limit `MANIM_STUDIO_ACCOUNT_PREVIEWS_PER_MINUTE`, PyAV upgrade and re-scan every release, new decoder findings block a release). Decoding inside the sandbox (option B) is required before public signup. The API and worker still decode sandbox output outside the sandbox ([review](ffmpeg-outside-sandbox.md)) | Trivy report; `test_preview_limit.py` |
| A-06 | Dev tooling: cross-spawn 7.0.6 → 7.1.2 (critical), typescript-eslint 8.72.2 → 8.74.0 and minimatch, certifi 2026.4.22 → 2026.10.18 | Fixed (`b739df1`); not shipped | npm audit 0 (all deps); pip-audit dev 0 |

### Configuration risks

| ID | Risk | Disposition |
| --- | --- | --- |
| C-01 | Hosts without swap accounting let a render exceed its memory limit (seen on WSL) | The production host must pass `verify_render_limits.py` without `--allow-swap-gap` |
| C-02 | API runtime image still has compilers and `-dev` headers | Accepted for the pilot; split the image into build and runtime stages next |
| C-03 | A proxy in front of nginx would collapse per-client limits | Runbook: configure `real_ip` first |
| C-04 | Self-service signup has no email verification | `MANIM_STUDIO_SELF_SIGNUP` defaults to off and must stay off |
| C-05 | A project PUT carrying a foreign asset record is accepted but not stored | Informational; reads and deletes still 404 |
| C-06 | CI supply chain: the scanner action's version tags were force-pushed in the March 2026 compromise | `aquasecurity/trivy-action` pinned by commit (`ed142fd`, v0.36.0) and Trivy to v0.77.0 |
| C-07 | Retained evidence could leak credentials (traces record sign-in bodies and cookies) | Traces off for hosted runs; the gate scans uploads for account passwords, session cookies and invite/reset tokens; CI redacts link tokens; evidence uploads only after a clean scan (#20) |
| C-08 | Deleting an asset left its empty folder | Removed by the daily retention sweep |

### Verification gaps

| ID | Gap | Needed |
| --- | --- | --- |
| G-01 | No staging host: final-address gate, canonical-origin check, certificate renewal on the real ingress | Deploy per [`staging-acceptance.md`](staging-acceptance.md), then run the gate with `--final`: `hosted-beta.spec.ts`, `hosted-lifecycle.spec.ts` (needs `MANIM_STUDIO_E2E_OPERATOR`, an operator command on the host such as `ssh staging docker compose exec -T api`) and `hosted-restore.spec.ts` against the real HTTPS origin |
| G-02 | Real host reboot (CI restarts Docker and kills the broker only) | Reboot the staging host; the monitor's readiness alert must clear and a render must finish |
| G-03 | Render limits and benchmark on the intended host | Run `verify_render_limits.py`; benchmark simultaneous previews and exports; set pilot limits |
| G-04 | Backup and restore against the production artifact store with real data | Run the backup timer and a restore drill on staging |
| G-05 | Live AI | Approved provider access and budget; rerun the three lessons to verified export; record claims, time and cost |

## Authorization review

Every `/api` route was checked for where ownership comes from. Path IDs resolve through account-scoped ORM lookups
(loader criteria applied per session). Nested references do too: the revision commit reads its project and proposal
run scoped, the repair check reads the candidate manifest scoped, render submissions replay through a scoped join, and
`/api/renders/{id}` queue position reveals only a count. Graphs never reference uploaded assets, so a render cannot
read another account's files. Saved templates stay out of the shared search index in hosted mode, and `/api/ai/reindex`
is refused there. `/api/account/*` acts only on the session's own account. No new defect; the hosted isolation spec
("each account is denied the other account's records even with exact IDs", including storage and render deletion) is
the evidence.

## CI and test results

| Run | Commit | Result |
| --- | --- | --- |
| Full browser suite, unit/backend/smoke, lint (47363934929) | `03d7360` | PASS |
| Hosted disposable (47365415680) | `d9e57c2` | PASS except `worker_restart_retry` (D-18) |
| Hosted disposable (47382030188) | `605131f` | PASS except `worker_restart_retry`: OOM at the sandbox's 2 GiB limit (D-20) |
| Hosted disposable (47389857783) | `f547265` | PASS, including `worker_restart_retry` and `render_memory_profile` (D-20) |
| Image scan (47365401276) | `d9e57c2` | PASS |
| hosted=none (47369576868), scan (47369609501), timeline ×10 (47369626451) | `902da2b` | PASS |
| Hosted disposable (47369592374) | `902da2b` | PASS except `worker_restart_retry` (D-20) |
| Release PR #19 CI (47370733959), scan (47370789620) | `8b5fb1f` | PASS |
| Hosted disposable (47370773630) | `8b5fb1f` | PASS except `worker_restart_retry` (D-20) |
| hosted=none (47389878408) | `f547265` | PASS, including the full browser suite |
| Hosted disposable (47393293475) | `682c9df` | PASS: browser 6/6, lifecycle 6/6, restore 1/1, limits, recovery, operations, rehearsal, gate |
| Hosted disposable, arm64 (47486819768) | `4ed8c0a` | PASS |
| Push CI with image scan (47499436153); nightly (47514087601, 47642626497, 47819960295) | `4955214` | PASS |
| Hosted disposable (48000501743) | `4955214` | PASS: browser 6/6, lifecycle 6/6, restore 1/1, all 26 limit, recovery, operations and rehearsal checks, gate passed; `worker_restart_retry` recovered in 19.0 s at a 560 MiB peak; restart recovery 21.5 s. Its stack's images were rebuilt from the same commit (API `sha256:1870e0639ad7…`, web `sha256:a23fed9a8081…`) |
| Skipped by design in ordinary CI | — | Hosted jobs (dispatch only), staging gate (tags or dispatch), full browser suite on pull requests (dispatch/nightly) |

The `manim_app` role, the shared AI cap and the lifecycle flows were also exercised on a local PostgreSQL 18.

## Two-account results

On disposable HTTPS stacks: both accounts sign in, create, save, reopen, preview, render, download and sign out; each
is denied the other's projects, scenes, revisions, assets, templates, AI runs, renders, logs, manifests, MP4s, storage
listing and render deletion even with exact IDs; CSRF and exact-Origin checks hold; sign-out revokes server-side. The
lifecycle spec covers invite, reset, password change, sign out everywhere, export and deletion.

| Spec | Result |
| --- | --- |
| `hosted-beta.spec.ts` | 6/6 in 47342676010, 47365415680, 47389857783, 47393293475 and 48000501743 (`4955214`) |
| `hosted-lifecycle.spec.ts` | 3/6 in 47366250461 (harness bugs: the confirm dialog and the migration head, then fixed); 6/6 in 47393293475 and 48000501743 (`4955214`) |
| `hosted-restore.spec.ts` | 1/1 in 47342676010, 47365415680, 47393293475 and 48000501743 (`4955214`) |

**At the intended staging address: BLOCKED (G-01).**

## Restore

Restic restore into a clean stack (47365415680): data loaded at 8.3 s, first verified MP4 at 42.2 s, all verified at
42.7 s; rollback to the pre-migration backup took 28.1 s (also 28.1 s in 47393293475). Earlier restores from a local
backup served the first verified MP4 at 35.2 s (47342676010) and 41.2 s (47340546178). Recovered: PostgreSQL (accounts,
projects, scenes, revisions, renders, templates) and the artifact store (uploads, MP4s, manifests); each restored
project reopened and its MP4 hash matched its manifest.

## Deployment and rollback

Deployment follows [`docs/HOSTED_BETA.md`](../HOSTED_BETA.md) and [`staging-acceptance.md`](staging-acceptance.md): set
`POSTGRES_PASSWORD`, `MANIM_STUDIO_DB_APP_PASSWORD`, `MANIM_STUDIO_PUBLIC_ORIGIN`,
`MANIM_STUDIO_SANDBOX_DIR=/run/manim-studio` and `MANIM_STUDIO_TLS_DIR`; install the broker (`deploy/systemd`), Tailscale
certificate (`deploy/tailscale`), monitor, backup and retention units; then

```bash
docker compose -f docker-compose.yml -f docker-compose.hosted.yml up --build -d --wait
docker compose -f docker-compose.yml -f docker-compose.hosted.yml exec api python -m app.manage_accounts invite <name>
```

Rollback: close ingress, stop API writes and drain render workers (`docker compose stop api render-worker` after the
queue is empty), archive the current database and artifact store if beta data must be kept, restore the pre-migration
database and the matching artifact backup (`backup_hosted.py restore` from the pre-migration snapshot), then start the
previous images against that copy. The rehearsal (`rehearse_hosted_restore.py`) exercises exactly this sequence on
disposable stacks, and `verify_restore_drill.py` repeats the restore drill on staging.

## Before public signup

Keep `MANIM_STUDIO_SELF_SIGNUP` off until all of these exist: email verification for self-service enrollment;
self-service recovery without an operator; abuse controls for anonymous signup at the ingress; the pilot's privacy
notice reviewed for the intended audience (including Kazakhstan's personal-data rules if they apply); media decoding
moved into the sandbox (option B in [the FFmpeg review](ffmpeg-outside-sandbox.md), the operator's condition from
2026-12-04); and a passing final-address gate with live AI either disabled or through its own release check (G-05).

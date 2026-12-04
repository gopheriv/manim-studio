# Hosted beta release evidence, 2026-12-04

These checks ran on a **disposable Linux stack**, not at the final HTTPS address. No external staging host had been
provisioned. Everything used synthetic projects, disposable accounts with separate generated passwords, and fresh
PostgreSQL databases. The JSON evidence is in [`evidence/2026-12-04-hosted-beta/`](evidence/2026-12-04-hosted-beta/).
It contains no credentials or session tokens; the release gate scanned it for both.

## What was tested

| | |
| --- | --- |
| Release under test | `0f29512` (main at the start). The checks were repeated on `acd573c`, the dependency pins from PR #10, whose tree equals main `2fd7d5a`. |
| Previous release | `c9d3f08` (last commit before migration `20261125_0006`) |
| Harness | branch `claude/hosted-beta-release-checks` |
| Host | private WSL2 distro: Alpine 3.22, kernel 6.6.87.2-microsoft-standard-WSL2, Docker 28.3.3, Compose 5.8.0, cgroup v2 (cgroupfs driver), 8 CPUs, 3.8 GiB RAM, 1 GiB swap |
| Ingress | `https://localhost:8453` through the hosted overlay's nginx, with a self-signed loopback certificate. Only `127.0.0.1:8453→8443` was published. |
| AI | `e2e/fixtures/proposal-provider.mjs` as a synthetic provider on the private network (not a real model). The restored stack ran with AI disabled. |
| Quota | `MANIM_STUDIO_ACCOUNT_STORAGE_BYTES` = 64 MiB to keep the storage checks fast. Other quotas used the defaults. |

The images were built locally and not pushed. The values below are local image IDs, not registry digests.

| Image | `0f29512` | `acd573c` |
| --- | --- | --- |
| API, render worker and broker (`Dockerfile.api`) | `sha256:499dd9c5f74b2c568916cfdd85fc0735fdcc71faaa4ae527b45109d44ce2c534` | `sha256:f916de3f0b3f73390fb3e556aa2b3ff6fdecd9c20323f7fdc2594960e118d8d2` |
| Web (`Dockerfile.web`) | `sha256:9751e616461655ab1106a66cad493b135bcb4ba7e9381180e07d7540891d839c` | `sha256:6dfe3a190b390f7614d8b3bb917cdac338efca1761f4ea4acdb49929f0dcf9eb` |
| Previous release API (`c9d3f08`) | `sha256:19b44bca90463af7f132cd5e4442d451ded47595eb777421f62a7f5254231647` | |
| AI fixture | `node:22.22.2-alpine@sha256:8ea2348b068a9544dae7317b4f3aafcdc032df1647bb7d768a05a5cad1a7683f` | same |

## Results

### Two-account browser suite (`e2e/hosted-beta.spec.ts`, 6 tests)

| Run | Release | Passed | Failed | Skipped |
| --- | --- | --- | --- | --- |
| 1 (before the borrowed-asset probe was added) | 0f29512 | 6 | 0 | 0 |
| 2, 3 | 0f29512 | 6 + 6 | 0 | 0 |
| Final spec, cold stack | 0f29512 | 1 | 1 | 4 (did not run after the failure) |
| Final spec, same stack | 0f29512 | 6 | 0 | 0 |
| Final spec, AI disabled, restored stack | 0f29512 | 6 | 0 | 0 |
| Final spec, cold stack | acd573c | 6 | 0 | 0 |

The cold-stack failure was in the editor. Both example-copy requests returned 201, but one account's editor kept the
starter project ("Circle transformation") instead of opening the copy. This is an intermittent client-side race, and
it remains open (see findings). The release gate treats such a run as failed.

Across these runs, each account:

- signed in, created, saved, reopened, previewed, rendered and downloaded its own MP4, with both accounts rendering
  concurrently;
- decoded each MP4 with FFmpeg and matched it to its manifest by SHA-256;
- owned an asset, a template, an AI run and a scene revision. In AI-disabled mode the proposal returns 503, the AI
  run still exists and belongs to the account, and the missing revision is reported as a gap.

Each account was denied the other's records by exact ID, with a 404 and no leaked data. Reads covered the project,
scene list, scene, revisions, asset list, asset, render history, render, logs, manifest, MP4, vision review, template
and AI run. Writes covered project PUT and DELETE, scene POST, PUT and DELETE, revision POST, asset upload and DELETE,
template DELETE, render cancel, vision review, AI-run stop, reject and render, `POST /api/renders`,
`/api/graphs/compile` and `/api/ai/proposals` for the other project. Copying the other account's asset record into
one's own project returns 200, and reading or deleting through it returns 404 (runs 2 onward). The assertion that
the copied record is not stored at all was added last. It ran, and passed, on `acd573c` only.

The suite also checked the authentication edges:

- CSRF: no token, a malformed or zero token, the other account's token, a foreign Origin and a `null` Origin all got
  403, and nothing was written.
- Sign-out: a replayed cookie gets 401 on API, MP4 and manifest requests and on writes. The other account stays
  signed in. Signing back in reopens the same project and MP4.
- Anonymous and cross-site: anonymous reads get 401, a cross-site login gets 403 with no cookie, a wrong password
  gets 401, and signup-like routes get 401 when anonymous and 404 when signed in. Session cookies are
  `__Host-`, `Secure`, `HttpOnly` and `SameSite=Strict`.

### Quotas, interruptions and cleanup (`verify_hosted_recovery.py`)

The tables show the same checks on both releases. A separate fresh account was used for each run.

| Check | 0f29512 | acd573c |
| --- | --- | --- |
| Concurrent queue quota (limit 4, 6 submitted at once) | 4 accepted, 2 × 429; replay returned the original | same |
| Concurrent uploads of 60 % of storage each | one 201, one 429 "storage is full" | same |
| Upload reset after 10 MiB of 19 MiB | nothing stored; no temporary file | same |
| Space returned after delete | a 90 % upload then succeeded | same |
| Render with storage full | failed at publication; no MP4; slot released. The retry after freeing space published one MP4. | same |
| Preview while the account's render is running | 429 "render slots are busy"; 200 afterwards | same |
| Celery pool process SIGKILL mid-render | attempt 2 succeeded in 39.3 s; exactly one MP4, matching its manifest; sandbox removed; slot released | 58.7 s; same |
| Worker container SIGKILL mid-render | the broker removed the orphaned sandbox in 1.0 s; attempt 2 succeeded in 46.4 s with one MP4 | 1.0 s / 49.2 s |
| Final state | 3 succeeded with one MP4 each, 1 failed and 4 cancelled with none; no sandbox containers; no render slots | same |

Each killed attempt left a `renders/<job>/media-1` directory (588 bytes, a label plan only). These are reported as a gap.

### Host render limits (`verify_render_limits.py`, the broker's exact container flags)

| Limit | Result |
| --- | --- |
| `memory.max` | 2 GiB, enforced for resident memory |
| `memory.swap.max` | **`max`**. Docker dropped `--memory-swap=2g` ("No swap limit support"; `HostConfig.MemorySwap` is −1). A 2.5 GiB allocation finished with about 526 MiB in swap and no OOM kill. **Gap.** |
| Processes | 96 enforced (the 96th fork failed) |
| CPU | 2.0 CPUs measured with 4 busy processes |
| File size | 240 MiB (`EFBIG` at 251 658 240 bytes) |
| Isolation | loopback only, network unreachable, read-only root, UID 10001, no capabilities, `no_new_privs` |
| Probe cleanup | no containers left |

### Migration, legacy assignment, backup and restore (`rehearse_hosted_restore.py`, 0f29512 images)

| Phase | Result |
| --- | --- |
| Previous release (`c9d3f08`, local mode) | 2 projects, 1 asset, 1 template and 1 verified MP4; then 1 legacy JSON project file |
| Pre-migration backup | Alembic `20261112_0005`, 18 artifact files |
| Upgrade on the same volumes | `20261125_0006` applied; no owners set; both accounts saw no projects and got 404 on the exact legacy IDs |
| `assign-legacy` to account a | `projects: 3` (including the JSON project), `saved_components: 1`, `render_jobs: 1`, `project_revisions: 0`, `proposal_runs: 0`. Account a reopened all 3. The legacy MP4, asset and template matched. Account b still saw nothing. |
| `assign-legacy` to account b afterwards | 0 records moved |
| Hosted backup (account b added a project and an MP4) | `pg_dump` of 28 441 bytes and an artifact tar of 81 920 bytes (29 files), with SHA-256 sums; took 4.8 s with writers stopped |
| Schema downgrade on the disposable copy | `20261125_0006` → `20261112_0005`; account tables and `owner_id` removed; all other row counts unchanged |
| Restore into a clean stack (fresh volumes) | checksums, file inventory, row counts and Alembic revision all matched. Both accounts' projects and render history were identical to the backup snapshot, and isolation still held. |
| Restored MP4s | 2 downloaded over HTTPS, matching their manifests and the backup-time SHA-256, and decoded by ffprobe |
| Browser reopen (`e2e/hosted-restore.spec.ts`) | each account saw exactly its restored projects, opened each in the editor, downloaded each MP4 from History and matched it |
| Rollback | the pre-migration backup restored into a clean stack on the previous release served the legacy projects and the same MP4, in 36.7 s |

**Observed recovery time** for a clean stack with the release images already present: 18.2 s until the database
and artifacts were loaded, 57.0 s until the first verified MP4 download, and 58.0 s until every MP4 was verified.
Configuration, TLS, broker, stack start and verification are all included. The restore procedure is in
[HOSTED_BETA.md](../HOSTED_BETA.md#backup-and-restore).

### Gate (`check_hosted_release.py`)

The disposable-stack gate passed for both releases with three gaps reported: the attempt directories and the swap
accounting. It correctly failed the cold-stack run (1 failed, 4 skipped) and missing staging configuration. The CI
jobs `hosted-disposable-stack` and `hosted-release-gate` have not yet run on GitHub Actions.

## Findings

| # | Finding | Status |
| --- | --- | --- |
| 1 | The process-level rate limits see the nginx container as every client, so all accounts share one login and one render budget. | Fixed in PR #11 (not merged when checked). Not yet confirmed on a stack. |
| 2 | A killed render attempt leaves `media-N` in the data volume. A crash after the sandbox output arrives could leave an unpublished MP4 (up to 240 MiB) outside the quota. | Fixed in PR #11 (not merged when checked). Expect `leftoverAttemptDirectories: 0` on its images. |
| 3 | This WSL host does not account swap, so the sandbox's memory plus swap is not bounded. | Host requirement. The production host must pass `verify_render_limits.py` without `--allow-swap-gap`. |
| 4 | Cold-start editor race: an opened example copy can lose to the starter project. | Open. The first agent is fixing a similar example-open race. |
| 5 | Deleting an asset leaves its empty directory. | Cosmetic. |
| 6 | Docker warns "No swap limit support" on every container start on this host. | Same as 3. |

## Release gates still open

- **Final HTTPS address.** Run `check_hosted_release.py config --final` and the browser suite at the deployed address
  with a publicly trusted certificate (the `hosted-release-gate` CI job). This needs the staging URL, AI mode and
  accounts secret, and a runner inside the private network.
- **Production host.** Run `verify_render_limits.py` without a swap gap, and run `verify_hosted_recovery.py` there.
- **Backup and restore with the production artifact store** (S3 if used) and the production data volume, with the
  measured recovery time.
- **Real AI provider**, if AI is enabled: usage responses, pricing, and elapsed time for successful and failed
  lessons.
- **PR #11**, once merged: add `DELETE /api/renders/{id}` and `GET /api/account/storage` to the cross-account matrix.
  Confirm findings 1 and 2 on its images.
- **First CI run** of `hosted-disposable-stack` on a GitHub runner, which should have swap accounting.
- **Image vulnerability scan** of the API and web images. None was run here, and the DOMPurify version inside the
  `acd573c` web bundle was not verified by this harness.
- **Finding 4**, the cold-start race, before the gate can pass reliably on fresh stacks.

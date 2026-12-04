# Private staging acceptance

Run this on the intended Linux host before inviting anyone. Every step names the evidence it must produce. The
disposable GitHub stacks already cover the code. This checklist covers what only the real host can show: its
ingress and certificate, its kernel's limits, a reboot, the operator's alerts and an off-host restore.

## Prerequisites (external)

- An always-on Linux VM with Docker Engine, cgroup v2 and swap accounting (or no swap), and a static address.
- One stable HTTPS origin with a publicly trusted certificate and automatic renewal, reachable only through an
  authenticated, private ingress.
- An off-host restic repository (for example an S3 bucket with a bucket-scoped key) and its password, stored off the
  VM as well.
- An operator contact and a support contact, filled into `docs/pilot/PILOT_GUIDE.md` and `PRIVACY_NOTICE.md`.
- A GitHub self-hosted runner on the VM with Docker access and passwordless sudo, labelled for example
  `["self-hosted", "linux", "manim-staging"]`. The repository needs the variables `MANIM_STUDIO_STAGING_RUNNER`,
  `MANIM_STUDIO_STAGING_URL`, `MANIM_STUDIO_STAGING_AI=disabled` and `MANIM_STUDIO_STAGING_PROJECT`, plus the
  `hosted-staging` secret `MANIM_STUDIO_STAGING_ACCOUNTS` (accounts `a` and `b` with separate passwords).

## 1. Deploy one candidate

Follow [HOSTED_BETA.md](../HOSTED_BETA.md#deploy-to-linux-staging) at the release commit: images, broker unit,
`docker compose ... up -d --wait`, monitor, backup timer. Create accounts `a` and `b` with invites. Then record what
is running:

```bash
python3 services/api/scripts/check_hosted_release.py identity --compose-project PROJECT \
  --commit "$(git rev-parse HEAD)" --origin https://STAGING_ORIGIN --out identity.json
```

## 2. Release sign-off through the real ingress

Dispatch `gh workflow run ci.yml --ref RELEASE_REF -f hosted=staging`. The staging job runs on the VM and produces
the full evidence:
- the deployment identity;
- the two-account and account-lifecycle browser suites through the real ingress;
- export and preview at the same time;
- render limits, with no swap gap allowed;
- quota and recovery checks with a throwaway account;
- the latest backup status.
It signs off with `report --final`, which fails on any missing, skipped or failed check, a gap, a stale backup, or
evidence from another commit or image. The evidence artifact uploads only after its credential scan passes.

## 3. Reboot

```bash
sudo systemctl reboot
# after boot
curl -fsS https://STAGING_ORIGIN/api/ready && systemctl is-active manim-studio-broker
```

Then sign in as `a`, render a scene and download the MP4. The monitor must send a readiness alert while the stack is
down and an all-clear afterwards. Record when each arrives.

## 4. Alerts reach a person

Stop the API for longer than one monitor interval (`docker stop PROJECT-api-1`), confirm the alert arrives at the
operator's channel, then start it again and confirm the all-clear. Also fill a scratch disk past the monitor's
threshold, or lower the threshold briefly, and confirm the disk alert.

## 5. Off-host backup and restore drill

```bash
python3 services/api/scripts/verify_restore_drill.py record --origin https://STAGING_ORIGIN --accounts accounts.json --out before.json
sudo systemctl start manim-studio-backup.service        # maintenance window: ingress closed, renders drained
cat /var/lib/manim-studio/backup-status.json             # a snapshot ID and no error
# Into a clean stack: new Compose project, fresh volumes (or a second VM). Note the start time:
started=$(date -u +%FT%TZ)
python3 services/api/scripts/backup_hosted.py restore --env-file /etc/manim-studio/backup.env --to /root/restore
docker compose -p PROJECT-restore -f docker-compose.yml -f docker-compose.hosted.yml create
docker compose -p PROJECT-restore -f docker-compose.yml -f docker-compose.hosted.yml up -d --wait db
python3 services/api/scripts/backup_hosted.py load --backup /root/restore --compose-project PROJECT-restore \
  --image manim-studio-render:beta
docker compose -p PROJECT-restore -f docker-compose.yml -f docker-compose.hosted.yml up -d --wait
python3 services/api/scripts/verify_restore_drill.py compare --origin https://RESTORED_ORIGIN --accounts accounts.json \
  --before before.json --started-at "$started" --out restore.json
MANIM_STUDIO_E2E_RESTORE_EVIDENCE=restore.json npx playwright test e2e/hosted-restore.spec.ts
```

`compare` must verify at least one project and one MP4 against its manifest and the pre-backup record. The browser
spec must reopen them. Record `secondsToAllVerified` as the measured recovery time.

## 6. Decisions to record before inviting creators

- The FFmpeg-outside-the-sandbox residual risk was decided on 2026-12-04: accept it for the invite-only pilot with
  the narrowing in option D, and decode inside the sandbox (option B) before public signup. See
  [ffmpeg-outside-sandbox.md](ffmpeg-outside-sandbox.md#decision-2026-12-04).
- Pilot limits after measuring export and preview together (`export-preview.json`).
- Live AI stays disabled, and `MANIM_STUDIO_SELF_SIGNUP` stays off.

# Private staging acceptance

Run this on the intended Linux host before inviting anyone. Every step names the evidence it must produce. The
disposable GitHub stacks already cover the code. This checklist covers what only the real host can show: its
ingress and certificate, its kernel's limits, a reboot, the operator's alerts and an off-host restore.

## Operator sign-off

| Required gate | Keep this evidence |
| --- | --- |
| Exact release through private HTTPS | Release SHA, running API/web/worker and sandbox identity, passing final staging gate, trusted certificate and renewal, outside-tailnet request rejected |
| Off-host recovery | Fresh snapshot ID, clean restore project, verified project and MP4 manifest/hash, passing restore-browser report, measured recovery time |
| Reboot and alerts | Recovered readiness and post-reboot render, outage/all-clear receipts from an independent private probe, service and disk alert receipts at the approved operator destination |

All three gates must pass for the candidate. Local tests, GitHub's disposable stacks and a backup-success message do
not replace them. Record timestamps, keep real staging evidence in operator-controlled private storage, and never
upload it to public GitHub Actions. Do not attach account files, restic secrets or session tokens anywhere. Rehearse with synthetic accounts and projects, not live creator data. If a host, origin, backup destination
or alert recipient is missing, record the blocker rather than substituting a public or production resource.

## Prerequisites (external)

- An always-on Linux VM with Docker Engine, cgroup v2 and swap accounting (or no swap), and a static address.
- One stable HTTPS origin with a publicly trusted certificate and automatic renewal, reachable only through an
  authenticated, private ingress.
- An off-host restic repository (for example an S3 bucket with a bucket-scoped key) and its password, stored off the
  VM as well.
- An operator contact and a support contact, filled into `docs/pilot/PILOT_GUIDE.md` and `PRIVACY_NOTICE.md`.
- Choose either **manual acceptance on the authorized host** or an **approved private operations repository** with an
  access-controlled staging environment and a dedicated self-hosted runner. Never register a staging/production
  runner on the public upstream repository. Public CI uses synthetic fixtures only and has no access to real staging
  credentials, disks, certificates or evidence.

For the private automation path only, mirror the exact authorized release commit and workflow to the private
operations repository. Restrict runner use and environment secrets to trusted maintainers and protected refs; do
not run fork PRs or other untrusted code on the runner. Configure runner Docker access and the required passwordless
sudo on the dedicated staging VM, an approved runner label in `MANIM_STUDIO_STAGING_RUNNER`, then
`MANIM_STUDIO_STAGING_URL`, `MANIM_STUDIO_STAGING_PROJECT` and `MANIM_STUDIO_STAGING_AI=disabled`. Store the two
accounts in the private `hosted-staging` environment secret `MANIM_STUDIO_STAGING_ACCOUNTS` only. The manual path
does not need a GitHub runner or repository secrets.

## Private HTTPS through Tailscale

The private ingress is the VM's tailnet address. nginx publishes HTTPS only there, so nothing answers on the public
interface, and only devices in the tailnet (or that the node is shared with) can connect. The certificate is a
publicly trusted Let's Encrypt certificate for the node's `*.ts.net` name, so browsers and `config --final` accept it.
nginx still sees each client's own tailnet address, so the per-client sign-in limits need no `real_ip`.

First, in the tailnet's DNS settings, enable MagicDNS and HTTPS certificates. Give the VM a neutral machine name such as
`manim-staging`, because the machine name and the tailnet's DNS name are published in Certificate Transparency logs.
At the provider, allow inbound SSH (22/tcp) and Tailscale (41641/udp) only.

```bash
# On the VM as root, after the operator has run `tailscale up` and signed in:
domain=$(tailscale status --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')
install -m 0644 deploy/tailscale/60-manim-studio-tailnet-bind.conf /etc/sysctl.d/ && sysctl --system
install -m 0755 deploy/tailscale/manim-studio-tls.sh /usr/local/sbin/manim-studio-tls
install -m 0644 deploy/tailscale/manim-studio-tls.service deploy/tailscale/manim-studio-tls.timer /etc/systemd/system/
printf 'MANIM_STUDIO_TLS_DOMAIN=%s\nMANIM_STUDIO_TLS_DIR=/etc/manim-studio/tls\n' "$domain" > /etc/manim-studio/tls.env
systemctl daemon-reload && systemctl enable --now manim-studio-tls.timer && systemctl start manim-studio-tls.service
```

The service checks that the certificate names the node, chains to a public root, and matches its key before
installing it. After a renewal it reloads every running web container that mounts the directory, and fails unless each
one then serves the new certificate. The sysctl lets Docker publish on the tailnet address before tailscaled has
assigned it at boot.

Set these in the Compose `.env` file, and `MONITOR_ORIGIN=https://NODE.TAILNET.ts.net` with `MONITOR_CERT_MIN_HOURS=336`
in `monitor.env` (90-day certificates; alert two weeks before expiry):

```bash
MANIM_STUDIO_PUBLIC_ORIGIN=https://NODE.TAILNET.ts.net
MANIM_STUDIO_WEB_BIND=100.x.y.z     # `tailscale ip -4`. Never 0.0.0.0: Docker publishes ports past host firewalls.
MANIM_STUDIO_WEB_TLS_PORT=443
MANIM_STUDIO_TLS_DIR=/etc/manim-studio/tls
```

Evidence:
- `journalctl -u manim-studio-tls -n 5` says the web container serves the installed certificate.
- From another tailnet device, `curl -fsS https://NODE.TAILNET.ts.net/api/ready` succeeds without `-k`.
- `ss -ltn` on the VM shows 443 only on the tailnet address. From outside the tailnet, `curl --connect-timeout 5
  https://PUBLIC_IP/` fails.

MagicDNS also returns the node's tailnet IPv6 address. nginx does not listen there, so clients are refused at once and
fall back to IPv4.

## 1. Deploy one candidate

Follow [HOSTED_BETA.md](../HOSTED_BETA.md#deploy-to-linux-staging) at the release commit: images, broker unit,
`docker compose ... up -d --wait --no-build`, monitor and backup timer. Create accounts `a` and `b` with invites.

The broker runs Python from its host checkout, not from the sandbox image. Before accepting a staging candidate,
verify that the staging service's `MANIM_STUDIO_CHECKOUT` points to the approved clean checkout (normally
`/opt/manim-studio`), pinned to the same full SHA as the images. During an approved staging maintenance window,
restart the broker so it loads that checkout. Confirm readiness before recording the first identity.

```bash
# RELEASE_SHA is the approved full commit. Use the actual staging values for PROJECT and STAGING_ORIGIN.
# BROKER_CHECKOUT must be the path in the staging broker service's MANIM_STUDIO_CHECKOUT setting.
test "$(git rev-parse HEAD)" = "$RELEASE_SHA" &&
test "$(git -C "$BROKER_CHECKOUT" rev-parse HEAD)" = "$RELEASE_SHA" &&
test -z "$(git -C "$BROKER_CHECKOUT" status --porcelain)" &&
sudo systemctl restart manim-studio-broker &&
sudo systemctl is-active manim-studio-broker &&
curl -fsS "$STAGING_ORIGIN/api/ready"
```

## 2. Release sign-off through the real ingress

**Private automation only:** after checking the approved private ref resolves to `$RELEASE_SHA`, dispatch
explicitly to the authorized private operations repository, never to the default public upstream:

```bash
test "$(gh repo view "$PRIVATE_OPS_REPO" --json visibility --jq .visibility)" = PRIVATE &&
  gh workflow run ci.yml --repo "$PRIVATE_OPS_REPO" --ref "$RELEASE_REF" -f hosted=staging
```

**Manual acceptance:** on the authorized host, run the staging release-gate steps in the
[release workflow](../../.github/workflows/ci.yml) directly from the checked-out candidate. Keep every output in an
operator-owned private folder and skip GitHub upload steps. Do not substitute a local dev environment for the
intended host or ingress.

In the manual path, capture both identities around the staging checks (before the separate reboot drill). Use the
same commit, project and origin, without redeploying or restarting the broker between the captures:

```bash
# Run before the staging checks:
sudo python3 services/api/scripts/check_hosted_release.py identity --compose-project "$PROJECT" \
  --commit "$RELEASE_SHA" --origin "$STAGING_ORIGIN" --out "$EVIDENCE_DIR/identity-before.json"
# Run again after the staging checks:
sudo python3 services/api/scripts/check_hosted_release.py identity --compose-project "$PROJECT" \
  --commit "$RELEASE_SHA" --origin "$STAGING_ORIGIN" --out "$EVIDENCE_DIR/identity-after.json"
```

Pass the two files to `report --final` as `--identity "$EVIDENCE_DIR/identity-before.json"` and
`--identity-after "$EVIDENCE_DIR/identity-after.json"` along with the other evidence inputs in the workflow.

Both paths must produce:
- deployment identity before and after testing, tied to the candidate image revisions and the same running
  API, web, worker and sandbox broker;
- the two-account and account-lifecycle browser suites through the real ingress;
- export and preview at the same time;
- render limits, with no swap gap allowed;
- quota and recovery checks with a throwaway account;
- the latest backup status.
It signs off with `report --final`, which fails on any missing, skipped or failed check, a gap, a stale backup, or
evidence from another commit or image. Scan all retained evidence for credentials. Any workflow artifact upload
is only to the approved private operations repository after the scan; the manual path has no GitHub upload.

## 3. Reboot

```bash
sudo systemctl reboot
# after boot
curl -fsS "$STAGING_ORIGIN/api/ready" && systemctl is-active manim-studio-broker
```

In an approved staging window, sign in as `a` after reboot, render a scene, and download the MP4. Confirm the
backup, TLS and monitoring services or timers are active again. A probe on a separate approved tailnet device
must report the outage and recovery to the operator: the staging host cannot send its own alerts while rebooting.
Record timestamps for both receipts.

## 4. Alerts reach a person

Using the staging Compose project only, stop the API for longer than one monitor interval. Confirm the registered
operator receives the alert, then start the API and confirm the all-clear. Trigger the disk alert on an isolated
scratch mount or lower the staging threshold briefly; restore the original threshold and record delivery. Do not
fill the staging system or database disk. A local log entry is not proof of delivery.

## 5. Off-host backup and restore drill

Populate the two synthetic accounts with saved projects and at least one verified MP4. Keep the local accounts
file outside the checkout, readable only by its owner. The example below assumes the default local artifact volume.
If you plan to use an external artifact store, rehearse that store separately with isolated storage and verify
its browser downloads before sign-off.

```bash
# Use the approved staging origin, a private ACCOUNTS_FILE and an operator-owned output directory.
python3 services/api/scripts/verify_restore_drill.py record --origin "$STAGING_ORIGIN" \
  --accounts "$ACCOUNTS_FILE" --out before.json
sudo systemctl start manim-studio-backup.service    # approved maintenance window; the service quiesces writers
sudo cat /var/lib/manim-studio/backup-status.json   # capture the new snapshot ID and confirm no error
```

Restore that exact off-host snapshot into a different Compose project with empty volumes or onto a second VM. Copy
the deployed environment privately for the restore, then set a distinct private ingress address or port. On the
same VM, use a separate port such as 8444 and include the port in the exact HTTPS origin. Keep the same trusted
certificate and isolate the DB and artifact volume. Use the immutable API and web image references from the
approved candidate build; do not rebuild or substitute the moving `beta` tag.

```bash
# RESTORE_PROJECT and RESTORE_ENV are isolated from staging; RESTORE_DIR is a new empty private location.
# SNAPSHOT_ID is the verified new backup. Both image variables reference the candidate already built and loaded.
: "${MANIM_STUDIO_HOSTED_API_IMAGE:?Set the approved immutable API image}"
: "${MANIM_STUDIO_HOSTED_WEB_IMAGE:?Set the approved immutable web image}"
export MANIM_STUDIO_HOSTED_API_IMAGE MANIM_STUDIO_HOSTED_WEB_IMAGE
restore_stack=(docker compose --env-file "$RESTORE_ENV" -p "$RESTORE_PROJECT"
  -f docker-compose.yml -f docker-compose.hosted.yml)
started=$(date -u +%FT%TZ)
sudo python3 services/api/scripts/backup_hosted.py restore --env-file /etc/manim-studio/backup.env \
  --snapshot "$SNAPSHOT_ID" --to "$RESTORE_DIR"
"${restore_stack[@]}" create --no-build
"${restore_stack[@]}" up -d --wait --no-build db
sudo python3 services/api/scripts/backup_hosted.py load --backup "$RESTORE_DIR" \
  --compose-project "$RESTORE_PROJECT" --image "$MANIM_STUDIO_HOSTED_API_IMAGE"
"${restore_stack[@]}" up -d --wait --no-build
python3 services/api/scripts/verify_restore_drill.py compare --origin "$RESTORED_ORIGIN" --accounts "$ACCOUNTS_FILE" \
  --before before.json --started-at "$started" --out restore.json
MANIM_STUDIO_E2E_HOSTED_URL="$RESTORED_ORIGIN" MANIM_STUDIO_E2E_HOSTED_ACCOUNTS="$ACCOUNTS_FILE" \
MANIM_STUDIO_E2E_REQUIRE_HOSTED=1 MANIM_STUDIO_E2E_RESTORE_EVIDENCE=restore.json \
  npx playwright test e2e/hosted-restore.spec.ts
```

Retain the snapshot ID, backup inventory verification, `restore.json` and the passing browser result. The restored
project must reopen, the MP4 must download and match the pre-backup hash and its manifest, and account isolation
must still hold. Record `secondsToAllVerified` as the measured recovery time. Leave staging closed to creators
if any of this evidence is missing.

## 6. Decisions to record before inviting creators

- The FFmpeg-outside-the-sandbox residual risk was decided on 2026-12-04: accept it for the invite-only pilot with
  the narrowing in option D, and decode inside the sandbox (option B) before public signup. See
  [ffmpeg-outside-sandbox.md](ffmpeg-outside-sandbox.md#decision-2026-12-04).
- Pilot limits after measuring export and preview together (`export-preview.json`).
- Live AI stays disabled, and `MANIM_STUDIO_SELF_SIGNUP` stays off.

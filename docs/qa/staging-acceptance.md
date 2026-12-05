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

On a single VM, give the restored project a copy of `.env` (`--env-file`) with `MANIM_STUDIO_WEB_TLS_PORT=8444` and
`MANIM_STUDIO_PUBLIC_ORIGIN=https://NODE.TAILNET.ts.net:8444`. That is `RESTORED_ORIGIN`, and the same certificate
covers it.

`compare` must verify at least one project and one MP4 against its manifest and the pre-backup record. The browser
spec must reopen them. Record `secondsToAllVerified` as the measured recovery time.

## 6. Decisions to record before inviting creators

- The FFmpeg-outside-the-sandbox residual risk was decided on 2026-12-04: accept it for the invite-only pilot with
  the narrowing in option D, and decode inside the sandbox (option B) before public signup. See
  [ffmpeg-outside-sandbox.md](ffmpeg-outside-sandbox.md#decision-2026-12-04).
- Pilot limits after measuring export and preview together (`export-preview.json`).
- Live AI stays disabled, and `MANIM_STUDIO_SELF_SIGNUP` stays off.

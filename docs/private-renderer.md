# Private renderer

The editor stays on your Windows PC. Every render and Manim still frame runs on a second, always-on Linux machine, the
**renderer**, that only you can reach over your Tailscale network. Your PC never starts Manim: it sends the scene, shows
queue position and progress, forwards cancellation, then downloads the MP4 and its manifest. The MP4 is accepted only
when its size and SHA-256 match the renderer's manifest and the manifest's identity (compiled scene digest, generated
source hash, compiler release, render profile) matches the scene your editor compiled. Verified MP4s and manifests are
kept in your local render history; the renderer then deletes its copy.

```
Windows PC (editor, 127.0.0.1)  ── Tailscale (WireGuard) ──▶  Linux renderer (API on its 100.x address only)
  projects, history, MP4s                                        queue → sandbox container per render (no network, 2 GB)
```

Status: the editor side, the renderer role and the protocol are implemented and tested (see "What has been verified").
A real Manim MP4 has **not** yet made the round trip, because no renderer machine exists yet. Until you complete the
steps below, the editor says "No renderer is connected yet" and keeps editing, saving and Fast geometry available.

## What you need (the one external requirement)

One always-on Linux machine that you approve, signed in to **your** Tailscale tailnet:

- a spare computer (x86-64 or ARM64, 4 GB RAM or more, 20 GB free disk), or
- an approved Linux cloud VM with enough CPU architecture, memory and disk for the renderer. If considering Oracle
  Ampere A1 (ARM64), check [Oracle's current Always Free limits](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)
  and your tenancy's actual regional capacity and charges before provisioning. Do not assume a free VM or a
  specific allocation is available; benchmark the chosen capacity before depending on it.

> **No always-on Linux VM yet?** You can run an ephemeral Linux + TeX Live remote renderer on **Google Colab** (with optional Google Drive caching) over a loopback or Tailscale tunnel using [`docs/COLAB_GUIDE.md`](COLAB_GUIDE.md) and [`notebooks/01_colab_remote_renderer.ipynb`](../notebooks/01_colab_remote_renderer.ipynb). The editor accepts `http://127.0.0.1:<port>` loopback tunnels and Tailscale addresses natively.

Do not use GitHub Actions or Codespaces for everyday rendering. Do not register this renderer or a real staging
host as a self-hosted runner in a public repository. Use the manual or private-operations path in
[private staging acceptance](qa/staging-acceptance.md) for deployment verification.

## 1. Prepare the renderer machine

On the renderer (Ubuntu 24.04 or Debian 12 shown):

```sh
# Docker Engine and the Compose plugin: https://docs.docker.com/engine/install/
# Tailscale: https://tailscale.com/download/linux
sudo tailscale up            # sign in with the same account as your Windows PC
tailscale ip -4              # note this 100.x.y.z address
```

Keep the machine off the public internet for this service: the API binds only to the tailnet address, and you open no
inbound port in the cloud firewall or router (on Oracle, leave the VCN security list closed except SSH, or use
`tailscale up --ssh` and close SSH too). If other people or devices share your tailnet, add an ACL that allows only your
Windows PC to reach the renderer on port 8000.

Allow Docker to bind the tailnet address even if Tailscale comes up after Docker at boot:

```sh
sudo install -m 0644 deploy/tailscale/60-manim-studio-tailnet-bind.conf /etc/sysctl.d/
sudo sysctl --system
```

## 2. Install the renderer (same commit as the editor)

The renderer must run the same Manim Studio commit as your editor; otherwise the editor refuses its videos and says so.

```sh
sudo git clone https://github.com/<owner>/manim-studio.git /opt/manim-studio   # private: use a deploy key or token
cd /opt/manim-studio && sudo git checkout <the editor's commit>
sudo docker compose -f docker-compose.yml -f docker-compose.renderer.yml build api
```

Settings (root only, mode 0600). Generate fresh random values; never reuse them elsewhere:

```sh
sudo install -d -m 0700 /etc/manim-studio
sudo tee /etc/manim-studio/renderer.env >/dev/null <<EOF
MANIM_STUDIO_RENDERER_BIND=$(tailscale ip -4)
MANIM_STUDIO_RENDERER_TOKEN=$(openssl rand -hex 32)
POSTGRES_PASSWORD=$(openssl rand -hex 24)
MANIM_STUDIO_DB_APP_PASSWORD=$(openssl rand -hex 24)
MANIM_STUDIO_SANDBOX_DIR=/run/manim-studio
MANIM_STUDIO_RELEASE=$(git -C /opt/manim-studio rev-parse --short HEAD)
EOF
sudo chmod 0600 /etc/manim-studio/renderer.env
```

Sandbox broker (starts one disposable container per render; see `deploy/systemd/manim-studio-broker.service`):

```sh
sudo install -m 0644 deploy/systemd/manim-studio-broker.service /etc/systemd/system/
sudo install -m 0600 deploy/systemd/broker.env.example /etc/manim-studio/broker.env
IMAGE=$(sudo docker image inspect --format '{{.Id}}' "$(sudo docker compose -f docker-compose.yml -f docker-compose.renderer.yml config --images | grep -m1 api)")
sudo sed -i "s|^MANIM_STUDIO_RENDER_IMAGE_ID=.*|MANIM_STUDIO_RENDER_IMAGE_ID=$IMAGE|" /etc/manim-studio/broker.env
sudo systemctl daemon-reload && sudo systemctl enable --now manim-studio-broker
```

Start the renderer:

```sh
sudo docker compose -f docker-compose.yml -f docker-compose.renderer.yml --env-file /etc/manim-studio/renderer.env up -d
```

Check it from the renderer itself (the token is read from the file, not typed):

```sh
. /etc/manim-studio/renderer.env
curl -s -H "Authorization: Bearer $MANIM_STUDIO_RENDERER_TOKEN" "http://$MANIM_STUDIO_RENDERER_BIND:8000/api/renderer/identity"
# {"role":"renderer","compilerVersion":"m2m.compiler.v1+…","manimCE":"0.21.0","sandbox":"container",…}
```

`"sandbox": "process"` means the broker socket is missing; fix the broker before rendering.

## 3. Connect the editor on Windows

1. Copy the token: on the renderer, `sudo grep TOKEN /etc/manim-studio/renderer.env`. On Windows, save only the value
   (one line) as `%LOCALAPPDATA%\Manim Studio Local\renderer.token`. Do not paste it into chats, issues or the repo.
2. Edit `%LOCALAPPDATA%\Manim Studio Local\renderer.env`:

   ```
   MANIM_STUDIO_RENDERER_URL=http://100.x.y.z:8000
   MANIM_STUDIO_RENDERER_NAME=home-renderer
   ```

   Only a Tailscale address (100.64.0.0/10), an `https://<machine>.<tailnet>.ts.net` name or a loopback SSH tunnel is
   accepted. The editor refuses any other address so the token and your scenes never leave the private network.
3. Make sure Tailscale is connected on the PC, then restart the editor:
   `"%LOCALAPPDATA%\Manim Studio Local\<release>\services\api\.venv\Scripts\python.exe" "%LOCALAPPDATA%\Manim Studio Local\studio.py" stop`,
   then open it from the desktop shortcut. The header shows **Renderer online**.

## Everyday use

1. Open **Manim Studio** from the desktop shortcut.
2. Open or create a project, edit, **Save**.
3. Choose **Render quality**: *Preview · 480p* (draft) or *Production · 1080p* (final); the lesson card also offers a
   one-off *Final MP4 · 1080p*.
4. Press **Render**. The preview panel shows the queue position, the stage on the renderer and the elapsed time; **Cancel**
   stops the render on the renderer too. Keep editing while it runs.
5. When it finishes, **Download MP4** and **Manifest** appear under the preview; the render is also in History.

If the renderer is off or unreachable, the header shows **Renderer offline**, Render and Preview frame are disabled with
the reason, and editing, saving and Fast geometry keep working. A render already queued waits up to ten minutes for
the renderer to come back and then fails with the reason; one already running resumes when the editor restarts.

## Where files are

| What | Where |
| --- | --- |
| Projects, render history, verified MP4s and manifests | `%LOCALAPPDATA%\Manim Studio Local\workspace\` (MP4s in `workspace\renders\<job>\output.mp4`, manifest beside it) |
| Workspace backups | `%LOCALAPPDATA%\Manim Studio Local\backups\workspace-<date>\` (with `BACKUP_MANIFEST.json`) |
| Installed releases | `%LOCALAPPDATA%\Manim Studio Local\<commit>\`; `release.txt` names the active one |
| Renderer connection | `renderer.env`, `renderer.token` in the same folder |
| Editor log | `%LOCALAPPDATA%\Manim Studio Local\studio.log`; each render's log is in History → Logs |
| Renderer data | Docker volumes on the renderer; the renderer deletes each job after the editor downloads it |

## Restart, update and troubleshoot the renderer

```sh
cd /opt/manim-studio
sudo docker compose -f docker-compose.yml -f docker-compose.renderer.yml --env-file /etc/manim-studio/renderer.env restart api render-worker
sudo systemctl restart manim-studio-broker            # if renders fail to start or report "sandbox": "process"
sudo docker compose -f docker-compose.yml -f docker-compose.renderer.yml --env-file /etc/manim-studio/renderer.env logs --tail 100 api render-worker
```

After a reboot everything comes back by itself (`restart: unless-stopped`, the broker is a systemd service).

To update, move both sides to the same commit: on Windows run `deploy\windows\install_release.py` from the updated
checkout; on the renderer `git fetch && git checkout <commit>`, rebuild (`build api`), update the broker's image ID,
`systemctl restart manim-studio-broker`, and `up -d`.

| The editor says | Do this |
| --- | --- |
| No renderer is connected yet | Follow "Connect the editor". |
| Cannot reach your renderer … | Is the renderer on, `tailscale status` connected on both machines, and `docker compose ps` healthy? |
| … refused this editor's token | Copy the token again into `renderer.token`; restart the editor. |
| … runs a different Manim Studio release | Check out the editor's commit on the renderer and rebuild. |
| The downloaded MP4 does not match … | Render again; if it repeats, check the renderer's disk and logs. |

## What has been verified, and what has not

Verified on the Windows PC (see `docs/qa/private-renderer-verification.md`): the editor sends renders, mirrors queue
and stages, cancels, resumes after restart, refuses tampered or mismatched videos, keeps 480p and 1080p profiles,
explains an offline renderer, and starts no Manim process. The renderer role was exercised by
`services/api/scripts/standin_renderer.py`, a **stand-in** that runs the real renderer API but writes FFmpeg test
patterns instead of running Manim.

Not yet verified: a real Manim render on a real renderer machine, the sandbox broker on that machine, and the
Tailscale path. Treat rendering as pending until your first real MP4 has made the round trip.

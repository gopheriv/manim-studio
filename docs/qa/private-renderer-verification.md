# Private renderer: verification record (2026-12-08)

Tested commit: `48e3750`, installed on the Windows PC as `%LOCALAPPDATA%\Manim Studio Local\48e3750` with
`deploy/windows/install_release.py`. Setup and everyday use: [docs/private-renderer.md](../private-renderer.md).

**Rendering status: PENDING.** No approved renderer machine exists yet (no second computer, no VM, and Tailscale on the PC
has no peers). Every check below used `services/api/scripts/standin_renderer.py`, a **stand-in** on the same PC that runs
the real renderer API (`MANIM_STUDIO_ROLE=renderer`: token, route allowlist, queue, cancellation, FFmpeg verification,
manifest) but writes FFmpeg test patterns instead of running Manim, without the sandbox container. A real Manim MP4 has
not yet made the round trip from a real renderer.

## Workspace preservation

The installer stopped the editor and made a verified backup before each install (SQLite online backup with
`PRAGMA integrity_check = ok`, SHA-256 of every other file checked against the copy):

| Backup | Files | MP4s | Projects |
| --- | --- | --- | --- |
| `backups\workspace-20261208-144917` (before release 3b77115) | 405 | 146 | 7 |
| `backups\workspace-20261208-150047` (before b232c43) | 405 | 146 | 7 |
| `backups\workspace-20261208-150819` (before 48e3750) | 405 | 146 | 7 |

The disposable projects, their test-pattern renders and one example copy opened during the checks were deleted
afterwards; the library is back to the same 7 projects. The previous release `4955214` and its launcher
(`studio.original.py`) remain for rollback.

## Live check from the desktop shortcut (release 48e3750, stand-in renderer)

The editor was started by opening `Manim Studio.lnk` (target `48e3750\services\api\.venv\Scripts\pythonw.exe studio.py
open`) and listened only on `127.0.0.1:8765`. A headless Chromium session entered through the launcher's one-time ticket,
like the shortcut's browser does.

| Step | Result |
| --- | --- |
| Reopen an existing project | "Computer Use practice - tangent lesson" opened with its render history; its existing MP4 downloaded (HTTP 200, 34,411 bytes). |
| Create and save a disposable project | Saved "Disposable remote render test …" (deleted afterwards). |
| 480p draft render | Stages queued → running → verifying → completed shown in the preview panel with elapsed time. MP4 854×480, 30 fps, 426,145 bytes; SHA-256 `1fe667a6…` equals the manifest; the renderer's copy was deleted after download. |
| 1080p final render | MP4 1920×1080, 30 fps, 2,099,747 bytes; SHA-256 `f23c86b4…` equals the manifest; profile `production`. |
| Editor responsive during a render | Switching to Fast geometry and moving the playhead took 124 ms while the render ran. |
| Cancel | Job cancelled in the editor; the renderer stopped it and deleted its copy. |
| Restart the editor mid-render | `studio.py stop` while running, restarted like the shortcut 11 s later: the same job resumed and finished; MP4 SHA-256 equals the manifest. |
| Renderer offline | Header **Renderer offline**; Render and Preview frame disabled with the reason; API answers 503 with the reason; editing and Save worked. |
| Fast geometry offline | "Animation · Overlap motion and style" drew in Fast geometry (2,576 coloured pixels); no render or frame request was sent. |
| Renderer back | Header returned to **Renderer online** and Render re-enabled within one 10-second poll. |
| No renderer configured | After removing the stand-in settings: header **No renderer**, Render disabled, "No renderer is connected yet … editing, saving and Fast geometry still work." |

### Manim never started on the PC

A process monitor sampled every 0.5 s through the whole run (it was first checked against dummy processes: it recorded a
dummy `render_supervisor.py` and flagged a dummy `-m manim` as Manim).

- Processes running Manim (`-m manim` or `manim.exe`) anywhere on the PC: **0**.
- Children of the editor server: only `conhost.exe` (the console host Windows attaches to the windowless server).
- `render_supervisor` (8) and the stand-in engine (8) ran only under the stand-in renderer, standing in for the Linux
  machine.
- The running editor processes had no Cairo, Pango or ManimPango libraries loaded. In remote mode the editor no longer
  imports the Manim library for its documentation search (it reads `manim-api-docs.json`, written once at install time);
  measured on this PC: 87 MB working set and 69 MB private memory instead of 172 MB and 614 MB.

## Automated checks

| Check | Result |
| --- | --- |
| `services/api/tests/test_remote_render.py` | 19 passed, plus the line-ending digest test (fake renderer: success, 1080p, tampered video, wrong scene, renderer failure with diagnostics, cancel with 409 retries, editor restart, cancel delivered after restart, offline and dropped renderer, still frames, release/token mismatch, address and token rules, renderer role and gate, docs cache without importing Manim). Two of them block every process launch while a render and a still frame complete. |
| Full backend suite with Manim launches blocked (final code) | 1,234 tests; every failure is one the guard caused: 14 render-integration tests that need a real Manim render, and a budget test that passes without the guard (it runs a dummy command through the supervisor). The real-render tests belong to Linux CI or the renderer, not this PC. |
| Intermittent on this PC | `test_render_cache.py::test_resource_content_changes_invalidate_even_when_size_and_timestamp_match` failed in two earlier runs and passed in the final one; its code and test are identical to `0d805b8`. |
| Web | `tsc -b` clean; vitest 87 passed; ESLint: 3 existing warnings, no new ones. |
| Browser (Playwright) | `e2e/remote-renderer.spec.ts`: 2 passed (offline explanation, Fast geometry and Save; header and Render follow the renderer). |

## Still to verify on the real renderer

1. A real Manim render inside the sandbox container on the renderer machine, at 480p and 1080p.
2. The Tailscale path from the PC to the renderer's 100.x address (and that nothing else can reach port 8000).
3. The broker restarting after a reboot, and the renderer's own restart commands in docs/private-renderer.md.

The manual workflow `.github/workflows/renderer-smoke.yml` runs items 1 and parts of 3 on a disposable GitHub runner
(about 20-30 of the 2,000 included Linux minutes).

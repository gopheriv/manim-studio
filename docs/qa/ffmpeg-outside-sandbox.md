# FFmpeg outside the render sandbox: review for the residual-risk decision

The candidate image scan passes its gate on fixable critical findings. The API image still lists 13 critical findings
in Debian's FFmpeg packages (`libavcodec`, `libavformat` and related), marked `fix_deferred` upstream. The release
report cites render isolation for these. That holds for ManimCE's encoding, which runs in the per-job container with
no network, a read-only root and no credentials. It does not cover the places below, where the API and the worker
decode media themselves.

## Call sites

| Code | Process | What it decodes | When |
| --- | --- | --- | --- |
| `render_identity.verify_video`: `ffprobe`, then a full `ffmpeg -xerror` decode | render worker | Every MP4 the sandbox returns | Every render |
| `render_identity.verify_video` | API | The preview video the sandbox returns | Every preview frame |
| `rendering._extract_preview_frame`: `ffmpeg` to PNG | API | The same preview video | Every preview frame |
| `visual/assessment.py`, `visual/labels.py`: PyAV (`av.open`) | render worker | Every returned MP4, for frame sampling and label capture | Every render |
| `visual/vision_review.py`: PyAV | API | Up to 4 frames of a verified MP4 | Vision review (AI; disabled in the pilot) |

PyAV ships its own FFmpeg libraries in the `av` wheel, separate from Debian's, so Debian's deferred fixes do not
describe it. It has its own update cadence through `uv.lock`.

## What an attacker would need

1. **Code execution inside the sandbox.** Renders run compiler-generated Python built from validated block graphs,
   not user code. LaTeX also runs there, on user-supplied TeX strings.
2. **A crafted `output.mp4` or preview video** that the sandbox hands back. The broker accepts only `render.log`,
   `output.mp4` and `native-labels.json`, each with a size limit.
3. **A working exploit** for one of the deferred FFmpeg bugs, or a PyAV bug, in the decoder that opens that file.

If all three hold, the attacker runs code as uid 10001 in the worker or API container. Both have a read-only root, no
capabilities and `no-new-privileges`. They can still reach PostgreSQL as `manim_app`, which can read and write every
account's rows, and the artifact store, which holds every account's uploads and MP4s. The API container also has
outbound network. That is cross-account data exposure, a step beyond the sandbox's own blast radius.

## Options

| Option | Effort | Effect |
| --- | --- | --- |
| A. Accept for the invite-only pilot | none | Invited, known creators; AI off; step 1 is the hard part. Revisit before public signup. |
| B. Probe and decode inside the sandbox | moderate | The per-job container already has FFmpeg. It runs `ffprobe` and the decode, extracts the preview PNG and the sampled frames, and returns them with the MP4 under the existing size limits. The API and worker then only parse JSON and PNGs. |
| C. A separate verify container | moderate | The broker starts a second network-less, read-only container per output just to probe and decode. Isolation is like B, with more startup cost. |
| D. Narrow now, do B later | small | Upgrade PyAV with each release and re-scan. Rate-limit previews per account. Watch the scan for new decoder findings. |

## Decision (2026-12-04)

The operator accepted **A together with D for the invite-only pilot, and requires B before public signup**, because
a stranger could then try step 1 at scale.

D is in place as follows:
- **Previews are rate-limited per account.** `MANIM_STUDIO_ACCOUNT_PREVIEWS_PER_MINUTE` (default 20) bounds how many
  preview videos one account can make the API decode. Requests over the limit get 429 with `Retry-After`. The
  existing single active render slot per account, previews included, still applies.
- **PyAV is upgraded and the images are re-scanned with every release.** See the release steps in
  [HOSTED_BETA.md](../HOSTED_BETA.md#release-checks).
- **The scan is watched for new decoder findings.** A new critical or high finding in Debian's FFmpeg libraries or in
  PyAV reopens this decision before the release ships.

Uploaded audio is **not** covered by that decision: hosted workspaces do not probe audio assets, generate and
probe voiceovers, or mix audio during rendering. Muting the tracks deliberately produces a silent MP4. These
audio features remain available in the trusted local editor.

Public signup (`MANIM_STUDIO_SELF_SIGNUP`) stays off until B is implemented and verified.

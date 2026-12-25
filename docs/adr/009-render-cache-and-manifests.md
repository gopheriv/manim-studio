# ADR-009 Render cache and artifact manifests

**Status** Accepted for native previews and MP4 exports.

## Render identity

Native preview entries use a content-addressed identity containing the canonical IR digest, Python source hash, compiler fingerprint, effective render profile, dependency versions, and renderer environment fingerprint. The compiler fingerprint conservatively covers the API's Python implementation. The environment includes patched Manim sources, its user configuration, tool binaries and versions, font selections and configuration, and TeX sources, fonts, and formats when those operations occur in emitted code.

Python runs with a fixed hash seed (`PYTHONHASHSEED=0`), because Manim's order of sub-objects otherwise differs between processes. Fonts are identified without command-line tools: on Windows from the installed font files and the registry, elsewhere from Fontconfig when it answers. A scene with ordinary text therefore stays cacheable on both systems.

The current compilers emit no project asset references, so `assetHashes` is empty. An asset-emitting compiler must resolve and hash its referenced files as part of this identity.

Resource fingerprints cache file content hashes against native change timestamps. Windows directory notifications allow unchanged resource groups to reuse their digest without scanning every file. The directory identity distinguishes a replaced tree from the one originally watched. The initial Windows scan uses enumeration metadata and overlaps file reads for large groups. POSIX systems check file metadata, including change time. Output MP4s are hashed directly before reuse. A regression edits a resource while restoring its size and modification time and checks that its fingerprint changes.

If a dependency inventory cannot be established, preview uses a fresh native working directory and skips artifact reuse. This also applies to unsupported dynamic font descriptions, markup font overrides, and linked Windows resource trees. Existing source-only preview files are outside the new cache namespace.

## Publication and reuse

An OS file lock serializes each preview key across managers and processes. A completed video receives a unique filename, then an atomic manifest publication makes it available for reuse. Lookup checks the identity, completed verification, environment comparison, filename, size, and content hash. Corrupt or incomplete entries are rebuilt. Pruning after a successful request retains eight entries where locks allow.

The working directory for an unchanged, fully fingerprinted identity retains Manim's native media cache. Its completed play calls can be reused after interruption or when rebuilding a damaged outer MP4. Inspection of ManimCE 0.21.0 confirmed that its scene writer indexes partial movie files by animation hash and joins them after encoding. Integration coverage corrupts the outer preview video, requests the same frame, and checks both the repaired image and Manim's cache-use log.

## Reuse between renders

A render job looks for finished work in three places, from the most to the least complete (`app/rendering/reuse.py`):

1. **Composition.** An earlier job of the same account with the same picture, sound and captions. Its published MP4 is used as it is. The job reports `reused: "composition"`.
2. **Visual.** The verified silent MP4 of the same picture. Only sound and captions are added, so a change of volume, trim or caption text does not start ManimCE. The job reports `reused: "visual"`.
3. **Animations.** Cairo drafts of one scene keep Manim's partial movie files. An edit in one place draws the animations it changed. `progress.cacheReusedAnimations` counts the others. An animation that adds up over time, such as a traced path, is always drawn again, and so is everything in production exports and in the renders that judge an AI proposal.

Every layer is found by content identity, which includes the renderer, the formula engine and the rendered seconds, and its file is checked by SHA-256 before use. Folders are separate for each account, hold at most eight entries and 2 GiB, and are cleared by the retention job. `forceRerender` in the render request skips all of them.

## Rendering a part of a scene

`renderRange` in a render request draws only some seconds. Everything before them is still played, but not drawn: Manim moves each animation to its end in one step, so the first frame shows the state that the complete video has at that time. Animations that depend on every frame are played frame by frame. Sound and captions are cut to the same seconds. Partial animations have cache names of their own and are never used for a complete render. An approved AI export and the hosted sandbox always render complete scenes.

Each animation ends on the frame that its place in the timeline asks for. Manim rounds every animation on its own, which made long scenes run away from their narration.

## Progress and time limits

The render process writes `progress.json` next to its output, and the worker publishes it at most once a second. The time limit has three parts:

- **No progress:** a render that draws no frame for `MANIM_STUDIO_RENDER_STALL_SECONDS` (90) is stopped. The first frame may take twice as long, and at least 180 seconds.
- **Expected work:** the total limit grows with the number of frames, their size and 3D content. It is never below `MANIM_STUDIO_RENDER_TIMEOUT_SECONDS` (240).
- **Ceiling:** `MANIM_STUDIO_RENDER_MAX_SECONDS`, 900 by default on a personal computer. With a queue, a sandbox or hosted access it equals the timeout unless it is set.

## Still-frame extraction

A preview request extracts its PNG while still holding the per-key lock, so a concurrent process cannot prune or republish the verified video during the read. FFmpeg seeks on the input with `-accurate_seek`: it starts decoding at the preceding keyframe and discards frames before the requested time, which returns the same frame as the earlier full decode from the start. If that command fails, extraction falls back to output seeking. If no frame starts at or after the requested time, the request returns the final decoded frame from a tail window of `max(0.25 s, 2 / frameRate)`. The previous fixed 0.25-second window returned no frame for 1 fps videos, whose last frame can begin a full second before the container's end.

Stage records `preview_dependencies`, `preview_cache_lookup`, `preview_native_render` (cache misses), and `preview_frame_extraction` give each request's timings without scene content.

Unit coverage encodes H.264 fixtures with a fixed 12-frame GOP. It compares extracted frames at non-keyframe times and between frames with a frame-index decode from the start. It also checks the last frame at 1 fps for one- and three-frame videos, the output-seeking fallback, and that another lock handle cannot acquire the entry during extraction. On a synthetic 854×480, 24 fps, 60-second clip, `scripts/benchmark_preview_seek.py --repeats 5` produced identical PNG bytes at all six timestamps. The median time at 57.1875 seconds fell from 2.07 to 0.49 seconds. Other timestamps improved by 1.75 to 2.84 times. Other sessions' renders and browser runs were active on the host, so treat these timings as indicative only.

## Export provenance

Successful jobs persist `manifest.json` through the same local or S3 adapter as the video. The manifest records project, scene, revision, IR and source hashes, compiler and environment information, selected profile, timestamps, output location, SHA-256, size, codec, dimensions, frame rate, duration, and full FFmpeg decode result. The worker compares dimensions and frame rate with the selected profile and captures the environment again after rendering.

The queued request snapshots the source project ID. Deleting that project before the worker starts can clear its database association, but the exported manifest retains the original ID for provenance.

The profile check uses the encoded stream's nominal frame rate. The manifest also preserves its measured average rate. A native 12 fps projectile export reported nominal `12/1` and average `4230000/352441` after Manim joined its play-call movies. Retaining both values keeps that timing detail visible while validating the selected 12 fps setting.

`GET /api/renders/{job_id}/manifest` returns the saved manifest for a completed job. New completed jobs expose `manifestUrl` in polling and history responses. The preview controls and history list link to it. Historical jobs without a manifest retain their video download.

Source-mapped preview failures return structured diagnostics. The editor shows them in Code and can select the affected block. A stale response cannot navigate a different scene revision.

## Verification and observed cost

Tests cover content-key changes, concurrent preview requests, interruption during publication, corruption, incomplete dependency inventories, local output, and simulated S3 uploads. Real-render coverage checks the manifest hash against downloaded MP4 bytes, selected dimensions and rate, complete decoding, cache reuse between timestamps, and native play-call reuse during repair.

On this Windows environment, the optimized TeX fingerprint took about seven seconds on its first capture in a fresh process and two seconds on repetition. An earlier scan took about 73 seconds in the same installation and caused a typography export to miss its integration-test deadline. These are local measurements with the operating system's disk cache in use. Native rendering and frame extraction add their own cost.

Run this from `services/api` in PowerShell to repeat the dependency measurement in one process.

```powershell
@'
from time import perf_counter
from app.render_identity import capture_environment
for attempt in range(2):
    started = perf_counter()
    state = capture_environment('from manim import *\nMathTex("2x+3")')
    print({"attempt": attempt + 1, "seconds": perf_counter() - started,
           "cacheable": state.cacheable, "findings": state.findings})
'@ | python -u -
```

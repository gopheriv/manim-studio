# Math2Motion continuation for Claude Code

Continue the remaining Math2Motion / Manim Studio Intelligence Engine work in this checkout. The original goal is paused in Codex. Use the current working tree as the baseline, including modified and untracked files.

Read the complete original specification first:

`C:\Users\sunak\.codex\attachments\c4763a95-e86d-4e50-9cc2-c31277828cec\pasted-text-1.txt`

The specification defines the full objective. `docs/INTELLIGENCE_ENGINE_BASELINE.md` records the implementation and test evidence from previous increments. Use it with the current source, tests, and runtime results to check what remains. `docs/qa/feature_tracker.csv` is also available as a local QA record. Preserve existing user edits, project data, compatibility fixtures, and the compiler's authority over generated scenes. Keep work local to this checkout.

## First unfinished increment

`services/api/app/rendering.py` has a pending native preview optimization. It uses FFmpeg accurate input seeking for ordinary frame requests, keeps a linear seek fallback on an error, and increases the final-frame lookback for low frame rates. It also adds stage timings for dependency capture, cache lookup, and frame extraction.

The edit needs review before its first regression run. In the current file, frame extraction appears dedented outside the per-key cache file lock. Keep the video protected through extraction so another process cannot prune or replace it mid-read. Review end-of-file handling for very short videos and the 1 fps minimum. Preserve the existing dependency validation, corruption recovery, verified publication, and native Manim cache behavior.

Resume verification from `services/api`:

```powershell
python -m pytest tests/test_render_cache.py -q
python -m pytest tests/test_render_integration.py -k "manifest_matches_decoded_artifact or preview_at_timeline_end" -q
```

Add focused coverage where the existing tests are insufficient, especially decoded frame equivalence at non-keyframe timestamps and final-frame behavior at 1 fps. The original local experiment used an 854×480, 24 fps, 60-second H.264 clip. At 57.1875 seconds, the old and new PNG hashes matched. Extraction took about 1.07 seconds with the old command and 0.27 seconds with input seeking on that single run. Treat this as a starting observation and measure the final implementation before reporting a performance result.

## Continue beyond native preview

After verifying that increment, use the original specification to audit every remaining requirement against live evidence. Prior work covers versioned IR, graph patches and proposal recovery, symbolic and geometric checks, numerical path claims, approximate framing, retrieval and AI benchmarks, render manifests, and sampled visual assessment. The baseline lists remaining gaps such as broader temporal and physical-model coverage, more visual repair cases, live vision evaluation, and hosted hardening. Those are leads to investigate alongside the full specification.

Continue implementing and verifying the remaining goal in coherent increments. Record test scope, reproducible commands, unresolved limits, and evidence in the existing project documentation. Report completion only when evidence covers the full specification. Use scoped defensive testing for security requirements. The work is authorized locally. Deployment, publishing, pushing, and credential changes require separate user direction.

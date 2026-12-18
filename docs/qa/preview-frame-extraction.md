# Verified preview frame extraction

The frame shortcut is for local, server-rendered preview MP4s, not uploaded media. Every preview request still takes the account's cache-entry lock and validates the artifact bytes and manifest, or renders and verifies a new artifact. An incomplete or unstable environment does not use the shortcut. Render provenance, sandbox selection and final exports are unchanged.

A private renderer not configured to require the sandbox can open a bounded, SHA-256-checked **immutable snapshot** in PyAV. The fast path expects a single zero-start, constant-rate H.264 video, 8-bit 4:2:0, square pixels and ordinary untagged SDR. It seeks backwards and decodes in presentation order to the first frame at or after the requested time; beyond the final frame it returns the last displayed frame. PNG compression may differ; decoded pixels and dimensions are the contract.

The established FFmpeg subprocess path remains available for missing PyAV/native libraries, a required sandbox (always in hosted mode), unverified direct calls, files over 8 MiB, resolutions over 1920×1080 pixels, unusual or transformed media (including rotation, mirroring and other color metadata), unknown stream timing, or seeks requiring more than 300 decoded frames. Its existing per-command hard timeout is unchanged. The in-process decoder uses one decoding thread, bounded input/pixels/frame count and timeout checks between native operations; these checks cannot interrupt a native codec call like a subprocess kill. It is therefore **never used** when sandbox isolation is required. A content mismatch fails closed; it is not a reason to decode unverified data in process.

Repeated verified requests use a 32-entry, 16-MiB per-manager LRU. Keys include the account's render entry, verified video SHA-256, isolation mode and nominal frame ordinal. A cache hit for a different sub-frame time also needs proof from the actual decoded timestamps, so two requests in a nominal bucket do not assume the same variable-rate frame. No decoder handle is retained.

## Reproduce

From the repository root:

```text
uv run --directory services/api pytest -q tests/test_verified_preview_frames.py tests/test_render_cache.py
uv run --directory services/api python scripts/benchmark_verified_preview_frames.py --repeats 3
```

The benchmark generates a deterministic 854×480, 15-fps, 4-second H.264 clip with GOP 15, checks decoded RGB at all six requests against the existing FFmpeg implementation, and alternates timing order. It reports both a freshly allocated cache (five distinct timestamps, one repeat) and a prefilled one. Timings cover extraction only, excluding Manim render, fingerprinting, provenance verification, and HTTP. Treat these as local measurements, not a render-job or service-wide speedup.

# ADR-008 Compiler source maps

**Status** Accepted for the ManimCE compiler and MP4 job path.

## Decision

Record line ranges as statements are emitted. Entries carry the project and scene where available, the block, the timeline event where applicable, the operation, and parameter names. Several animations can share a statement range when emitted as a native group. The map is returned alongside the Python source. Selecting a block reveals its first mapped line in the Code panel.

The render worker saves the map with its generated Python. When Manim exits with an exception, the worker checks traceback frames against the generated file and starts from the deepest matching frame. Matching statements yield structured diagnostics stored with the failed job. Render Logs uses the diagnostic to select the mapped block in the corresponding editor revision. Unmapped failures remain available through the renderer log.

## Verification

Compiler coverage checks mapped lines and identity through both editor and canonical IR entry points. A real Manim traceback test exercises the render job, log entry, editor selection, and generated line in Chromium.

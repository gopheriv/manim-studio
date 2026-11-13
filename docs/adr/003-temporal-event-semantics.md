# ADR-003 Temporal event semantics

**Status** Accepted for the current ManimCE backend.

## Decision

Normalize scheduled events to half-open intervals. Compare start and duration using decimal values derived from the request to preserve boundaries such as 0.1 + 0.2 = 0.3. The canonical IR records the explicit predecessor edges from Sequence controls, the derived end time, read and write sets, and the composition policy. Imported older v1 documents can omit the new fields. Supplied metadata is checked against analysis of the graph.

Derive object, tracker, and camera access before emission. Concurrent writers and exclusive reads on the same resource produce a conflict with both events, their intersection, and an editor resolution. Live updater samples can observe changes while an animation runs. Top-level introduction, removal, and replacement determine when a scheduled primary object is available.

Group intersecting intervals into Manim `AnimationGroup` windows. When starts differ, a `Succession` per event pads the branch with waits. The compiler constructs each branch's animation at its scheduled start and finalizes it when its duration ends. Same-start groups use their existing native lowering where possible.

## Supported composition

A top-level Shift or Move To can share a static primitive with Animate Style. Motion changes position through incremental shifts, and the style animation interpolates the Cairo mobject's color and opacity. Other shared writes remain exclusive. Nested animation groups reserve the union of their resources for the group interval, and object lifetime checks model top-level events. Camera actions require compatible timing within a shared-start window.

## Verification

The compiler preserves the Python digests of the 15 earlier bundled scenes. The Overlap motion and style example exercises staggered independent starts and property-disjoint motion. A Chromium test edits the timing, saves and reopens the scene, and checks three decoded MP4 frames.

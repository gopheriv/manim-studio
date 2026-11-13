# ADR-005 Lightweight scene evaluator

**Status** Accepted for the initial supported subset.

## Contract

`POST /api/graphs/evaluate` accepts the editor graph, timeline, renderer settings, and requested time. It validates and normalizes the scene into canonical IR, then evaluates without launching Manim or FFmpeg. The result carries its IR digest, evaluator version, requested time clamped to scene duration, effective frame settings, objects, and capability warnings.

Object states contain paths, position, bounds, stroke and fill opacity, color, visibility, and `framePlacement`. The placement describes the evaluated geometry as `hidden`, `inside`, `crossing`, or `outside` at the requested time. Hidden includes objects with no active visibility or zero opacity. The effective frame uses the configured width and the selected output's pixel aspect ratio, matching the pinned Cairo camera. The estimate uses geometry bounds and excludes stroke thickness, occlusion, and decoded pixel evidence. If the evaluator cannot support the scene, it returns warnings and an empty object list. Warnings identify the responsible block and classify operations that need stateful native execution.

## Supported behavior

The initial set includes circles, dots, ellipses, squares, rectangles, lines, polygons, axes, function plots with explicit axes, and tracker-controlled points on a function. Top-level shifts, Move To, rotation, scaling, fades, style changes, tracker animation, waits, and analytic path motion can be evaluated at arbitrary timestamps. Timeline easing uses the pinned engine's existing functions. Coordinate and style calculations are recomputed from authored state and elapsed event time.

Analytic paths cover ideal projectiles, constant acceleration with connected SI values, simple harmonic oscillation, and the existing frictionless spring-mass model. Physical path time follows the native compiler's mapping from event progress to model duration.

Native reveal effects, text and formula layout, groups, camera actions, traced paths, and other unsupported operations require a Manim frame. Moving axes with live points, animations overlapping a live point's tracker update, and transformed motion paths also require native evaluation. Function plots use bounded sampling. Approximate geometry uses simpler paths and strokes than the exported Cairo frames.

## Editor behavior

Choose **Fast geometry** in the Scene preview mode menu. Moving the timeline playhead requests a debounced evaluation and draws the current result on a canvas. Graph revisions and timestamps identify responses. Aborted and obsolete responses cannot replace the current state. The fallback message keeps **Preview frame** available. That action selects Manim output and invokes the existing bounded native preview.

**Framing** shows objects whose bounds extend beyond the effective frame at the current playhead. It also shows the selected object's placement, including when the object is hidden. Select a row's block to inspect it on the canvas at the same timestamp. These observations are approximate and separate from the visual report for an exported MP4.

## Verification

Backend fixtures compare intermediate shape transforms and physical-time motion with the installed Manim runtime. Other fixtures cover tracker coordinates, overlapping style and position changes, reintroduction after removal, and unsupported effects. Chromium checks canvas colors at two times, confirms that scrubbing submits no render requests, then captures a native frame through the fallback path.

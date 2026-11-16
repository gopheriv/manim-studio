# Node schema

The registry serves versioned definitions with stable IDs, category, engine, parameter schemas, input/output ports, descriptions, tags, mapped `manimSymbols`, `documentationRefs`, and an editor `presentation`. Projects store normalized nodes as `{ id, componentId, parameters, position }`; edges store source/target IDs and handle IDs. React Flow-specific fields are not part of the backend graph contract.

## Port types

Typed ports include `scene`, `mobject`, `animation`, and dimension-specific physics values (`position`, `velocity`, `acceleration`, `force`, and `mass`). A source output type must equal the destination input type. Single-value ports accept one edge; `geometry.group` accepts multiple Mobject inputs. Scene settings connect in one ordered chain from `scene.create`; graph validation requires exactly one root, rejects branches and repeated settings, and keeps those settings out of the animation timeline. Timeline events reference scheduled animation or Delay node IDs and carry `start` and `duration` in seconds.

## Registry coverage

The registry holds 327 blocks in 13 categories: Scene, Geometry, Plotting & Calculus, Text, Algebra, Trackers, Physics, Animation, Control, Layout & Styling, Statistics & Data, Discrete Math & Networks, and 3D & Camera. [BLOCKS.md](BLOCKS.md) lists every block with its ports and parameters; it is generated from the registry (`python -m app.catalog.docs` in `services/api`) and a test fails when it is stale.

Sequence and Parallel blocks connect scheduled animation or Delay outputs. Sequence input order follows edge creation order and validation requires the connected timeline events to follow that order without overlap. Parallel requires all connected events to share a start time; the compiler emits them together as an `AnimationGroup`. Delay is a timeline Wait event. Repeat wraps one scheduled `Indicate`, `Wiggle`, `Flash`, or `Circumscribe` node and emits repeated fresh animation instances within that node's total timeline duration. Unsupported repeat sources and conflicting Sequence/Parallel membership are rejected before compilation. `geometry.group` remains the reusable Mobject group operation.

Physics paths use analytic position functions and Manim `ParametricFunction` geometry. Connect one to `animation.move_along_path` to animate a Mobject; timeline easing must be linear so the motion parameter remains physical time. The kinematic path assumes constant acceleration, and the oscillation path models an ideal one-dimensional harmonic oscillator, while the spring path computes ω=√(k/m) for a frictionless mass-spring system. These paths do not model air resistance, damping, or external forces.

Each definition has a fixed `kind` mapped to compiler logic. `manimSymbols` maps compatible components to public symbols in the installed ManimCE package; `documentationRefs` exposes those symbols as `manim://` references. Studio-only operations can instead point to their repository documentation. Adding a registry item without a generator path is rejected by compiler coverage tests.

## Presentation

Each definition carries a `presentation` object for the editor. It is separate from the parameter schema: validation, the IR, generated code and the catalog sent to the model read `parameters` and never read `presentation`.

```
presentation: {
  icon: "circle",                  // token from the icon vocabulary
  summary: ["radius"],             // up to three parameters shown on the node card
  groups: ["Shape", "Style"],      // inspector sections, in order
  parameters: { radius: { label, help, group, widget, unit?, step?, optionLabels?, variables?,
                          axisLabels?, columnLabels?, visibleWhen? } },
  ports: { inputs: { axes: { typeLabel, accepts? } }, outputs: { object: { typeLabel } } }
}
```

- **Source:** `app/catalog/presentation.py` holds a glossary keyed by parameter name, or `name:type` where one name has several types. Each family module (`app/catalog/*.py`, and `registry.py` for the base blocks) adds a `PRESENTATION` dict with only what differs.
- **Widgets:** `number`, `slider`, `angle`, `integer`, `toggle`, `select`, `color`, `text`, `multiline`, `formula`, `expression`, `point`, `point3`, `point_list`, `number_list`, `text_list`, `color_list`, `matrix`, `text_matrix`. A widget must fit the parameter type; a slider needs a minimum and a maximum.
- **Units:** angles state `rad` or `°`. Lengths in scene coordinates use `units`; values in a connected coordinate system use `axis units`; physics blocks use SI units.
- **`visibleWhen`:** `{ parameter, equals: [...] }` or `{ inputConnected, is }`. The inspector hides the parameter otherwise; the stored value is kept.
- **Gate:** `presentation_issues()` reports any block without a valid icon and summary, or any parameter without a label, a help sentence, a known group and a fitting widget. `tests/test_presentation.py` runs it on every change and `python -m app.catalog.release` runs it for tagged releases.

## Parameter validation

The backend fills registered defaults, rejects unknown fields and non-finite values, validates numeric limits and collection dimensions, and applies operation-specific constraints. Colors use six-digit hex values. Function expressions and formula strings are validated before becoming generated source.

## Mathematical verification

- `control.verify_expression` takes a `symbolic_expression` connection from Function Graph or uses its local expression. Its expected expression, operation, and domain determine the claim.
- `control.verify_point` takes the `geometry_point` output from Dot and the `geometry_reference` output from Circle or Line. It checks the authored dot center before timeline animation.
- `control.verify_tangent` takes the Function Graph's `symbolic_expression` output and the Line's `tangent_segment` output. The graph needs explicit Axes or Number Plane. The `at_x` value is in the graph's data coordinates and the line endpoints are in scene coordinates.
- `control.verify_force` takes `force`, `mass`, and `acceleration` inputs in SI units and verifies the constant-force relationship on both axes.
- `control.verify_matrix` takes the `matrix_calculation` output from a supported algebra diagram and checks a table of exact expected entries.
- `control.verify_path_position` takes an `analytic_trajectory` output. It checks the `expected` two-dimensional position in meters at `time` physical seconds, using an absolute Euclidean `tolerance` in meters.

The Code panel shows the outcome, assumptions, and counterexample or measured error when available. [Mathematical verification](adr/004-mathematical-verification.md)

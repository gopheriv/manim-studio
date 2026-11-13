# Node schema

The registry serves versioned definitions with stable IDs, category, engine, parameter schemas, input/output ports, descriptions, tags, mapped `manimSymbols`, and `documentationRefs`. Projects store normalized nodes as `{ id, componentId, parameters, position }`; edges store source/target IDs and handle IDs. React Flow-specific fields are not part of the backend graph contract.

## Port types

Typed ports include `scene`, `mobject`, `animation`, and dimension-specific physics values (`position`, `velocity`, `acceleration`, `force`, and `mass`). A source output type must equal the destination input type. Single-value ports accept one edge; `geometry.group` accepts multiple Mobject inputs. Scene settings connect in one ordered chain from `scene.create`; graph validation requires exactly one root, rejects branches and repeated settings, and keeps those settings out of the animation timeline. Timeline events reference scheduled animation or Delay node IDs and carry `start` and `duration` in seconds.

## Registry coverage

The current 60 components cover scene setup (Create Scene, camera frame, background, output resolution, frame rate), geometry (circle, square, rectangle, triangle, polygon, line, arrow, vector, dot, axes, number plane, ellipse, arc, regular polygon, star, brace, surrounding rectangle, group), graphs (function graph), text (plain text and formula with scene-position parameters), algebra (matrix), physics (ideal constant-gravity projectile path, typed position/velocity/acceleration values, a downward gravity vector, force and mass values with an F/m acceleration operation, a connected constant-acceleration path, a frequency-driven oscillator, and a frictionless spring-mass path), animation (create, write, fade in/out, grow, rotate, scale, shift, move to, indicate, wiggle, flash, circumscribe, uncreate, in-place transform, replacement transform, move along path, wait), and Control (Sequence, Parallel, Delay, Repeat). The constant-acceleration path accepts typed position, velocity, and acceleration inputs; these inputs override its scalar fallback parameters and are evaluated with x(t)=x₀+vₓt+½aₓt² and y(t)=y₀+vᵧt+½aᵧt². Typed values use SI units (m, m/s, m/s²), force is measured in newtons, and mass in kilograms. Force ÷ Mass computes acceleration by Newton's second law. The typed kinematics path maps one meter to one Manim scene unit. The spring path computes ω=√(k/m) and x(t)=x_eq+x₀ cos(ωt)+(v₀/ω)sin(ωt), with k in N/m and m in kg; it assumes no damping or external force. These analytic models do not implement numerical multi-body simulation. Scene configuration nodes override the matching project-level renderer settings for that render. Axes and number planes expose both data ranges and scene lengths so users can control coordinate scaling.

Sequence and Parallel blocks connect scheduled animation or Delay outputs. Sequence input order follows edge creation order and validation requires the connected timeline events to follow that order without overlap. Parallel requires all connected events to share a start time; the compiler emits them together as an `AnimationGroup`. Delay is a timeline Wait event. Repeat wraps one scheduled `Indicate`, `Wiggle`, `Flash`, or `Circumscribe` node and emits repeated fresh animation instances within that node's total timeline duration. Unsupported repeat sources and conflicting Sequence/Parallel membership are rejected before compilation. `geometry.group` remains the reusable Mobject group operation.

Physics paths use analytic position functions and Manim `ParametricFunction` geometry. Connect one to `animation.move_along_path` to animate a Mobject; timeline easing must be linear so the motion parameter remains physical time. The kinematic path assumes constant acceleration, and the oscillation path models an ideal one-dimensional harmonic oscillator, while the spring path computes ω=√(k/m) for a frictionless mass-spring system. These paths do not model air resistance, damping, or external forces.

Each definition has a fixed `kind` mapped to compiler logic. `manimSymbols` maps compatible components to public symbols in the installed ManimCE package; `documentationRefs` exposes those symbols as `manim://` references. Studio-only operations can instead point to their repository documentation. Adding a registry item without a generator path is rejected by compiler coverage tests.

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

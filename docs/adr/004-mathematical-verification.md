# ADR-004 Mathematical verification

**Status** Accepted for the supported claims below.

## Scene and compiler contract

Verification blocks use the same graph, inspector, and patch operations as animation blocks. Their parameters and typed links persist with the project. Canonical IR records the normalized claim or the IDs of its geometric and physical inputs. Import re-derives the constraints from the graph. Verification blocks emit no renderer statements.

The validate and compile endpoints return `mathFindings` with status, method, inputs, assumptions, and an exact counterexample when available. The Code panel displays findings for the current scene revision. Candidate reviews and saved patch responses carry the same findings. A disproved claim or verifier error stops compilation before a render job is queued. An explicit block setting can allow an unknown or unsupported claim to continue, and the report retains that status.

## Symbolic verification

Verify Expression checks equivalence, derivatives, antiderivatives, and selected one-sided and two-sided real limits. It can use a local expression or the Function Graph's typed expression output. The real and integer domains can use a closed interval and a sign or nonzero assumption. The complex domain supports arithmetic with integer powers and selected entire functions. Domain analysis examines the original expression structure before simplification so a canceled factor can still exclude a point. Exact substitution can disprove a claim. A verified result requires a symbolic proof under the stated domain.

The expression grammar allows only numeric constants, explicit symbols, a small arithmetic grammar, and named mathematical functions. A worker converts validated AST nodes directly to SymPy constructors. It caps nesting, numeric magnitude, and symbolic expansion. The subprocess wall limit is 45 seconds on Windows to allow for measured startup delays and 15 seconds on other platforms. Linux workers also have CPU and address-space limits. The API limits each scene to eight symbolic claims and allows two concurrent verifier workers per process. The supported assumptions follow the documented SymPy symbol semantics. [SymPy assumptions](https://docs.sympy.org/latest/guides/assumptions.html)

## Geometry and physics

Verify Point Placement uses exact authored decimal coordinates to check a dot center against a centered circle or a closed line segment before animation. Verify Newton’s Second Law uses typed SI ports to compare constant net force with positive mass times acceleration on both axes. The report states the shared inertial-frame assumption. These checks are based on authored data. Timeline transforms, frame visibility, and other physical models require their own checks.

Verify Tangent Alignment connects a Function Graph and a Line segment. Choose an x strictly inside the plotted interval. The bounded symbolic worker verifies a finite two-sided derivative, maps the contact point and tangent direction through the graph's explicit Axes or Number Plane, and checks the segment's endpoints in scene coordinates. It accounts for unequal horizontal and vertical scales and shifted axis ranges. The claim describes authored geometry before timeline transforms and uses exact authored decimals. A parallel offset line, a segment that stops short of the contact point, and a cusp all fail the claim. The check requires a finite slope. Open **Examples → Calculus · Verify a tangent line** to try it.

Verify Path Position connects to the Analytic Trajectory output of a projectile, constant-acceleration, harmonic, or spring path. It evaluates the same model as the approximate preview at the specified physical time measured from the path's start. Connected quantities override scalar defaults wherever the path supports them. The check compares the Euclidean error to the authored absolute tolerance in meters, with one meter per untransformed scene unit. The report labels the result as numerical. A passing result verifies the specified position within tolerance at that time. Playback duration, frame visibility, and later transforms are outside this claim. Times beyond the modeled interval produce an error. An unsupported derived quantity can continue only with an explicit override.

Open **Examples → Physics · Verify a projectile position** and refresh the Code panel. The example checks the position at 0.5 physical seconds against `[1.434, 0.822]` with a tolerance of 0.001 m. The renderer plays the flight over 2.5 seconds on the timeline.

## Matrix diagrams

Verify Matrix Result takes the calculation output from the existing inverse, transpose, product, determinant, rank, matrix-vector, or linear-system diagram. Exact rational arithmetic uses the authored 2×2 inputs and port order. Matrix Rank displays the same exact calculation to preserve agreement for very small authored entries. The expected entries use a JSON table of strings, including fractions such as `"1/3"`. Scalar results use one cell, vectors use two rows and one column, and matrices use two rows and columns. A mismatch reports its row and column. Open **Linear Algebra · Verify a matrix inverse** to try it.

## Verification fixture

Open **Examples → Algebra · Verify a cubic derivative**, then choose **Code → Refresh code**. The proof uses the plot's `x**3` and expects `3*x**2`. Editing the expected value to `2*x` produces an exact counterexample and blocks rendering. The edited claim can still be saved and reopened.

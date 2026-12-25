# Math2Motion catalog verification

This catalog expansion verified **319 qualifying operations** and **one compatibility alias**, `control.delay`, for 320 registered IDs. The baseline had 59 qualifying operations, so the expansion added 260. The checks used Manim Community **0.21.0** with the Cairo renderer. Six later verification blocks bring the current registry to 326 IDs. [Mathematical verification](adr/004-mathematical-verification.md)

| Family | Qualifying operations |
| --- | ---: |
| Geometry and paths | 40 |
| Layout and styling | 29 |
| Text and annotations | 29 |
| Plotting and calculus, including Function Graph | 33 |
| Linear algebra | 26 |
| Statistics and data | 21 |
| Discrete math and networks | 20 |
| Animation and sequencing, including three Control operations | 42 |
| Trackers and reactive objects | 21 |
| 3D and camera | 24 |
| Physics | 29 |
| Scene and output | 5 |
| **Total** | **319** |

The catalog audit records stable IDs, authoring tasks, APIs, typed ports, fixture recipes, and consolidated candidates. Parameter variations share one ID where they implement the same operation. Fade Transform includes a pieces option, Kinematics Time Plot selects position, velocity, or acceleration, and Physical Quantity Arrow accepts one typed physical quantity. [Catalog audit](../data/catalog_expansion_plan.json)

## Editor and compiler

- Category and subcategory filters, searchable teaching terms, and required-port labels help find blocks. Both the editor and API reject a Circle on the Function Graph's Axes port.
- The inspector checks JSON array shape and declared limits for vectors, matrices, and lists before accepting edits. The API validates the saved parameter values and constraints between connected blocks.
- Compiler behavior follows the registered operation, independently of its display category. Generated Python uses allowlisted emitters and bounded expressions. Every fixture is compiled twice and the emitted code is executed with the pinned Manim runtime. The alias has fixture coverage but does not count toward the release threshold.
- Animation Group, One After Another, and Staggered Start own one timeline event and take actions in wire order. Child actions are removed from the timeline until disconnected. A Calculated Tracker updates when its input tracker animates.
- The audit checked 169 published signatures and 100 pinned source references against the installed package. Reference files include [animation composition](https://github.com/ManimCommunity/manim/blob/v0.21.0/manim/animation/composition.py), [camera behavior](https://github.com/ManimCommunity/manim/blob/v0.21.0/manim/scene/three_d_scene.py), and [TracedPath](https://github.com/ManimCommunity/manim/blob/v0.21.0/manim/animation/changing.py).

## Render and browser evidence

| Example | Result checked |
| --- | --- |
| [Match equation terms](../examples/algebra_match_equation_terms.json) and [highlight a term](../examples/typography_highlight_a_product_term.json) | A matching transform replaces the source equation. The selected term gets the visible highlight. |
| [A moving secant](../examples/calculus_a_moving_secant.json) and [Riemann rectangles](../examples/calculus_riemann_rectangles.json) | The secant changes with its tracker, and filled rectangles appear on the connected axes. A separate fixture verifies the height and baseline of a function bar plot on a shortened y-axis. |
| [Shear a grid and its basis](../examples/linear_algebra_shear_a_grid_and_its_basis.json) and [project a vector](../examples/linear_algebra_project_a_vector.json) | The asymmetric matrix moves the grid and basis together. The projected arrow ends at the coordinate implied by the edited direction. |
| [Bin observations](../examples/statistics_bin_observations.json) | Editing the bins changes the bars. Preview at the exact timeline endpoint returns the last frame. |
| [Visit vertices in layers](../examples/networks_breadth_first_traversal.json) | Breadth-first labels appear in the traversal, using actual graph edges. |
| [Orbit a vector](../examples/three_d_orbit_a_vector.json) | A fixed world point changes its screen position when the camera orbits. |
| [Stagger two reveals](../examples/animation_stagger_two_reveals.json) | The exported video shows the first reveal before the second. The browser saves and restores the edited lag. A separate API preview verifies that shifts of 2 and 3 units inside Succession accumulate. |
| [Trace a moving point](../examples/reactive_trace_an_orbit.json) | The calculated value drives a moving point, and the exported clip contains its trail as well as its final position. |
| [Add two forces](../examples/physics_add_two_forces.json) | The resultant's arrow tip moves to the point predicted by the edited force and drawing scale. |

Chromium tests exercise block search and insertion, wiring, edits, save and reopen, still previews, and MP4 export. The tests use isolated local API data and FFmpeg to decode the exports. See the [browser tests](../e2e) and [API render tests](../services/api/tests/test_render_integration.py) for the exact assertions.

The bug checks used the same reproduction before and after each fix. They covered invalid axes wiring, previewing at the exact timeline endpoint, fading in a trace that changes its point count, adding two relative shifts inside Succession, and plotting bar heights on a shortened y-axis. The browser proofs paired the editable project with a still or decoded MP4 frames. [Diagnosing Bugs](https://github.com/mattpocock/skills/blob/main/skills/engineering/diagnosing-bugs/SKILL.md) · [TDD](https://github.com/mattpocock/skills/blob/main/skills/engineering/tdd/SKILL.md) · [TStack Proof](https://github.com/t3dotgg/tstack/blob/main/skills/full-send/SKILL.md#proof)

## Retrieval and release

- The [catalog evaluation](../services/api/tests/fixtures/rag_eval.json) covers all 320 IDs, including the alias. It retrieved **349 of 355** expected matches across 300 queries at top 12. The **98.31%** recall clears the 95% gate.
- The [lesson evaluation](../services/api/tests/fixtures/rag_lesson_queries.json) retrieved **51 of 51** expected matches across 23 realistic queries. A separate API test verifies that a projection prompt supplies a compatible vector block within the 24-block model context limit. It uses local retrieval and a test provider.
- The release command checked a minimum of 300 qualifying blocks until November 2026 (it failed with a simulated count of 299 and passed with 319). It now checks quality instead of quantity: it fails when any block lacks an icon, a node-card summary, or a label, help sentence, group and fitting control for any parameter, and it only reports the block count. The CI workflow runs it for tagged releases, and `tests/test_presentation.py` runs the same checks on every change.
- The final local runs passed 141 backend tests, 40 frontend tests, the production build, and all 10 Chromium workflows. The backend run recorded 660 passing subtests, including the 320 registry fixtures. All 15 bundled examples compiled.

Run these commands from the repository root in PowerShell.

```powershell
Push-Location services/api
python -m pytest
python -m app.catalog.release
Pop-Location
npm test
npm run build
npm run e2e
```

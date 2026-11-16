# ADR-017 Block presentation and a quality gate

**Status** Accepted.

## Context

The catalog grew to 327 blocks with 856 parameters, and the editor had not kept up:

- Eight parameter types (92 parameters) were edited as raw JSON in a text box.
- Labels were the stored names with underscores removed. There was no help text and no units; angles were radians in some blocks and degrees in others.
- Every block had the same icon, and six of the thirteen categories had no colour because their names are not valid CSS class names.
- The release check only counted blocks (at least 300), which rewards near-duplicates and says nothing about whether a block can be used.

## Decision

1. **Presentation is separate from the parameter schema.** Each definition served by `GET /api/components` carries a `presentation` object (icon, node-card summary, ordered groups, and per parameter a label, help sentence, unit, group, widget and optional `visibleWhen` condition). Validation, the IR, generated code and the catalog sent to the model read `parameters` only. Tests pin that the parameter spec keys are unchanged and that no presentation text appears in any model request.
2. **One glossary, small overrides.** `app/catalog/presentation.py` holds a glossary keyed by parameter name (or `name:type`). Each family module adds a `PRESENTATION` dict with only what differs. Help is written from what the block's emitter does, not from the parameter's name.
3. **The editor is driven by presentation.** The inspector picks its control from `widget`, groups by `group`, and hides parameters by `visibleWhen`; block-specific rules in the inspector were removed. Without presentation (older servers, saved custom blocks) it falls back to the previous behaviour.
4. **A quality gate replaces the count gate.** `python -m app.catalog.release` fails if any block lacks a valid icon and summary, or any parameter lacks a label, a help sentence, a known group and a widget that fits its type. It reports the block count and the number of blocks the layout check cannot size, and requires neither. `tests/test_presentation.py` runs the same checks on every change.
5. **The block reference is generated.** `python -m app.catalog.docs` writes `docs/BLOCKS.md`; a test fails when it is stale.

## Consequences

- No block ID, parameter name, default or generated line of Python changed, so saved projects and the bundled examples need no migration.
- Adding a block now requires presentation for its parameters, or the test suite fails. Shared parameter names inherit theirs from the glossary.
- The icon vocabulary lives in the backend and its icons in the editor (`apps/web/src/blockVisuals.ts`); a backend test fails when the two lists differ.
- The gate checks that text exists and controls fit, not that the text is accurate. Accuracy was reviewed once against every block's emitter; `docs/BLOCKS.md` keeps it reviewable.

## Not addressed

These were found in the same audit and are separate work:

- A block's definition is still spread over its schema, the compiler, the validator and the layout check.
- 40 standalone visual blocks have no position parameters and always appear at the centre.
- Overlapping blocks (five tangent blocks, three secant blocks) remain. `plot.derivative_tangent_pair` places its tangent by arc-length fraction, not by x.
- Two parameters are accepted but unused by the generated code (`typography.code` color; `plot.vector_field` rows and columns). Their help text says so.
- The layout check cannot size 168 visual blocks before rendering.

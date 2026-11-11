# ADR-001 Canonical animation IR

**Status:** Accepted. The compiler and renderer use the v1 scene format.

## Context and problem

The editor, saved projects, and AI adapters share graph and timeline JSON. The compiler previously created private dataclasses while reading the graph directly and resolved input handles a second time during emission. The intermediate state could not be exported, checked on import, or hashed as a scene contract.

## Decision

Introduce `m2m.ir.v1` with Pydantic models for nodes, typed wire endpoints, timed events, renderer capabilities, and supported constraints. Normalize every existing graph at the compiler boundary. The existing validator remains authoritative for registry, parameter, type, and schedule rules. Manim lowering reads the normalized IR and validator-derived analysis.

Canonical bytes use sorted JSON object keys and UTF-8. Nodes sort by ID and events by start time and node ID. Wire order is retained within a receiving port because `Succession` and other components rely on it. Missing legacy event IDs derive from their animation node IDs. The SHA-256 digest includes the selected project and scene identity when supplied. Editor layout lives in project JSON and is outside the execution format.

`POST /api/graphs/ir` exports the validated contract and digest. `POST /api/ir/compile` revalidates imported IR against the registry and rejects forged metadata. The OpenAPI schema exposes the IR without changing the existing frontend graph request.

## Alternatives and consequences

Keeping compiler dataclasses alone would avoid a migration but leave the execution contract implicit. Replacing project JSON in the database would mix execution concerns with editor layout and force a wider migration. The boundary adapter preserves stored documents, existing public requests, and the existing Manim renderer. It recomputes derived validator state on import.

## Failure modes and compatibility

Unknown versions fail schema validation. Unsupported components, invalid ports, and invalid schedules return structured diagnostics. Imported renderer and port metadata must match the registry-derived representation. The initial constraint describes the existing point-on-curve binding. Independent user-defined constraints, resource conflicts, and asset references belong to later phases.

## Migration, verification, and rollback

The adapter converts project version `1.0.0` in memory. There is no database rewrite. The regression suite loads every bundled project, serializes and reloads the IR, and compares emitted source against the pre-migration hash. Other tests cover canvas-independent hashing, invalid components, and forged types. Existing project files can still be opened by the prior compiler if the new endpoints and internal lowering change are reverted.

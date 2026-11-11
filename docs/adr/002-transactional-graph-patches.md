# ADR-002 Transactional graph patches

**Status:** Accepted for editor graph, timeline, and scene settings. Explicit constraint edits follow the constraint engine.

## Context and problem

Generation and repair returned validated graphs, but the editor replaced its current scene immediately. Users could not preview or reject a change, and the database had no record of accepted proposals.

## Decision

Use `m2m.patch.v1` as the review contract. Convert the existing provider response into bounded operations on nodes, parameter maps, ordered connections, timeline events, and scene settings. Keep existing node positions during repair. Use a SHA-256 fingerprint of the base scene snapshot, including its editor layout, and bind the patch to its project and scene. The server applies the operations to an isolated candidate, validates canonical IR, and compiles it before review.

The editor shows the diff and can request a Manim still from the candidate. Reject discards the proposal. Apply edits the draft in one undo step. Apply and save revision is available when the scene has a saved base. It checks the stored scene fingerprint and project timestamp, then changes the project and inserts the revision in one database transaction. History records the approved operations, previous accepted revision, base fingerprint, resulting IR digest, and a scene snapshot. Project deletion cascades to its revision records.

## Alternatives and consequences

Storing model-generated replacement graphs would hide the intended change and make concurrent edits hard to detect. A three-way merge would accept more edits but needs explicit rules for node and wire changes. The initial policy rejects any stale base and keeps the editor's current state. Existing provider routes remain available for callers and the editor uses the new proposal route.

## Failure modes and verification

Unknown operations fail the patch schema. Missing references and invalid schedules fail the same validator as manual compilation. A stale or different scene returns HTTP 409. For saved scenes, the database compare-and-set prevents a concurrent accepted proposal from replacing the updated project. No project update is committed if recording its revision fails. Tests cover proposal staging, rejected stale snapshots, accepted lineage, SQLite migration, browser preview, and undo.

## Migration and rollback

Alembic revision `20261111_0003` adds the revision table. SQLite development uses metadata creation for the additive table. Existing project JSON stays readable. Reverting the application can leave the table intact for recovery. Downgrading the migration removes revision history, so preserve a backup before doing so.

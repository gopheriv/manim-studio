# Intelligence engine baseline and implementation stages

The inspected workspace contains 320 registered IDs, including one compatibility alias, and 15 bundled projects. The baseline used Windows with Python 3.14.4, Node 22.22.2, FastAPI 0.162.2, Pydantic 2.13.3, and ManimCE 0.21.0. `python -m pytest -q` passed 141 tests and 660 subtests. `npm test` passed 40 tests. The production build succeeded with a Vite warning about large chunks. Manim, FFmpeg, and LaTeX tooling were available. Docker was absent from the local PATH, so container inspection covered configuration and path behavior rather than running Compose.

The workspace's Git branch has no commits and the source files appear as untracked. Changes are made in place and no Git reset, staging, or history operation is needed.

| Stage | Existing evidence | Gap and next acceptance condition |
| --- | --- | --- |
| Canonical scene | Project JSON, typed ports, deterministic Manim lowering, engine adapter | Export and recompile versioned IR. Prove stable hashing and exact compatibility with all 15 bundled sources. |
| Transactional changes | Provider schemas, graph validation, client undo and redo | Stage changes for review, reject stale bases, apply atomically, and record project revision lineage. |
| Temporal semantics | Shared-start groups, sequence, staggered starts, and repeats | Model explicit temporal dependencies and safe property composition. Verify partial overlaps, lifetimes, and source-mapped conflicts. |
| Mathematical verification | Restricted AST grammar, dimensional ports, analytic motion | Verify supported symbolic, geometric, and physical claims under explicit assumptions. Report inconclusive results separately. |
| Knowledge and AI | BM25, optional Qdrant, versioned evidence, and provider adapters | Add typed relationships, corrective retrieval, and multilingual ranking benchmarks. Validate structured patches before review. |
| Preview and render | Actual Manim stills and MP4s, job limits, local and S3 artifacts | Add approximate state evaluation with capability fallback, dependency-aware keys, artifact manifests, and source-mapped diagnostics. |
| Visual assessment | Browser and decoded-frame regression fixtures | Run deterministic visual checks at meaningful times. Add optional vision findings and bounded, reviewable repair. |
| Hosted readiness | SQLite and PostgreSQL support, migrations, Celery and Redis definitions, container restrictions | Exercise deployed isolation, authorization, rate limits, crash recovery, and rollback in an appropriate environment. |
| Distributed inference | Optional provider boundary | A distributed serving benchmark is conditional on a measured workload that justifies it. |

The Examples route used an absolute ancestor depth that does not exist in the Docker layout. The API and retrieval index now share a locator for the two layouts. The regression creates the flattened container filesystem layout locally.

The first implementation stage keeps existing project storage and compiler entry points. The IR follows the current feature set and records the existing point-on-curve constraint and explicit sequence dependencies. [ADR-001](adr/001-canonical-animation-ir.md)

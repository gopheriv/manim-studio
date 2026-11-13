# ADR-006 Typed retrieval dependencies

**Status** Accepted for component search and graph generation.

The component registry defines input and output handles, port types, capability requirements, engine compatibility, and compiler operations. A model can receive a relevant block from search and still lack a compatible provider for one of its inputs. The previous generation endpoint filled some of those gaps with local rules that did not appear in its returned evidence.

Exact registry IDs and names rank before BM25 or fused matches. Each result must pass the declared Manim version filter as well as any request filters. Dependency expansion uses the same type and capability rules as graph validation. It processes required ports before optional ones, prefers foundational providers, and reuses a compatible component in the current scene or candidate list. Generic Mobject inputs draw from scene context or retrieved objects. Optional ports remain optional. A function graph can still use its compiler defaults when no axes are connected.

Expanded search exposes compatible source component IDs and output handles under `dependencies`. These describe port compatibility. They do not establish that a particular graph has valid object lifetimes, ordering, or acyclic dependencies. Category and tag filters still constrain the top-level search results. Dependency descriptions can refer to components in other categories that support the requested Manim version.

Generation sends at most 24 candidate definitions and 24 distinct evidence records. It includes exact port metadata, the compatible handles available to the proposal, and the supported Manim versions. Workflow companions such as Create remain explicit. Each expanded candidate can cite its registry definition, and proposals store the IDs of the records sent to the provider. The compiler validates the resulting graph before it can enter review.

The API adds `includeDependencies`, `matchKind`, and `dependencies` without a schema or storage migration. Existing callers can omit `includeDependencies` for ranked search. The editor opts in and identifies results added as inputs. Offline BM25 and optional dense retrieval share the expansion path. If the budget or version filter excludes all compatible providers, the result exposes that gap instead of creating a replacement component ID. Plain ranked search remains available if expansion needs to be disabled in the editor.

Verification covers exact registry lookup with an empty document index, compatible axes and version filtering, a typed kinematics proposal with preserved evidence IDs, rejection of an out-of-catalog model response, and adding an input from local search in Chromium.

# Performance phases 1–3: review bundle

This draft contains the phase-only source changes in [phases-1-3.patch](phases-1-3.patch) and the three measured reports. No Phase 4 changes or prerequisite commits are included.

The exact patch was checked against local commit 775a75b685f93a9311fafff5c32b43ebdb6e23cd. GitHub main does not contain that local baseline, and the patch does not apply cleanly to main. Merging this documentation-only branch would **not** deploy the improvements. A separate backport, or a separately approved publication of the necessary baseline commits, is required for a merge-ready branch.

For a checkout that already contains the local baseline, run git apply --check <path-to-phases-1-3.patch> in a separate worktree to validate applicability before applying it.

- [Phase 1: fingerprints, caches, and preview frames](PERFORMANCE_PHASE_1.md)
- [Phase 2: editor playback, project drafts, and bundles](PERFORMANCE_PHASE_2.md)
- [Phase 3: live stage evaluation and render updates](PERFORMANCE_PHASE_3.md)

"""Reject a catalog release in which any block is not fully presented in the editor.

The gate is about quality, not quantity: every block needs an icon, a node-card summary and, for each parameter,
a label, a help sentence, a group and a control that fits its type. The block count is reported, never required.
"""

from ..pipeline.visual_twin import unsized_components
from ..registry import COMPONENTS, qualifying_component_count
from .presentation import presentation_issues


def main() -> int:
    issues = presentation_issues(COMPONENTS)
    parameters = sum(len(component["parameters"]) for component in COMPONENTS)
    print(f"Catalog: {len(COMPONENTS)} blocks ({qualifying_component_count()} distinct operations), {parameters} parameters.")
    print(f"Layout check: {len(unsized_components())} visual blocks cannot be sized before rendering (information only).")
    if issues:
        print(f"Catalog release blocked: {len(issues)} presentation gap(s).")
        for issue in issues[:50]:
            print(f"  - {issue}")
        if len(issues) > 50:
            print(f"  ... and {len(issues) - 50} more")
        return 1
    print("Catalog release passed: every block has an icon and summary, and every parameter a label, help, group and control.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

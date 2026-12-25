"""Reject a catalog release in which any block is not fully presented in the editor.

The gate is about quality, not quantity: every block needs an icon, a node-card summary and, for each parameter,
a label, a help sentence, a group and a control that fits its type. The block count is reported, never required.
"""

from ..pipeline.visual_twin import unsized_components
from ..registry import COMPONENTS, qualifying_component_count
from .capabilities import all_capabilities, draws
from .presentation import presentation_issues

FIELDS = {
    "dimension": {"2d", "3d", "both"}, "requiresTex": {True, False}, "opengl": {True, False},
    "previewSupport": {"exact", "approximate", "native"}, "stageEditable": {True, False},
    "placement": {"free", "anchored", "fixed"}, "costHint": {"fast", "moderate", "heavy"},
}


def capability_issues() -> list[str]:
    return [f"{block_id}: capability {name} is {values.get(name)!r}"
            for block_id, values in all_capabilities().items() for name, allowed in FIELDS.items()
            if values.get(name) not in allowed]


def capability_summary() -> str:
    known = all_capabilities()
    visual = [known[component["id"]] for component in COMPONENTS if draws(component)]
    shown = sum(item["previewSupport"] != "native" for item in visual)
    return (f"Capabilities: Fast geometry shows {shown} of {len(visual)} visual blocks, "
            f"{sum(bool(item['stageEditable']) for item in visual)} can be edited on the stage, "
            f"{sum(bool(item['requiresTex']) for item in known.values())} need LaTeX, "
            f"{sum(item['dimension'] == '3d' for item in known.values())} make a scene 3D, "
            f"{sum(item['costHint'] == 'heavy' for item in known.values())} are heavy to draw.")


def main() -> int:
    issues = presentation_issues(COMPONENTS) + capability_issues()
    parameters = sum(len(component["parameters"]) for component in COMPONENTS)
    print(f"Catalog: {len(COMPONENTS)} blocks ({qualifying_component_count()} distinct operations), {parameters} parameters.")
    print(f"Layout check: {len(unsized_components())} visual blocks cannot be sized before rendering (information only).")
    print(capability_summary())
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

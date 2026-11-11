from __future__ import annotations

from typing import Any

from app.registry import COMPONENT_BY_ID
from app.schemas import NodeGraph, SceneConfig, TimelineEvent


def object_fixture(component: dict[str, Any], *, providers: dict[str, str] | None = None) -> tuple[NodeGraph, list[TimelineEvent], SceneConfig]:
    """Build a minimal executable graph for a block that emits a mobject."""
    nodes: list[dict[str, Any]] = [
        {"id": "result", "componentId": component["id"]},
        {"id": "show_result", "componentId": "animation.create"},
    ]
    edges: list[dict[str, Any]] = [
        {"id": "result-to-show", "source": "result", "target": "show_result"},
    ]
    timeline = [TimelineEvent.model_validate({"nodeId": "show_result", "start": 0.25, "duration": 0.25})]

    def attach_inputs(target_id: str, definition: dict[str, Any], *, show_providers: bool) -> None:
        selected = (providers or {}) if target_id == "result" else {}
        if definition["kind"] == "mechanics_quantity_arrow" and not selected:
            selected = {"force": "physics.force"}
        elif definition["kind"] == "mechanics_kinematics_time_plot":
            selected = {"velocity": "physics.velocity", "acceleration": "physics.acceleration", **selected}
        for port in (item for item in definition["inputs"] if item.get("required") or item["id"] in selected):
            label = port["label"].casefold()
            capabilities = set(port.get("requiresCapabilities", []))
            if port["id"] in selected:
                provider_id = selected[port["id"]]
            elif "three_dimensional_axes" in capabilities:
                provider_id = "three_d.axes"
            elif "three_dimensional_point" in capabilities:
                provider_id = "three_d.point"
            elif "three_dimensional_vector" in capabilities:
                provider_id = "three_d.vector"
            elif "three_dimensional_curve" in capabilities:
                provider_id = "three_d.parametric_curve"
            elif "height_surface" in capabilities:
                provider_id = "three_d.height_surface"
            elif "coordinate_system" in capabilities or "two_dimensional_axes" in capabilities:
                provider_id = "geometry.axes"
            elif "polar_coordinate_system" in capabilities:
                provider_id = "plot.polar_plane"
            elif "number_line" in capabilities:
                provider_id = "plot.number_line"
            elif "matchable_equation" in capabilities:
                provider_id = "typography.math_terms"
            elif "network_graph" in capabilities:
                provider_id = "network.graph"
            elif port["type"] == "tracker":
                provider_id = "reactive.scalar_tracker"
            elif port["type"] == "scene":
                provider_id = "scene.create"
            elif port["type"] == "mass":
                provider_id = "physics.mass"
            elif port["type"] == "force":
                provider_id = "physics.force"
            elif port["type"] == "velocity":
                provider_id = "physics.velocity"
            elif port["type"] == "impulse":
                provider_id = "physics.impulse"
            elif port["type"] == "energy":
                provider_id = "physics.kinetic_energy" if port["id"] == "kinetic" else "physics.potential_energy"
            elif port["type"] == "algebra_vector":
                provider_id = "algebra.vector_value"
            elif port["type"] == "algebra_matrix":
                provider_id = "algebra.matrix_value"
            elif definition["kind"].startswith("binding_") and port["type"] == "mobject":
                provider_id = "geometry.dot"
            elif "graph" in label:
                provider_id = "geometry.function_graph"
            elif "line" in label:
                provider_id = "geometry.line"
            elif port["type"] == "mobject":
                provider_id = "geometry.circle"
            else:
                raise AssertionError(f"No fixture provider for {definition['id']} input {port['id']} ({port['type']})")

            provider = COMPONENT_BY_ID[provider_id]
            provider_port = next(
                item for item in provider["outputs"]
                if item["type"] == port["type"]
                and capabilities.issubset(set(item.get("capabilities", [])))
            )
            count = 2 if port.get("multiple") else 1
            for index in range(count):
                source_id = f"{target_id}_provider_{port['id']}_{index}"
                selected_provider_id = provider_id
                if count > 1 and index > 0 and port["type"] == "mobject" and not capabilities:
                    selected_provider_id = "geometry.square"
                    provider_port = next(
                        item for item in COMPONENT_BY_ID[selected_provider_id]["outputs"]
                        if item["type"] == port["type"]
                    )
                provider_node = {"id": source_id, "componentId": selected_provider_id}
                if port["type"] == "algebra_vector" and port["id"] in {"right", "direction", "rhs"}:
                    provider_node["parameters"] = {"coordinates": [0.5, 1.5]}
                if port["type"] == "algebra_matrix" and port["id"] == "right":
                    provider_node["parameters"] = {"entries": [[1, 0], [1, 2]]}
                if selected_provider_id == "geometry.dot" and definition["kind"].startswith("binding_"):
                    position = {"first": [-1, 0], "second": [2, 0.75], "point": [0.5, 0.5], "reference": [1, 0]}.get(port["id"], [0, 0])
                    provider_node["parameters"] = {"x": position[0], "y": position[1]}
                if port["type"] == "tracker" and definition["kind"].startswith("binding_"):
                    provider_node["parameters"] = {"value": 0.2}
                if port["type"] == "force" and count > 1:
                    provider_node["parameters"] = {"x": 3 if index == 0 else -2, "y": 1 if index == 0 else 2}
                if port["id"] == "velocity_b":
                    provider_node["parameters"] = {"x": -1.5, "y": 0}
                if definition["kind"] in {"angle_marker", "right_angle_marker"} and port["id"] == "line2":
                    provider_node["parameters"] = {"start": [0, -2], "end": [0, 2]}
                nodes.append(provider_node)
                edges.append({
                    "id": f"{source_id}-to-result", "source": source_id, "target": target_id,
                    "sourceHandle": provider_port["id"], "targetHandle": port["id"],
                })
                selected_provider = COMPONENT_BY_ID[selected_provider_id]
                attach_inputs(source_id, selected_provider, show_providers=False)
                if show_providers and any(item["type"] == "mobject" for item in selected_provider["outputs"]):
                    show_id = f"show_{source_id}"
                    nodes.append({"id": show_id, "componentId": "animation.create"})
                    edges.append({"id": f"{source_id}-to-{show_id}", "source": source_id, "target": show_id})
                    timeline.append(TimelineEvent.model_validate({"nodeId": show_id, "start": 0, "duration": 0.25}))
                if ((definition["kind"].startswith("binding_") and (port["type"] == "tracker" or selected_provider_id == "geometry.dot"))
                        or (definition["kind"].startswith("mechanics_") and port["type"] == "tracker")):
                    tracker = port["type"] == "tracker"
                    action_id = f"move_{source_id}"
                    nodes.append({"id": action_id, "componentId": "animation.animate_tracker" if tracker else "animation.shift",
                                  "parameters": {"target_value": 3.0 if definition["kind"] == "binding_riemann_rectangles" else 0.8} if tracker else {"x": 0.6, "y": 0.3}})
                    handle = "tracker" if tracker else "object"
                    edges.append({"id": f"{source_id}-to-{action_id}", "source": source_id, "target": action_id,
                                  "sourceHandle": handle, "targetHandle": handle})
                    timeline.append(TimelineEvent.model_validate({"nodeId": action_id, "start": 0.5, "duration": 0.5}))


    attach_inputs("result", component, show_providers=True)

    return (
        NodeGraph.model_validate({"nodes": nodes, "edges": edges}),
        timeline,
        SceneConfig(),
    )


def execute_construct_without_render(code: str, *, sample: Any = None) -> Any:
    """Run generated Manim code and animations without writing an MP4."""
    from manim import tempconfig

    with tempconfig({"renderer": "cairo"}):
        namespace: dict[str, Any] = {}
        exec(compile(code, "<generated-manim-fixture>", "exec"), namespace)
        scene = namespace["GeneratedScene"]()

        def play(*animations: Any, **kwargs: Any) -> None:
            if scene.compile_animation_data(*animations, **kwargs) is None:
                return
            scene.begin_animations()
            if sample is not None:
                scene.update_to_time(scene.duration / 4)
                sample(scene)
            scene.update_to_time(scene.duration / 2)
            scene.update_to_time(scene.duration)
            for animation in scene.animations:
                animation.finish()
                animation.clean_up_from_scene(scene)
            scene.update_mobjects(0)

        scene.play = play  # type: ignore[method-assign]
        scene.wait = lambda duration: scene.update_mobjects(duration)  # type: ignore[method-assign]
        scene.construct()
    return scene

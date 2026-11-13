"""Typed retrieval relationships derived from the compiler's component registry."""
from __future__ import annotations

from collections import defaultdict, deque
from typing import Any

from ..registry import COMPONENT_BY_ID, missing_port_capabilities
from ..schemas import CompatibleOutput, InputDependency


def supports_manim(component: dict[str, Any], version: str | None) -> bool:
    supported = component.get("supportedManimVersions", ())
    return not version or version in supported


class ComponentDependencies:
    def __init__(self, components: dict[str, dict[str, Any]]) -> None:
        self.components = components
        self.outputs: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
        # Prefer foundational providers when no provider already matches the
        # request. A transform with required inputs cannot supply a root value.
        ordered = sorted(components.values(), key=lambda entry: (
            bool(entry.get("compatibilityAliasOf")),
            sum(port["required"] for port in entry["inputs"]), entry["id"],
        ))
        for component in ordered:
            for port in component["outputs"]:
                self.outputs[port["type"]].append((component["id"], port))

    def providers(self, input_port: dict[str, Any], version: str | None) -> list[CompatibleOutput]:
        return [
            CompatibleOutput(componentId=component_id, portId=output["id"])
            for component_id, output in self.outputs.get(input_port["type"], ())
            if supports_manim(self.components[component_id], version)
            and not missing_port_capabilities(output, input_port)
        ]

    def describe(self, component_id: str, version: str | None,
                 preferred: tuple[str, ...] = (), *, selected_only: bool = False) -> list[InputDependency]:
        preference = {item: rank for rank, item in enumerate(preferred)}
        dependencies = []
        for port in self.components[component_id]["inputs"]:
            providers = self.providers(port, version)
            if selected_only:
                providers = [provider for provider in providers if provider.component_id in preference]
            providers.sort(key=lambda provider: preference.get(provider.component_id, len(preference)))
            dependencies.append(InputDependency(
                portId=port["id"], dataType=port["type"], required=port["required"], multiple=port["multiple"],
                requiredCapabilities=port.get("requiresCapabilities", []), providers=providers[:6],
            ))
        return dependencies

    def expand(self, seeds: list[str], limit: int, version: str | None, *,
               existing: tuple[str, ...] = (), allowed: set[str] | None = None) -> list[str]:
        """Return the selected IDs in order, appending at most one provider per port."""
        selected = dict.fromkeys(seeds[:limit])
        available = set(existing) | set(selected)
        required: deque[tuple[str, dict[str, Any]]] = deque()
        optional: deque[tuple[str, dict[str, Any]]] = deque()

        def enqueue(component_id: str) -> None:
            for port in self.components[component_id]["inputs"]:
                # A generic Mobject input has no useful default. Use the scene
                # or retrieved objects for these ports rather than picking one arbitrarily.
                if port["type"] == "mobject" and not port.get("requiresCapabilities"):
                    continue
                (required if port["required"] else optional).append((component_id, port))

        for component_id in selected:
            enqueue(component_id)
        while (required or optional) and len(selected) < limit:
            consumer, port = (required or optional).popleft()
            # A provider that requires its own type cannot satisfy the
            # dependency on its own. This includes chains of scene settings.
            providers = [
                source.component_id for source in self.providers(port, version)
                if source.component_id != consumer
                and not any(item["required"] and item["type"] == port["type"]
                            for item in self.components[source.component_id]["inputs"])
            ]
            if any(item in available for item in providers):
                continue
            provider = next((item for item in providers if allowed is None or item in allowed), None)
            if provider is not None:
                selected[provider] = None
                available.add(provider)
                enqueue(provider)
        return list(selected)


component_dependencies = ComponentDependencies(COMPONENT_BY_ID)

"""Registered components, bundled examples and the saved-graph library."""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Response, status

from ..api_support import animation_engine, parse_saved_component_id
from ..bundled_examples import examples_directory
from ..catalog.capabilities import with_capabilities
from ..registry import COMPONENT_BY_ID, list_components
from ..retrieval.knowledge import knowledge_index
from ..saved_components import delete_component as delete_saved_component
from ..saved_components import get_component as get_saved_component
from ..saved_components import list_components as list_saved_components
from ..saved_components import save_component as persist_saved_component
from ..saved_components import unknown_macro_parts
from ..schemas import (
    ProjectDocument,
    SavedComponentCreate,
    SavedComponentDocument,
    SavedComponentSummary,
)

router = APIRouter()


@router.get("/api/components")
def components(category: str | None = None) -> list[dict[str, object]]:
    return [with_capabilities(component) for component in list_components(category)]


@router.get("/api/examples", response_model=list[ProjectDocument])
def examples() -> list[ProjectDocument]:
    examples_root = examples_directory()
    if examples_root is None:
        raise HTTPException(status_code=503, detail="Bundled examples are unavailable.")
    try:
        return [
            ProjectDocument.model_validate(json.loads(path.read_text(encoding="utf-8")))
            for path in sorted(examples_root.glob("*.json"))
        ]
    except (OSError, json.JSONDecodeError, ValueError) as error:
        raise HTTPException(status_code=503, detail=f"Could not load bundled examples: {error}") from error


@router.get("/api/components/{component_id}")
def component(component_id: str) -> dict[str, object]:
    result = COMPONENT_BY_ID.get(component_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Component not found")
    return with_capabilities(result)


@router.get("/api/library/components", response_model=list[SavedComponentSummary])
def saved_components() -> list[SavedComponentDocument]:
    return list_saved_components()


@router.post("/api/library/components", response_model=SavedComponentDocument, status_code=status.HTTP_201_CREATED)
def create_saved_component(request: SavedComponentCreate) -> SavedComponentDocument:
    # An input that the reusable block passes on is connected where the block is used.
    passed_on = {(port.node_id, port.handle) for port in request.macro.inputs} if request.macro else set()
    issues = [issue for issue in animation_engine.validate(request.graph, request.timeline).issues
              if not (issue.code == "port.required" and (issue.node_id, issue.port_id) in passed_on)]
    issues += unknown_macro_parts(request)
    if issues:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in issues])
    component = persist_saved_component(request)
    knowledge_index.reload()
    return component


@router.get("/api/library/components/{component_id}", response_model=SavedComponentDocument)
def read_saved_component(component_id: str) -> SavedComponentDocument:
    component = get_saved_component(parse_saved_component_id(component_id))
    if component is None:
        raise HTTPException(status_code=404, detail="Saved component not found")
    return component


@router.delete("/api/library/components/{component_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_saved_component(component_id: str) -> Response:
    normalized_id = parse_saved_component_id(component_id)
    if not delete_saved_component(normalized_id):
        raise HTTPException(status_code=404, detail="Saved component not found")
    knowledge_index.reload()
    return Response(status_code=status.HTTP_204_NO_CONTENT)



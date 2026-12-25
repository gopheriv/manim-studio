from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select

from .db import session_scope
from .models import SavedComponentRecord
from .registry import COMPONENT_BY_ID
from .schemas import SavedComponentCreate, SavedComponentDocument, ValidationIssue


def _component_ids(document: SavedComponentDocument | SavedComponentCreate) -> list[str]:
    return list(dict.fromkeys(node.component_id for node in document.graph.nodes))


def _from_record(record: SavedComponentRecord) -> SavedComponentDocument:
    payload = dict(record.document)
    payload.setdefault("id", record.id)
    payload.setdefault("schemaVersion", record.schema_version)
    payload.setdefault("name", record.name)
    payload.setdefault("description", record.description)
    payload.setdefault("tags", record.tags)
    payload.setdefault("createdAt", record.created_at)
    payload.setdefault("updatedAt", record.updated_at)
    payload.setdefault("componentIds", list(dict.fromkeys(
        node["componentId"] for node in payload["graph"]["nodes"]
    )))
    return SavedComponentDocument.model_validate(payload)


def save_component(component: SavedComponentCreate) -> SavedComponentDocument:
    now = datetime.now(UTC)
    component_id = str(uuid4())
    payload = component.model_dump(mode="json", by_alias=True)
    payload.update({
        "id": component_id,
        "schemaVersion": "1.0.0",
        "componentIds": _component_ids(component),
        "createdAt": now.isoformat(),
        "updatedAt": now.isoformat(),
    })
    record = SavedComponentRecord(
        id=component_id,
        schema_version="1.0.0",
        name=component.name,
        description=component.description,
        tags=component.tags,
        document=payload,
        created_at=now,
        updated_at=now,
    )
    with session_scope() as session:
        session.add(record)
    return SavedComponentDocument.model_validate(payload)


def unknown_macro_parts(component: SavedComponentCreate) -> list[ValidationIssue]:
    """Parameters and ports that a reusable block shows although its inner blocks do not have them."""
    if component.macro is None:
        return []
    definitions = {node.id: COMPONENT_BY_ID.get(node.component_id) for node in component.graph.nodes}
    issues = []
    for part, items in (("parameters", component.macro.parameters), ("inputs", component.macro.inputs), ("outputs", component.macro.outputs)):
        for item in items:
            definition = definitions[item.node_id]
            if definition is None:
                continue  # Reported by the graph's own check.
            key = item.name if part == "parameters" else item.handle
            known = definition["parameters"] if part == "parameters" else {port["id"] for port in definition[part]}
            if key not in known:
                issues.append(ValidationIssue(code="macro.unknown_part", nodeId=item.node_id, message=f"{definition['name']} has no '{key}' to show as '{item.label}'."))
    return issues


def get_component(component_id: str) -> SavedComponentDocument | None:
    with session_scope() as session:
        record = session.get(SavedComponentRecord, component_id)
        return _from_record(record) if record else None


def list_components() -> list[SavedComponentDocument]:
    with session_scope() as session:
        records = session.scalars(select(SavedComponentRecord).order_by(
            SavedComponentRecord.updated_at.desc(), SavedComponentRecord.id,
        )).all()
        return [_from_record(record) for record in records]


def delete_component(component_id: str) -> bool:
    with session_scope() as session:
        record = session.get(SavedComponentRecord, component_id)
        if record is None:
            return False
        session.delete(record)
    return True

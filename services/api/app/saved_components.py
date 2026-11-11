from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select

from .db import session_scope
from .models import SavedComponentRecord
from .schemas import SavedComponentCreate, SavedComponentDocument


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
    now = datetime.now(timezone.utc)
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

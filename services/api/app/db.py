from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import URL, Engine, create_engine, event, inspect, text
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria
from sqlalchemy.pool import NullPool, StaticPool

from .account_context import account_id
from .models import Base, OwnedRecord

_engines: dict[str, Engine] = {}
_initialized: set[str] = set()
_engine_lock = threading.RLock()


class StudioSession(Session):
    """Apply account scope in one place for each fresh unit of work."""


@event.listens_for(StudioSession, "do_orm_execute")
def _scope_owned_queries(state: ORMExecuteState) -> None:
    owner = account_id.get()
    if owner is not None and (state.is_select or state.is_update or state.is_delete):
        state.statement = state.statement.options(with_loader_criteria(
            OwnedRecord, lambda row: row.owner_id == owner, include_aliases=True,
        ))


@event.listens_for(StudioSession, "before_flush")
def _own_new_records(session: StudioSession, _context, _instances) -> None:
    owner = account_id.get()
    if owner is not None:
        for record in session.new:
            if isinstance(record, OwnedRecord):
                record.owner_id = owner


def database_url() -> str | URL:
    configured = os.environ.get("DATABASE_URL", "").strip()
    if configured:
        return configured
    data_root = Path(os.environ.get("MANIM_STUDIO_DATA_DIR", "")).expanduser() if os.environ.get("MANIM_STUDIO_DATA_DIR") else Path(__file__).resolve().parents[3] / "data"
    data_root = data_root.resolve()
    data_root.mkdir(parents=True, exist_ok=True)
    return URL.create("sqlite+pysqlite", database=str(data_root / "manim_studio.db"))


def engine_for_url(url: str | URL | None = None) -> Engine:
    resolved_url = url or database_url()
    key = str(resolved_url)
    with _engine_lock:
        engine = _engines.get(key)
        if engine is None:
            backend = resolved_url.get_backend_name() if isinstance(resolved_url, URL) else resolved_url.split(":", 1)[0].split("+", 1)[0]
            engine_options: dict[str, object] = {"pool_pre_ping": True}
            if backend == "sqlite":
                engine_options["connect_args"] = {"check_same_thread": False}
                is_memory_database = str(resolved_url).endswith(":memory:")
                engine_options["poolclass"] = StaticPool if is_memory_database else NullPool
            engine = create_engine(resolved_url, **engine_options)
            if backend == "sqlite":
                @event.listens_for(engine, "connect")
                def _enable_sqlite_foreign_keys(connection, _record) -> None:
                    cursor = connection.cursor()
                    cursor.execute("PRAGMA foreign_keys=ON")
                    cursor.close()
            _engines[key] = engine
        if key not in _initialized:
            if engine.dialect.name == "sqlite" and os.environ.get("MANIM_STUDIO_AUTO_CREATE_SCHEMA", "true").lower() in {"1", "true", "yes"}:
                Base.metadata.create_all(engine)
                # Existing development databases may predate Alembic. Preserve their
                # rows and leave ownership unset until an administrator assigns it.
                with engine.begin() as connection:
                    connection.exec_driver_sql("BEGIN IMMEDIATE")
                    for table in Base.metadata.sorted_tables:
                        if "owner_id" not in table.c:
                            continue
                        if not any(column["name"] == "owner_id" for column in inspect(connection).get_columns(table.name)):
                            connection.exec_driver_sql(
                                f"ALTER TABLE {table.name} ADD COLUMN owner_id VARCHAR(36) REFERENCES accounts(id)"
                            )
                            connection.exec_driver_sql(f"CREATE INDEX ix_{table.name}_owner_id ON {table.name}(owner_id)")
            _initialized.add(key)
        return engine


@contextmanager
def session_scope() -> Iterator[Session]:
    with StudioSession(engine_for_url(), expire_on_commit=False) as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise


def database_is_ready() -> bool:
    with engine_for_url().connect() as connection:
        connection.execute(text("SELECT 1"))
    return True

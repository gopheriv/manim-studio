"""SQLAlchemy 2.x engine registry, account-scoped sessions, pool hardening, and lifecycle helpers."""
from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import URL, Engine, create_engine, event, inspect, text
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria
from sqlalchemy.pool import NullPool, StaticPool

from .account_context import account_id
from .config import get_settings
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
        state.statement = state.statement.options(
            with_loader_criteria(OwnedRecord, lambda row: row.owner_id == owner, include_aliases=True)
        )


@event.listens_for(StudioSession, "before_flush")
def _own_new_records(session: StudioSession, _context, _instances) -> None:
    owner = account_id.get()
    if owner is not None:
        for record in session.new:
            if isinstance(record, OwnedRecord):
                record.owner_id = owner


def database_url() -> str | URL:
    settings = get_settings()
    if settings.database.url:
        return settings.database.url
    data_root = settings.data_dir.resolve()
    data_root.mkdir(parents=True, exist_ok=True)
    return URL.create("sqlite+pysqlite", database=str(data_root / "manim_studio.db"))


def _build_engine_options(resolved_url: str | URL, backend: str) -> dict[str, object]:
    settings = get_settings().database
    engine_options: dict[str, object] = {"pool_pre_ping": True}
    if backend == "sqlite":
        engine_options["connect_args"] = {"check_same_thread": False, "timeout": 15}
        is_memory_database = str(resolved_url).endswith(":memory:")
        engine_options["poolclass"] = StaticPool if is_memory_database else NullPool
    else:
        engine_options.update(
            pool_size=settings.pool_size,
            max_overflow=settings.max_overflow,
            pool_recycle=settings.pool_recycle_seconds,
            pool_timeout=settings.pool_timeout_seconds,
        )
        if backend.startswith("postgresql"):
            engine_options["connect_args"] = {"connect_timeout": settings.connect_timeout_seconds}
    return engine_options


def engine_for_url(url: str | URL | None = None) -> Engine:
    resolved_url = url or database_url()
    key = str(resolved_url)
    with _engine_lock:
        engine = _engines.get(key)
        if engine is None:
            backend = (
                resolved_url.get_backend_name()
                if isinstance(resolved_url, URL)
                else resolved_url.split(":", 1)[0].split("+", 1)[0]
            )
            engine = create_engine(resolved_url, **_build_engine_options(resolved_url, backend))
            if backend == "sqlite":
                is_memory = str(resolved_url).endswith(":memory:")

                @event.listens_for(engine, "connect")
                def _configure_sqlite(connection, _record, *, memory: bool = is_memory) -> None:
                    cursor = connection.cursor()
                    cursor.execute("PRAGMA foreign_keys=ON")
                    cursor.execute("PRAGMA busy_timeout=5000")
                    if not memory:
                        cursor.execute("PRAGMA journal_mode=WAL")
                        cursor.execute("PRAGMA synchronous=NORMAL")
                    cursor.close()

            _engines[key] = engine
        if key not in _initialized:
            if engine.dialect.name == "sqlite" and get_settings().database.auto_create_schema:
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


def dispose_engines() -> None:
    """Dispose all cached SQLAlchemy engines cleanly during shutdown."""
    with _engine_lock:
        engines = list(_engines.values())
        _engines.clear()
        _initialized.clear()
    for engine in engines:
        engine.dispose()


@contextmanager
def session_scope() -> Iterator[Session]:
    with StudioSession(engine_for_url(), expire_on_commit=False) as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise


def get_db_session() -> Iterator[Session]:
    """FastAPI dependency yielding a transactional account-scoped SQLAlchemy session."""
    with session_scope() as session:
        yield session


def database_is_ready() -> bool:
    with engine_for_url().connect() as connection:
        connection.execute(text("SELECT 1"))
    return True

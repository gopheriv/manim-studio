"""Disposable SQLite pool lifecycle tests; every simultaneous physical connection keeps its own safeguards."""
from __future__ import annotations

import multiprocessing
import sqlite3.dbapi2
from contextlib import ExitStack

import pytest
from sqlalchemy import URL
from sqlalchemy.exc import IntegrityError, TimeoutError
from sqlalchemy.pool import QueuePool, StaticPool

from app import db
from app.config import reset_settings_cache


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    url = URL.create("sqlite+pysqlite", database=str(tmp_path / "pool.sqlite"))
    monkeypatch.setenv("DATABASE_URL", str(url))
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MANIM_STUDIO_AUTO_CREATE_SCHEMA", "false")
    monkeypatch.setenv("MANIM_STUDIO_DB_POOL_SIZE", "1")
    monkeypatch.setenv("MANIM_STUDIO_DB_MAX_OVERFLOW", "1")
    monkeypatch.setenv("MANIM_STUDIO_DB_POOL_TIMEOUT_SECONDS", "1")
    reset_settings_cache()
    yield url
    db.dispose_engines()


def test_file_pool_wal_once_and_constraints_per_physical_connection(isolated_db, monkeypatch):
    operations = []
    original = sqlite3.dbapi2.connect

    def connect(*args, **kwargs):
        conn = original(*args, **kwargs)
        log = []
        operations.append(log)
        conn.set_trace_callback(log.append)
        return conn

    monkeypatch.setattr(sqlite3.dbapi2, "connect", connect)
    engine = db.engine_for_url(isolated_db)
    assert isinstance(engine.pool, QueuePool)
    with engine.begin() as connection:
        connection.exec_driver_sql("create table parent(id integer primary key)")
        connection.exec_driver_sql("create table child(pid integer references parent(id))")

    with ExitStack() as stack:
        first, second = [stack.enter_context(engine.connect()) for _ in range(2)]
        assert first.connection.driver_connection is not second.connection.driver_connection
        with pytest.raises(TimeoutError):
            engine.connect()
        for c in (first, second):
            for pragma, expected in [("foreign_keys", 1), ("synchronous", 1), ("busy_timeout", 5000), ("journal_mode", "wal")]:
                assert c.exec_driver_sql("PRAGMA " + pragma).scalar_one() == expected
            with pytest.raises(IntegrityError):
                c.exec_driver_sql("insert into child values(123)")
            c.rollback()
    for _ in range(4):
        with engine.connect() as c:
            assert c.exec_driver_sql("select 42").scalar_one() == 42
    assert len(operations) == 2
    assert sum(op.upper() == "PRAGMA JOURNAL_MODE=WAL" for log in operations for op in log) == 1
    db.dispose_engines()
    reopened = db.engine_for_url(isolated_db)
    assert reopened is not engine
    with reopened.connect() as c:
        assert c.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
    assert len(operations) == 3


@pytest.mark.parametrize("url", [
    "sqlite://", "sqlite:///:memory:", "sqlite:///file::memory:?cache=shared&uri=true",
    "sqlite:///file:shared-tests?mode=memory&cache=shared&uri=true",
])
def test_memory_database_uses_one_shared_connection(isolated_db, url):
    engine = db.engine_for_url(url)
    assert isinstance(engine.pool, StaticPool)
    with engine.begin() as c:
        c.exec_driver_sql("create table shared(id integer)")
        c.exec_driver_sql("insert into shared values(123)")
    with engine.connect() as c:
        assert c.exec_driver_sql("select id from shared").scalar_one() == 123
        assert c.exec_driver_sql("pragma foreign_keys").scalar_one() == 1


def _child_check(url, pipe):
    # TEMP tables are private to a physical SQLite connection, unlike the durable database.
    try:
        with db.engine_for_url(url).connect() as c:
            exists = c.exec_driver_sql("select count(*) from sqlite_temp_master where name='parent_only'").scalar_one()
            pipe.send((exists, c.exec_driver_sql("pragma foreign_keys").scalar_one()))
    finally:
        pipe.close()
        db.dispose_engines()


@pytest.mark.skipif("fork" not in multiprocessing.get_all_start_methods(), reason="requires a real POSIX fork")
def test_fork_reopens_physical_connection_and_keeps_parent_usable(isolated_db):
    engine = db.engine_for_url(isolated_db)
    with engine.begin() as c:
        c.exec_driver_sql("create temp table parent_only(id integer)")
    ctx = multiprocessing.get_context("fork")
    rx, tx = ctx.Pipe(duplex=False)
    child = ctx.Process(target=_child_check, args=(isolated_db, tx))
    child.start()
    tx.close()
    try:
        assert rx.poll(5) and rx.recv() == (0, 1)
        child.join(5)
        assert child.exitcode == 0
        with engine.connect() as c:
            assert c.exec_driver_sql("select count(*) from parent_only").scalar_one() == 0
    finally:
        rx.close()
        if child.is_alive():
            child.terminate()
            child.join()

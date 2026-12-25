"""Phase 4 upgrade paths use disposable databases only; JSON stays the source of truth."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import URL, create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.schema import CreateSchema, DropSchema

from app.db import dispose_engines, engine_for_url
from app.project_storage_schema import HISTORY_INDEX, INDEXES_V9

PREVIOUS = "20261217_0008"
NEW = "20261218_0009"
API = Path(__file__).resolve().parents[1]


def _config() -> Config:
    config = Config(str(API / "alembic.ini"))
    config.set_main_option("script_location", str(API / "migrations"))
    return config


@pytest.fixture
def db(tmp_path, monkeypatch):
    url = URL.create("sqlite+pysqlite", database=str(tmp_path / "isolated.db")).render_as_string(hide_password=False)
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MANIM_STUDIO_AUTO_CREATE_SCHEMA", "false")
    engine = create_engine(url)
    command.upgrade(_config(), PREVIOUS)
    try:
        yield url, engine
    finally:
        engine.dispose()
        dispose_engines()


def _seed(engine):
    docs = {
        "current": {"scenes": [{"id": "a"}, {"id": "b"}], "assets": [
            {"sizeBytes": 2**32 + 4}, {"sizeBytes": None}, {"sizeBytes": 13}, {}, {"size_bytes": 5}]},
        "empty": {"scenes": [], "assets": []},
        "legacy": {"graph": {"nodes": []}, "timeline": []},
    }
    with engine.begin() as c:
        c.exec_driver_sql("INSERT INTO accounts VALUES ('alice','alice','unused','2020-01-01',0)")
        for id_, document in docs.items():
            c.execute(text("""INSERT INTO projects(id,name,schema_version,document,created_at,updated_at,owner_id)
                        VALUES (:id,'demo','1.0.0',:doc,'2020-01-01','2020-01-01',:owner)"""),
                      {"id": id_, "doc": json.dumps(document), "owner": None if id_ == "legacy" else "alice"})
        c.exec_driver_sql("""INSERT INTO render_jobs
            (id,project_id,status,quality,created_at,updated_at,request_data,cancel_requested,logs_path,owner_id)
            VALUES ('job','current','succeeded','low','2020-01-01','2020-01-01','{}',0,'log','alice')""")
        c.exec_driver_sql("""INSERT INTO project_revisions
            (id, project_id, scene_id, base_revision, ir_digest, patch, scene_document, applied_at, owner_id)
            VALUES ('rev','current','a','base','ir','{}','{}','2020-01-01','alice')""")
    return docs


def _check(c, docs):
    rows = c.exec_driver_sql("SELECT id,document,asset_bytes,scene_count,owner_id FROM projects").all()
    assert {id_: (size, scenes, owner) for id_, _, size, scenes, owner in rows} == {
        "current": (2**32 + 22, 2, "alice"), "empty": (0, 1, "alice"), "legacy": (0, 1, None),
    }
    assert {id_: source for id_, source, *_ in rows} == {id_: json.dumps(d) for id_, d in docs.items()}
    assert c.exec_driver_sql("SELECT project_id,owner_id FROM render_jobs WHERE id='job'").one() == ("current", "alice")
    assert c.exec_driver_sql("SELECT project_id,owner_id FROM project_revisions WHERE id='rev'").one() == ("current", "alice")
    assert not c.exec_driver_sql("PRAGMA foreign_key_check").all()
    indexes = inspect(c).get_indexes("projects") + inspect(c).get_indexes("render_jobs")
    by_name = {i["name"]: i for i in indexes}
    assert set(INDEXES_V9) <= set(by_name)
    assert by_name[HISTORY_INDEX]["column_names"] == ["project_id", "created_at", "id"]
    assert by_name["ix_render_jobs_active_recovery"]["dialect_options"]["sqlite_where"] is not None


def test_upgrade_downgrade_reupgrade_preserve_documents_ownership_and_children(db):
    _, engine = db
    docs = _seed(engine)
    command.upgrade(_config(), NEW)
    with engine.connect() as c:
        _check(c, docs)
    command.downgrade(_config(), PREVIOUS)
    with engine.connect() as c:
        assert {p["name"] for p in inspect(c).get_columns("projects")}.isdisjoint({"scene_count", "asset_bytes"})
        old_indexes = {i["name"]: i for i in inspect(c).get_indexes("render_jobs")}
        assert old_indexes[HISTORY_INDEX]["column_names"] == ["project_id", "created_at"]
        assert not set(INDEXES_V9).intersection(old_indexes)
        assert c.exec_driver_sql("SELECT COUNT(*) FROM render_jobs").scalar_one() == 1
        assert c.exec_driver_sql("SELECT COUNT(*) FROM project_revisions").scalar_one() == 1
    command.upgrade(_config(), NEW)
    with engine.connect() as c:
        _check(c, docs)


def test_auto_create_upgrades_existing_db_without_revising_history(db, monkeypatch):
    url, engine = db
    docs = _seed(engine)
    monkeypatch.setenv("MANIM_STUDIO_AUTO_CREATE_SCHEMA", "true")
    with engine_for_url(url).connect() as c:
        _check(c, docs)
        assert c.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == PREVIOUS
    dispose_engines()
    with engine_for_url(url).connect() as c:
        _check(c, docs)
    # Later adopting versioned upgrades must not fail on duplicate columns or indexes.
    command.upgrade(_config(), NEW)
    with engine.connect() as c:
        _check(c, docs)


@pytest.mark.parametrize("bad", [-4, 2**63, "invalid"])
def test_invalid_asset_sizes_fail_atomically_instead_of_undercounting(db, bad):
    _, engine = db
    _seed(engine)
    with engine.begin() as c:
        c.execute(text("UPDATE projects SET document=:raw WHERE id='empty'"), {"raw": json.dumps({"assets": [{"sizeBytes": bad}]})})
    with pytest.raises(IntegrityError):
        command.upgrade(_config(), NEW)
    with engine.connect() as c:
        assert c.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == PREVIOUS
        assert {p["name"] for p in inspect(c).get_columns("projects")}.isdisjoint({"asset_bytes", "scene_count"})


def test_direct_counter_writes_reject_impossible_values_after_upgrade(db):
    _, engine = db
    _seed(engine)
    command.upgrade(_config(), NEW)
    for field, value in (("asset_bytes", -1), ("asset_bytes", 1.5), ("asset_bytes", "oops"),
                         ("scene_count", 0), ("scene_count", 1.5), ("scene_count", 2**31)):
        with pytest.raises(IntegrityError), engine.begin() as c:
            c.execute(text(f"UPDATE projects SET {field} = :val WHERE id = 'empty'"), {"val": value})
    with engine.connect() as c:
        assert c.exec_driver_sql("SELECT asset_bytes,scene_count FROM projects WHERE id='empty'").one() == (0, 1)


def test_postgresql_offline_upgrade_includes_projection_backfill_and_partial_index(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://test:unused@localhost/offline_only")
    config = _config()
    config.output_buffer = io.StringIO()
    command.upgrade(config, f"{PREVIOUS}:{NEW}", sql=True)
    sql = config.output_buffer.getvalue()
    assert "json_array_elements" in sql
    assert "WHERE status = 'queued' OR status = 'running'" in sql
    assert "status, updated_at, id" in sql
    assert "DROP TABLE" not in sql


def test_new_and_pre_alembic_development_workspaces_use_same_schema(tmp_path, monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_AUTO_CREATE_SCHEMA", "true")
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    for is_legacy in (False, True):
        db_file = tmp_path / ("old_unversioned.db" if is_legacy else "fresh.db")
        url = URL.create("sqlite+pysqlite", database=str(db_file)).render_as_string(hide_password=False)
        monkeypatch.setenv("DATABASE_URL", url)
        try:
            if is_legacy:
                # A pre-owner SQLite workspace with the original projects/render_jobs shape.
                command.upgrade(_config(), "20261109_0001")
                fixture = create_engine(url)
                try:
                    with fixture.begin() as c:
                        c.exec_driver_sql("DROP TABLE alembic_version")
                        c.execute(text("""INSERT INTO projects (id,name,schema_version,document,created_at,updated_at)
                            VALUES ('old','Legacy','1.0.0',:raw,'2020-01-01','2020-01-01')"""),
                                  {"raw": '{"assets": [{"sizeBytes": 61}], "graph": {"nodes":[]}}'})
                        c.exec_driver_sql("""INSERT INTO render_jobs
                            (id,project_id,status,quality,created_at,updated_at,request_data,cancel_requested,logs_path)
                            VALUES ('oldjob','old','succeeded','low','2020-01-01','2020-01-01','{}',0,'log')""")
                finally:
                    fixture.dispose()
            with engine_for_url(url).connect() as c:
                assert "alembic_version" not in inspect(c).get_table_names()
                cols = {p["name"] for p in inspect(c).get_columns("projects")}
                assert {"owner_id", "scene_count", "asset_bytes"} <= cols
                indexes = inspect(c).get_indexes("projects") + inspect(c).get_indexes("render_jobs")
                assert set(INDEXES_V9) <= {i["name"] for i in indexes}
                if is_legacy:
                    assert c.exec_driver_sql("SELECT owner_id,scene_count,asset_bytes FROM projects").one() == (None, 1, 61)
                    assert c.exec_driver_sql("SELECT owner_id,project_id FROM render_jobs").one() == (None, "old")
                assert not c.exec_driver_sql("PRAGMA foreign_key_check").all()
        finally:
            dispose_engines()


def test_postgres_populated_roundtrip_and_failed_upgrade_rollback(tmp_path, monkeypatch):
    """Opt in on a disposable server, using a fresh randomly named schema, never public."""
    target = os.environ.get("MANIM_STUDIO_TEST_POSTGRES_URL")
    if not target:
        pytest.skip("Set MANIM_STUDIO_TEST_POSTGRES_URL to a disposable PostgreSQL owner URL")
    owner_url = make_url(target)
    assert owner_url.get_backend_name() == "postgresql"
    schema = "p4_" + uuid4().hex
    scoped_url = owner_url.update_query_dict({"options": f"-csearch_path={schema}"})
    owner = create_engine(owner_url)
    scoped = create_engine(scoped_url)
    payload = {"assets": [{"size_bytes": 2**32 + 3}, {"sizeBytes": None}], "scenes": [{}, {}]}
    try:
        with owner.begin() as c:
            c.execute(CreateSchema(schema))
        try:
            monkeypatch.setenv("DATABASE_URL", scoped_url.render_as_string(hide_password=False))
            monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
            monkeypatch.setenv("MANIM_STUDIO_AUTO_CREATE_SCHEMA", "false")
            with scoped.connect() as c:
                assert c.exec_driver_sql("SELECT current_schema()").scalar_one() == schema
            command.upgrade(_config(), PREVIOUS)
            with scoped.begin() as c:
                c.exec_driver_sql("""INSERT INTO accounts (id,username,password_hash,created_at,disabled)
                    VALUES ('owner','alice','unused',now(),false)""")
                c.exec_driver_sql("""INSERT INTO projects(id,name,schema_version,document,created_at,updated_at,owner_id)
                    VALUES ('demo','demo','1.0.0','{"assets":[{"sizeBytes":-3}]}',now(),now(),'owner')""")
                c.exec_driver_sql("""INSERT INTO render_jobs
                    (id,owner_id,project_id,status,quality,created_at,updated_at,request_data,cancel_requested,logs_path)
                    VALUES ('job','owner','demo','queued','low',now(),now(),'{}',false,'log')""")
            with pytest.raises(DBAPIError):
                command.upgrade(_config(), NEW)
            with scoped.begin() as c:
                assert c.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == PREVIOUS
                assert "asset_bytes" not in {col["name"] for col in inspect(c).get_columns("projects")}
                c.execute(text("UPDATE projects SET document=CAST(:doc AS JSON) WHERE id='demo'"), {"doc": json.dumps(payload)})
            for pass_number in range(2):
                command.upgrade(_config(), NEW)
                with scoped.connect() as c:
                    assert c.exec_driver_sql("SELECT document,asset_bytes,scene_count,owner_id FROM projects").one() == (
                        payload, 2**32 + 3, 2, "owner",
                    )
                    assert c.exec_driver_sql("SELECT project_id,owner_id FROM render_jobs").one() == ("demo", "owner")
                for field, value in (("asset_bytes", -1), ("scene_count", 0)):
                    with pytest.raises(IntegrityError) as error, scoped.begin() as c:
                        c.execute(text(f"UPDATE projects SET {field}=:v WHERE id='demo'"), {"v": value})
                    assert error.value.orig.diag.constraint_name == f"ck_projects_{field}"
                if pass_number == 0:
                    command.downgrade(_config(), PREVIOUS)
                    with scoped.connect() as c:
                        assert "asset_bytes" not in {col["name"] for col in inspect(c).get_columns("projects")}
        finally:
            scoped.dispose()
            with owner.begin() as c:
                c.execute(DropSchema(schema, cascade=True))
    finally:
        owner.dispose()

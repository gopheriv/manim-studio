"""Migrate as the database owner, then give the API and render worker a role that can only read and write rows.

The Compose `migrate` service runs this on every deploy (`python -m app.provision_database`). It is idempotent:
each run re-asserts the role's attributes and password and grants on every existing table and sequence, so it
also repairs privileges after a restore made with `pg_restore --no-owner --no-privileges`.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url

from .db import database_url

API_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_APP_ROLE = "manim_app"
_ROLE_NAME = re.compile(r"[a-z_][a-z0-9_]{0,62}")


def migrate() -> None:
    config = Config(str(API_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(API_ROOT / "migrations"))
    command.upgrade(config, "head")


def app_role_statements(role: str, password: str, database: str, *, role_exists: bool) -> list:
    """The SQL that leaves `role` able to use rows in schema public and nothing else."""
    from psycopg import sql

    who = sql.Identifier(role)
    return [
        sql.SQL("{} ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD {}").format(
            sql.SQL("ALTER" if role_exists else "CREATE"), who, sql.Literal(password)),
        sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(database), who),
        # Only the migration owner may create objects; PostgreSQL 15+ already defaults to this for new databases.
        sql.SQL("REVOKE CREATE ON SCHEMA public FROM PUBLIC"),
        sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(who),
        sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {}").format(who),
        sql.SQL("GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO {}").format(who),
        sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {}").format(who),
        sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {}").format(who),
    ]


def provision_app_role(owner_url: str, role: str, password: str) -> None:
    import psycopg

    if not _ROLE_NAME.fullmatch(role):
        raise ValueError("MANIM_STUDIO_DB_APP_ROLE must be a lowercase PostgreSQL identifier.")
    if len(password) < 16:
        raise ValueError("MANIM_STUDIO_DB_APP_PASSWORD must be at least 16 characters.")
    url = make_url(owner_url)
    if url.username == role:
        raise ValueError("The application role must differ from the role that owns the schema and runs migrations.")
    if not url.database:
        raise ValueError("DATABASE_URL must name the database.")
    with psycopg.connect(url.set(drivername="postgresql").render_as_string(hide_password=False)) as connection:
        exists = connection.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone() is not None
        for statement in app_role_statements(role, password, url.database, role_exists=exists):
            connection.execute(statement)
        # The application never changes which migrations ran.
        if connection.execute("SELECT to_regclass('public.alembic_version')").fetchone()[0] is not None:
            from psycopg import sql
            connection.execute(sql.SQL("REVOKE INSERT, UPDATE, DELETE ON TABLE alembic_version FROM {}").format(sql.Identifier(role)))


def main() -> int:
    migrate()
    url = str(database_url())
    if make_url(url).get_backend_name() != "postgresql":
        print("Schema is current; no application role is needed outside PostgreSQL.")
        return 0
    password = os.environ.get("MANIM_STUDIO_DB_APP_PASSWORD", "")
    if not password:
        print("Schema is current. MANIM_STUDIO_DB_APP_PASSWORD is not set, so no restricted application role was provisioned.")
        return 0
    role = os.environ.get("MANIM_STUDIO_DB_APP_ROLE", DEFAULT_APP_ROLE)
    provision_app_role(url, role, password)
    print(f"Schema is current; database role {role} can read and write rows but cannot change the schema.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

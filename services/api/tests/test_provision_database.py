"""The API and render worker run as a role that can use rows but never change the schema."""
import os
from uuid import uuid4

import pytest
from sqlalchemy.engine import make_url

from app.provision_database import app_role_statements, migrate, provision_app_role

OWNER_URL = os.environ.get("MANIM_STUDIO_TEST_POSTGRES_URL", "")
needs_postgres = pytest.mark.skipif(not OWNER_URL, reason="Set MANIM_STUDIO_TEST_POSTGRES_URL to a disposable database owned by its role.")


def test_statements_grant_rows_only_and_cover_existing_and_future_objects():
    rendered = [statement.as_string(None) for statement in app_role_statements("manim_app", "x" * 20, "studio", role_exists=False)]
    assert rendered[0].startswith('CREATE ROLE "manim_app" WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS')
    assert 'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO "manim_app"' in rendered
    assert 'GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO "manim_app"' in rendered
    assert any(line.startswith("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES") for line in rendered)
    assert not any("CREATE ON" in line and "GRANT" in line for line in rendered)
    altered = app_role_statements("manim_app", "y" * 20, "studio", role_exists=True)[0].as_string(None)
    assert altered.startswith('ALTER ROLE "manim_app"')


@pytest.mark.parametrize(("role", "password", "message"), [
    ("Manim-App", "x" * 20, "lowercase PostgreSQL identifier"),
    ("manim_app", "short", "at least 16 characters"),
    ("manim", "x" * 20, "must differ"),
])
def test_unsafe_settings_are_refused_before_connecting(role, password, message):
    with pytest.raises(ValueError, match=message):
        provision_app_role("postgresql+psycopg://manim:owner-secret@db:5432/studio", role, password)


@needs_postgres
def test_provisioned_role_uses_rows_cannot_change_schema_and_recovers_after_a_restore(monkeypatch):
    import psycopg
    from psycopg import errors

    monkeypatch.setenv("DATABASE_URL", OWNER_URL)
    migrate()
    role, password = f"manim_app_{uuid4().hex[:8]}", f"test-{uuid4().hex}"
    provision_app_role(OWNER_URL, role, password)
    provision_app_role(OWNER_URL, role, password)  # Every deploy runs it again.
    owner = make_url(OWNER_URL).set(drivername="postgresql")
    app_dsn = owner.set(username=role, password=password).render_as_string(hide_password=False)
    owner_dsn = owner.render_as_string(hide_password=False)
    account = str(uuid4())
    try:
        with psycopg.connect(app_dsn) as app:
            assert app.execute("SELECT rolsuper, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolname = current_user").fetchone() == (False, False, False)
            app.execute("INSERT INTO accounts (id, username, password_hash, disabled, created_at) VALUES (%s, %s, 'x:y', false, now())",
                        (account, f"probe-{account[:8]}"))
            assert app.execute("SELECT count(*) FROM accounts WHERE id = %s", (account,)).fetchone() == (1,)
        for forbidden in ("CREATE TABLE privilege_probe (id int)", "UPDATE alembic_version SET version_num = version_num",
                          "ALTER TABLE accounts ADD COLUMN probe int", "DROP TABLE accounts"):
            with psycopg.connect(app_dsn) as app, pytest.raises(errors.InsufficientPrivilege):
                app.execute(forbidden)

        # A restore with --no-privileges drops the grants; the next deploy's provisioning restores them.
        with psycopg.connect(owner_dsn) as connection:
            connection.execute(f'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM "{role}"')
        with psycopg.connect(app_dsn) as app, pytest.raises(errors.InsufficientPrivilege):
            app.execute("SELECT count(*) FROM accounts")
        provision_app_role(OWNER_URL, role, password)
        with psycopg.connect(app_dsn) as app:
            assert app.execute("SELECT count(*) FROM accounts WHERE id = %s", (account,)).fetchone() == (1,)
    finally:
        with psycopg.connect(owner_dsn) as connection:
            connection.execute("DELETE FROM accounts WHERE id = %s", (account,))
            connection.execute(f'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM "{role}"')
            connection.execute(f'REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM "{role}"')
            connection.execute(f'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM "{role}"')
            connection.execute(f'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM "{role}"')
            connection.execute(f'REVOKE ALL ON SCHEMA public FROM "{role}"')
            connection.execute(f'REVOKE ALL ON DATABASE "{owner.database}" FROM "{role}"')
            connection.execute(f'DROP ROLE "{role}"')

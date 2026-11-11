from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from sqlalchemy import URL, create_engine, inspect


class DatabaseMigrationTests(unittest.TestCase):
    def test_initial_alembic_migration_creates_project_and_render_tables(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir:
            database_file = Path(data_dir) / "migrated.db"
            url = URL.create("sqlite+pysqlite", database=str(database_file)).render_as_string(hide_password=False)
            api_root = Path(__file__).resolve().parents[1]
            config = Config(str(api_root / "alembic.ini"))
            config.set_main_option("script_location", str(api_root / "migrations"))
            config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
            with patch.dict(os.environ, {"DATABASE_URL": url, "MANIM_STUDIO_AUTO_CREATE_SCHEMA": "false"}):
                command.upgrade(config, "head")
            engine = create_engine(url)
            try:
                names = set(inspect(engine).get_table_names())
                self.assertTrue({"alembic_version", "projects", "render_jobs", "saved_components", "project_revisions"}.issubset(names))
            finally:
                engine.dispose()


if __name__ == "__main__":
    unittest.main()

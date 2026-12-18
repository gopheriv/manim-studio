"""Paths are shallower in the API image than in a source checkout."""
from pathlib import Path

from app import config, engine


def test_settings_use_the_image_data_directory_or_an_explicit_override(monkeypatch, tmp_path):
    image_root = Path(Path.cwd().anchor) / "app"
    monkeypatch.setattr(config, "__file__", str(image_root / "app" / "config.py"))
    monkeypatch.delenv("MANIM_STUDIO_DATA_DIR", raising=False)
    assert config.StudioSettings.from_env().data_dir == image_root / "data"
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    assert config.StudioSettings.from_env().data_dir == tmp_path


def test_settings_keep_repository_data_location_in_a_checkout(monkeypatch, tmp_path):
    module_file = tmp_path / "services" / "api" / "app" / "config.py"
    monkeypatch.setattr(config, "__file__", str(module_file))
    monkeypatch.delenv("MANIM_STUDIO_DATA_DIR", raising=False)
    assert config.StudioSettings.from_env().data_dir == tmp_path / "data"


def test_renderer_without_colab_in_image(monkeypatch):
    image_root = Path(Path.cwd().anchor) / "app"
    monkeypatch.setattr(engine, "__file__", str(image_root / "app" / "engine.py"))
    monkeypatch.setattr(engine.shutil, "which", lambda _name: None)
    assert engine.renderer_capabilities.__wrapped__()["colabCli"] is False

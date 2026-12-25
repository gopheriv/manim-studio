"""Chapters group blocks in the editor. They are saved with their scene and never change what is rendered."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.main import app
from app.routers.catalog import examples
from app.schemas import Chapter, ProjectDocument


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", "sqlite+pysqlite:///" + (tmp_path / "projects.sqlite").as_posix())
    monkeypatch.setenv("MANIM_STUDIO_DATABASE_AUTO_CREATE", "true")
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "local")
    monkeypatch.delenv("MANIM_STUDIO_API_TOKEN", raising=False)
    with TestClient(app) as test_client:
        yield test_client


CHAPTER = {"id": "one", "name": "The curve", "color": "#7ea6cf", "nodeIds": ["axes", "curve"]}


def test_chapters_are_saved_with_the_scene_they_belong_to(client):
    created = client.post("/api/projects", json={"name": "Lesson", "chapters": [CHAPTER]}).json()
    url = f"/api/projects/{created['id']}"
    first_scene = created["activeSceneId"]
    assert created["chapters"] == [CHAPTER]
    assert created["scenes"][0]["chapters"] == [CHAPTER]

    second = client.post(url + "/scenes", json={"name": "Second scene"}).json()
    current = client.get(url).json()
    assert {scene["id"]: scene["chapters"] for scene in current["scenes"]} == {first_scene: [CHAPTER], second["id"]: []}


def test_a_client_that_does_not_send_chapters_does_not_delete_them(client):
    created = client.post("/api/projects", json={"name": "Lesson", "chapters": [CHAPTER]}).json()
    body = {key: value for key, value in created.items() if key not in {"chapters", "scenes"}}
    saved = client.put(f"/api/projects/{created['id']}", json={**body, "name": "Renamed"})
    assert saved.status_code == 200, saved.text
    assert saved.json()["name"] == "Renamed"
    assert saved.json()["chapters"] == [CHAPTER]


def test_projects_saved_before_chapters_still_open():
    assert ProjectDocument.model_validate({"name": "Old"}).chapters == []


@pytest.mark.parametrize("patch", [{"name": "  "}, {"color": "blue"}, {"nodeIds": ["x"] * 1001}, {"surprise": 1}])
def test_chapters_are_validated(patch):
    with pytest.raises(ValidationError):
        Chapter.model_validate({**CHAPTER, **patch})


def test_the_secant_example_has_chapters_for_its_own_blocks():
    example = next(item for item in examples() if "secant" in item.name.lower() and item.chapters)
    known = {node.id for node in example.graph.nodes}
    listed = [node_id for chapter in example.chapters for node_id in chapter.node_ids]
    assert set(listed) <= known
    assert len(listed) == len(set(listed))

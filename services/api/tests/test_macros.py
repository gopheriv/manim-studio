"""Reusable blocks: what they show is checked and saved, and what is compiled stays the inner blocks."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.schemas import Chapter, ProjectDocument

LABEL = {"id": "label", "componentId": "typography.text", "parameters": {"text": "Slope"}}
SHOW = {"id": "show", "componentId": "animation.write"}
MOVE = {"id": "move", "componentId": "animation.shift", "parameters": {"x": 1, "y": 0}}


def macro(**parts) -> dict:
    return {"parameters": [{"nodeId": "label", "name": "text", "label": "Title", "default": "Slope"}], "inputs": [], "outputs": [], **parts}


def payload(nodes: list[dict], edges: list[dict], timeline: list[dict], definition: dict) -> dict:
    return {"name": "Title card", "description": "A title that is written.", "graph": {"nodes": nodes, "edges": edges}, "timeline": timeline, "macro": definition}


def event(node: str) -> dict:
    return {"id": f"t-{node}", "nodeId": node, "start": 0, "duration": 1}


WIRED = [{"id": "e", "source": "label", "sourceHandle": "object", "target": "show", "targetHandle": "object"}]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_DATABASE_URL", f"sqlite:///{(tmp_path / 's.db').as_posix()}")
    with TestClient(app) as session:
        yield session


def test_a_reusable_block_is_saved_with_what_it_shows(client):
    definition = macro(outputs=[{"nodeId": "label", "handle": "object", "label": "Title"}])
    made = client.post("/api/library/components", json=payload([LABEL, SHOW], WIRED, [event("show")], definition))
    assert made.status_code == 201, made.text
    listed = next(item for item in client.get("/api/library/components").json() if item["id"] == made.json()["id"])
    assert listed["macro"] == {"sourceId": None, **definition}
    assert client.get(f"/api/library/components/{listed['id']}").json()["graph"]["nodes"][0]["id"] == "label"
    client.delete(f"/api/library/components/{listed['id']}")


def test_an_input_that_is_passed_on_may_be_open_but_no_other(client):
    body = payload([MOVE], [], [event("move")], macro(parameters=[], inputs=[{"nodeId": "move", "handle": "object", "label": "Object"}]))
    made = client.post("/api/library/components", json=body)
    assert made.status_code == 201, made.text
    client.delete(f"/api/library/components/{made.json()['id']}")
    refused = client.post("/api/library/components", json={**body, "macro": macro(parameters=[])})
    assert refused.status_code == 422 and refused.json()["detail"][0]["code"] == "port.required"


@pytest.mark.parametrize("part", [
    {"parameters": [{"nodeId": "label", "name": "nothing", "label": "X"}]},
    {"inputs": [{"nodeId": "show", "handle": "nothing", "label": "X"}]},
    {"outputs": [{"nodeId": "gone", "handle": "object", "label": "X"}]},
])
def test_it_cannot_show_what_its_blocks_do_not_have(client, part):
    assert client.post("/api/library/components", json=payload([LABEL, SHOW], WIRED, [event("show")], macro(**part))).status_code == 422


def test_a_graph_saved_without_it_and_a_plain_chapter_do_not_change(client):
    body = payload([LABEL, SHOW], WIRED, [event("show")], macro())
    del body["macro"]
    made = client.post("/api/library/components", json=body).json()
    assert "macro" not in made
    client.delete(f"/api/library/components/{made['id']}")
    assert "macro" not in Chapter(name="Intro", nodeIds=["a"]).model_dump(mode="json", by_alias=True)


def test_an_error_names_the_inner_block_and_a_project_keeps_the_definition(client):
    inner = {**LABEL, "id": "card1-label", "componentId": "geometry.circle", "parameters": {"radius": -4}}
    show = {**SHOW, "id": "card1-show"}
    graph = {"nodes": [inner, show], "edges": [{**WIRED[0], "source": inner["id"], "target": show["id"]}]}
    issues = client.post("/api/graphs/validate", json={"graph": graph, "timeline": [event(show["id"])]}).json()["issues"]
    assert [issue["nodeId"] for issue in issues] == ["card1-label"]
    chapter = {"id": "card1", "name": "Card", "nodeIds": ["card1-label", "card1-show"],
               "macro": {"parameters": [{"nodeId": "card1-label", "name": "radius", "label": "Size", "default": 1}]}}
    project = ProjectDocument.model_validate({"name": "P", "graph": {"nodes": [], "edges": []}, "chapters": [chapter]})
    again = ProjectDocument.model_validate(project.model_dump(mode="json", by_alias=True))
    assert again.chapters[0].macro.parameters[0].label == "Size"

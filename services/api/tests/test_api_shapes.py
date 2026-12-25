"""The editor's TypeScript types are written by hand. api_shapes.json keeps them in step with what the API sends:
this file compares it with the API, apps/web/src/apiShapes.test.ts with the types."""
from __future__ import annotations

import json
from pathlib import Path

from app.engine import renderer_capabilities
from app.schemas import AudioClip, RenderJobResponse

SHAPES = json.loads((Path(__file__).parent / "api_shapes.json").read_text(encoding="utf-8"))


def test_the_renderer_reports_exactly_the_documented_fields():
    assert set(renderer_capabilities()) == set(SHAPES["rendererCapabilities"])


def test_a_render_job_and_a_clip_keep_their_field_names():
    for model, name in ((RenderJobResponse, "renderJob"), (AudioClip, "audioClip")):
        assert model.model_validate(SHAPES[name]).model_dump(mode="json", by_alias=True) == SHAPES[name]

from __future__ import annotations

import json
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from app.main import app
from app.schemas import GeneratedGraphAddition, RepairEdits
from scripts.benchmark_generation import DATASET, REPAIR_DATASET, run, summarize


def circle_addition(component: str, radius: float) -> GeneratedGraphAddition:
    return GeneratedGraphAddition.model_validate({
        "nodes": [{"id": "shape", "componentId": component, "parameters": [{"name": "radius", "value": radius}]},
                  {"id": "draw", "componentId": "animation.create"}],
        "edges": [{"source": "shape", "target": "draw", "sourceHandle": "object", "targetHandle": "object"}],
        "timeline": [{"nodeId": "draw", "start": 0, "duration": 1}],
        "summary": "Reveal a circle.",
    })


def test_benchmark_distinguishes_repaired_patches_and_incorrect_valid_patches():
    circle = json.loads(DATASET.read_text(encoding="utf-8"))["cases"][0]
    provider = Mock()
    provider.generate.side_effect = [circle_addition("geometry.circle", 1.5),
                                     circle_addition("fabricated.circle", 1.5),
                                     circle_addition("geometry.circle", 2.5)]
    provider.repair.return_value = RepairEdits.model_validate({
        "nodes": [{"nodeId": "shape", "componentId": "geometry.circle"}], "summary": "Use Circle.",
    })
    with patch("app.routers.ai.configured_provider", return_value=provider):
        first, repaired, wrong = run(TestClient(app), [circle] * 3)

    assert first["firstPassValid"] and first["taskPassed"]
    assert repaired["patchValid"] and repaired["taskPassed"] and not repaired["firstPassValid"]
    assert repaired["repairAttempts"] == repaired["unregisteredNodes"] == 1
    assert wrong["firstPassValid"] and wrong["failures"] == ["node:geometry.circle"]
    assert not wrong["taskPassed"]
    summary = summarize([first, repaired, wrong])
    assert summary["firstPassPatchValidity"] == 2 / 3 and summary["patchValidityAfterRepair"] == 1
    assert summary["repairSuccessRate"] == 1 and summary["tasksPassed"] == 2
    assert not summary["gatesPassed"]
    assert summary["meteredCases"] == 0 and summary["estimatedUsdPerSuccessfulTask"] is None


def test_explicit_repair_checks_the_diagnostic_and_exact_patch():
    radius = {**json.loads(REPAIR_DATASET.read_text(encoding="utf-8"))["cases"][0], "mode": "repair"}
    provider = Mock()
    provider.repair.side_effect = [RepairEdits.model_validate({
        "nodes": [{"nodeId": "circle", "parameters": [{"name": "radius", "value": value}]}],
        "summary": "Fix the radius.",
    }) for value in (1.5, 2.5)]

    with patch("app.routers.ai.configured_provider", return_value=provider):
        correct, wrong = run(TestClient(app), [radius, radius])

    assert correct["baseDiagnostics"] == ["parameter.invalid"]
    assert correct["operations"] == ["update_parameters"]
    assert correct["patchValid"] and correct["taskPassed"] and correct["firstPassValid"] is None
    assert correct["repairAttempts"] == wrong["repairAttempts"] == 1
    assert wrong["patchValid"] and not wrong["taskPassed"] and wrong["failures"] == ["repair_nodes"]
    provider.generate.assert_not_called()
    summary = summarize([correct, wrong])
    assert summary["firstPassPatchValidity"] is None and summary["repairSuccessRate"] == .5

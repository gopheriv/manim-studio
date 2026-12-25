from __future__ import annotations

import io
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from threading import Barrier, Event
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.ai import ProviderUnavailable
from app.db import session_scope
from app.main import app
from app.models import ProposalRunRecord, RenderJobRecord
from app.render_identity import RenderEnvironment, RenderIdentity
from app.rendering import RenderManager
from app.schemas import GeneratedGraphAddition

BODY = {"mode": "generate", "graph": {}, "prompt": "Draw and animate a circle"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", "")
    with TestClient(app) as test_client:
        yield test_client


def _addition(component: str = "geometry.circle") -> GeneratedGraphAddition:
    return GeneratedGraphAddition.model_validate({
        "nodes": [{"id": "circle", "componentId": component}, {"id": "draw", "componentId": "animation.create"}],
        "edges": [{"source": "circle", "target": "draw", "sourceHandle": "object", "targetHandle": "object"}],
        "timeline": [{"nodeId": "draw", "start": 0, "duration": 1}], "summary": "Draw a circle.",
    })


def test_proposal_run_retains_the_review_and_rejects_duplicate_execution(client):
    run_id = str(uuid4())
    headers = {"X-Proposal-Run-ID": run_id}
    provider = Mock()
    provider.generate.return_value = _addition()
    with patch("app.routers.ai.configured_provider", return_value=provider):
        proposal = client.post("/api/ai/proposals", json=BODY, headers=headers)
        replay = client.post("/api/ai/proposals", json=BODY, headers=headers)
    assert proposal.status_code == 200, proposal.text
    assert replay.status_code == 409
    provider.generate.assert_called_once()
    saved = client.get(f"/api/ai/proposal-runs/{run_id}").json()
    assert saved["status"] == "ready_for_review"
    assert saved["baseRevision"] == proposal.json()["patch"]["base_revision"]
    assert saved["proposal"] == proposal.json()
    assert saved["expiresAt"].endswith("Z")
    assert "prompt" not in saved


def test_run_records_a_provider_failure_without_copying_its_message(client):
    run_id = str(uuid4())
    with patch("app.routers.ai.configured_provider", side_effect=ProviderUnavailable("private provider failure")):
        response = client.post("/api/ai/proposals", json=BODY, headers={"X-Proposal-Run-ID": run_id})
    assert response.status_code == 503
    stored = client.get(f"/api/ai/proposal-runs/{run_id}")
    assert stored.json()["status"] == "failed"
    assert stored.json()["failureStatus"] == 503
    assert "private provider failure" not in stored.text


@pytest.mark.parametrize("terminal", ["cancelled", "superseded", "budget_exhausted"])
def test_late_provider_response_cannot_publish_or_request_repair(client, terminal):
    run_id = str(uuid4())
    url = f"/api/ai/proposal-runs/{run_id}"
    entered, release = Event(), Event()

    def generate(*args):
        entered.set()
        assert release.wait(15)
        return _addition("fabricated.circle")

    provider = Mock()
    provider.generate.side_effect = generate
    with patch("app.routers.ai.configured_provider", return_value=provider), ThreadPoolExecutor() as executor:
        response = executor.submit(client.post, "/api/ai/proposals", json=BODY, headers={"X-Proposal-Run-ID": run_id})
        try:
            assert entered.wait(10)
            assert client.get(url).json()["status"] == "proposing"
            if terminal == "budget_exhausted":
                with session_scope() as session:
                    session.get(ProposalRunRecord, run_id).expires_at = datetime.now(UTC) - timedelta(seconds=1)
                assert client.get(url).json()["status"] == terminal
            else:
                assert client.post(url + "/stop", json={"status": terminal}).json()["status"] == terminal
        finally:
            release.set()
        assert response.result(timeout=10).status_code == 409
    provider.repair.assert_not_called()
    stopped = client.get(url).json()
    assert stopped["status"] == terminal and stopped["proposal"] is None


def test_stop_before_start_prevents_a_delayed_request(client):
    run_id = str(uuid4())
    url = f"/api/ai/proposal-runs/{run_id}"
    assert client.post(url + "/stop", json={"status": "superseded"}).status_code == 200
    with patch("app.routers.ai.configured_provider") as provider:
        response = client.post("/api/ai/proposals", json=BODY, headers={"X-Proposal-Run-ID": run_id})
    assert response.status_code == 409
    provider.assert_not_called()
    assert client.get(url).json()["status"] == "superseded"


def _tracked_review(client, body):
    run_id = str(uuid4())
    provider = Mock()
    provider.generate.return_value = _addition()
    with patch("app.routers.ai.configured_provider", return_value=provider):
        response = client.post("/api/ai/proposals", json=body, headers={"X-Proposal-Run-ID": run_id})
    assert response.status_code == 200, response.text
    assert response.json()["runId"] == run_id
    return run_id, response.json()


def test_apply_records_approval_and_rejects_a_different_patch(client):
    run_id, proposal = _tracked_review(client, BODY)
    url = f"/api/ai/proposal-runs/{run_id}"
    application = {"graph": BODY["graph"], "patch": proposal["patch"], "proposalRunId": run_id}
    changed = deepcopy(application)
    changed["patch"]["reason"] = "Different review rationale."
    assert client.post("/api/graph-patches/apply", json=changed).status_code == 409
    assert client.get(url).json()["status"] == "ready_for_review"
    for _ in range(2):
        applied = client.post("/api/graph-patches/apply", json=application)
        assert applied.status_code == 200, applied.text
        assert applied.json()["ir_digest"] == proposal["ir_digest"]
    assert client.get(url).json()["status"] == "applied"
    assert client.post(url + "/reject").status_code == 409
    assert client.post(url + "/stop", json={"status": "cancelled"}).json()["status"] == "applied"


@pytest.mark.parametrize("reject", [False, True])
def test_saved_revision_and_run_decision_are_atomic(client, reject):
    created = client.post("/api/projects", json={"name": "Proposal decision"})
    assert created.status_code == 201, created.text
    project = created.json()
    scope = {"projectId": project["id"], "sceneId": project["activeSceneId"]}
    body = {**BODY, **scope, **{key: project[key] for key in ("graph", "timeline", "scene")}}
    run_id, proposal = _tracked_review(client, body)
    run_url = f"/api/ai/proposal-runs/{run_id}"
    project_url = f"/api/projects/{project['id']}"
    revisions_url = project_url + f"/scenes/{project['activeSceneId']}/revisions"
    request = {"expectedUpdatedAt": project["updatedAt"], "patch": proposal["patch"], "proposalRunId": run_id}
    if reject:
        for _ in range(2):
            assert client.post(run_url + "/reject").json()["status"] == "rejected"
        assert client.post(revisions_url, json=request).status_code == 409
        assert client.get(project_url).json() == project
        assert client.get(revisions_url).json() == []
        assert client.get(run_url).json()["proposal"] == proposal
    else:
        stale = {**request, "expectedUpdatedAt": "2020-01-01T00:00:00Z"}
        assert client.post(revisions_url, json=stale).status_code == 409
        assert client.get(run_url).json()["status"] == "ready_for_review"
        committed = client.post(revisions_url, json=request)
        assert committed.status_code == 201, committed.text
        revision = committed.json()["revision"]
        run = client.get(run_url).json()
        assert run["status"] == "committed" and run["committedRevisionId"] == revision["id"]
        assert run["proposal"]["ir_digest"] == revision["ir_digest"]
        assert client.get(revisions_url).json() == [revision]
        assert client.get(project_url).json() == committed.json()["project"]


def test_rejection_racing_commit_leaves_one_durable_decision(client):
    project = client.post("/api/projects", json={"name": "Concurrent review"}).json()
    scope = {"projectId": project["id"], "sceneId": project["activeSceneId"]}
    run_id, proposal = _tracked_review(client, {**BODY, **scope, "timeline": project["timeline"], "scene": project["scene"]})
    run_url = f"/api/ai/proposal-runs/{run_id}"
    revisions_url = f"/api/projects/{project['id']}/scenes/{project['activeSceneId']}/revisions"
    request = {"expectedUpdatedAt": project["updatedAt"], "patch": proposal["patch"], "proposalRunId": run_id}
    barrier = Barrier(2, timeout=10)

    def commit():
        barrier.wait()
        return client.post(revisions_url, json=request)

    def reject():
        barrier.wait()
        return client.post(run_url + "/reject")

    with ThreadPoolExecutor(max_workers=2) as executor:
        commit_response, reject_response = executor.submit(commit), executor.submit(reject)
        commit_status = commit_response.result(timeout=15).status_code
        reject_status = reject_response.result(timeout=15).status_code
    assert (commit_status, reject_status) in {(201, 409), (409, 200)}
    run = client.get(run_url).json()
    revisions = client.get(revisions_url).json()
    if commit_status == 201:
        assert run["status"] == "committed" and run["committedRevisionId"] == revisions[0]["id"]
    else:
        assert run["status"] == "rejected" and revisions == []


def test_concurrent_candidate_submissions_share_one_job_and_rejection_cancels_it(client):
    run_id, proposal = _tracked_review(client, BODY)
    run_url = f"/api/ai/proposal-runs/{run_id}"
    manager = RenderManager(queue_mode="local")
    barrier = Barrier(2, timeout=10)

    def submit():
        barrier.wait()
        return client.post(run_url + "/render")

    with patch("app.api_support.render_manager", manager), patch.object(manager, "_submit_local") as dispatch, \
            ThreadPoolExecutor(max_workers=2) as executor:
        first, second = executor.submit(submit), executor.submit(submit)
        responses = [request.result(timeout=15) for request in (first, second)]
        assert all(response.status_code == 202 for response in responses), [response.text for response in responses]
        job_id = responses[0].json()["id"]
        assert responses[1].json()["id"] == job_id
        dispatch.assert_called_once_with(job_id)
        run = client.get(run_url).json()
        assert run["candidateRenderJobId"] == job_id
        assert run["candidateRender"]["revision"] == proposal["ir_digest"]
        assert client.post(run_url + "/reject").status_code == 200
        rejected = client.get(run_url).json()
        assert rejected["status"] == "rejected"
        assert rejected["candidateRender"]["status"] == "cancelled"
        assert client.post(run_url + "/render").status_code == 409


@pytest.mark.parametrize("queue_mode", ["local", "celery"])
def test_interrupted_candidate_keeps_its_original_render_budget(client, monkeypatch, queue_mode):
    # The recovery of the running application would otherwise pick up the interrupted job before the test does.
    monkeypatch.setattr("app.api_support.render_manager.recover_queued", lambda *_: None)
    monkeypatch.setenv("MANIM_STUDIO_CANDIDATE_RENDER_SECONDS", "120")
    run_id, _ = _tracked_review(client, BODY)
    run_url = f"/api/ai/proposal-runs/{run_id}"
    manager = RenderManager(queue_mode="local")
    with patch("app.api_support.render_manager", manager), patch.object(manager, "_submit_local"):
        response = client.post(run_url + "/render")
        assert response.status_code == 202, response.text
        queued = response.json()
        assert queued["budgetSeconds"] == 120 and queued["budgetDeadline"] is None
    job_id = queued["id"]
    first = manager._begin_attempt(job_id)
    assert first is not None and first.budget_deadline is not None
    assert first.attempt == 1
    recovered = RenderManager(queue_mode=queue_mode)
    if queue_mode == "celery":
        recovered._requeue_interrupted(job_id)
    second = recovered._begin_attempt(job_id)
    assert second is not None and second.attempt == 2
    assert second.budget_deadline == first.budget_deadline
    with session_scope() as session:
        record = session.get(RenderJobRecord, job_id)
        record.request_data = {**record.request_data,
                               "renderBudgetDeadline": (datetime.now(UTC) - timedelta(seconds=1)).isoformat()}
    if queue_mode == "celery":
        recovered._requeue_interrupted(job_id)
    else:
        assert recovered._begin_attempt(job_id) is None
    with patch("app.api_support.render_manager", recovered):
        run = client.get(run_url).json()
        assert run["status"] == "ready_for_review"
        job = run["candidateRender"]
        assert job["status"] == "failed" and job["attempt"] == 2
        assert job["diagnostics"][0]["code"] == "render.budget_exhausted"
        assert job["manifestUrl"] is None and job["artifactUrl"] is None


def test_candidate_worker_stops_a_renderer_that_exceeds_its_budget(client, monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_CANDIDATE_RENDER_SECONDS", "3")
    run_id, _ = _tracked_review(client, BODY)
    manager = RenderManager(queue_mode="local", timeout_seconds=120)
    slow_command = [sys.executable, "-c", "from pathlib import Path; import time; Path('native-started').touch(); time.sleep(60)"]
    with patch("app.api_support.render_manager", manager), patch.object(manager, "_submit_local"):
        response = client.post(f"/api/ai/proposal-runs/{run_id}/render")
        assert response.status_code == 202, response.text
        job_id = response.json()["id"]
        with patch.object(manager, "_frame_capture_command", return_value=slow_command), patch(
            "app.rendering.render_identity", return_value=RenderIdentity(
                sourceHash="0" * 64, compilerVersion="test", renderProfile={}, environment=RenderEnvironment(
                    fingerprint="0" * 64, engineVersion="0.21.0", dependencies={}, resources={}, cacheable=False, findings=[])),
        ):
            job = manager.run_queued(job_id)
        assert (manager.root / job_id / "native-started").is_file()
        assert job is not None and job.status == "failed" and job.attempt == 1
        assert job.diagnostics[0].code == "render.budget_exhausted"
        assert client.get(f"/api/renders/{job_id}/manifest").status_code == 409
        assert client.get(f"/api/renders/{job_id}/artifacts").status_code == 409


@pytest.mark.parametrize("provider", ["openai", "ollama"])
@pytest.mark.parametrize("reported_output", [None, 90, 126])
def test_proposal_budget_limits_the_real_adapter_and_its_repair(client, monkeypatch, provider, reported_output):
    monkeypatch.setenv("MANIM_STUDIO_LLM_PROVIDER", provider)
    monkeypatch.setenv("MANIM_STUDIO_LLM_MODEL", "fixture-model")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")
    monkeypatch.setenv("MANIM_STUDIO_PROPOSAL_OUTPUT_TOKENS", "125")
    draft = _addition("fabricated.circle").model_dump(mode="json", by_alias=True)
    repair = {"nodes": [{"nodeId": "circle", "componentId": "geometry.circle"}], "summary": "Use the registered Circle block."}
    limits = []

    def respond(request, **kwargs):
        body = json.loads(request.data)
        limits.append(body["max_output_tokens"] if provider == "openai" else body["options"]["num_predict"])
        first = len(limits) == 1
        output = json.dumps(draft if first else repair)
        used = reported_output if first else 20
        if provider == "openai":
            response = {"status": "completed", "output_text": output}
            if used is not None:
                response["usage"] = {"input_tokens": 71, "output_tokens": used}
        else:
            response = {"done": True, "message": {"content": output}}
            if used is not None:
                response.update(prompt_eval_count=71, eval_count=used)
        return io.BytesIO(json.dumps(response).encode())

    run_id = str(uuid4())
    with patch("app.ai.urllib.request.urlopen", side_effect=respond):
        result = client.post("/api/ai/proposals", json=BODY, headers={"X-Proposal-Run-ID": run_id})
    run = client.get(f"/api/ai/proposal-runs/{run_id}").json()
    if reported_output in (None, 126):
        assert limits == [125]
        assert result.status_code == 429 and run["status"] == "budget_exhausted"
        assert run["failureStatus"] == 429 and run["proposal"] is None
        assert run["modelUsage"]["outputCharged"] == (reported_output or 125)
        assert run["modelUsage"]["callsWithUsage"] == int(reported_output is not None)
    else:
        assert limits == [125, 125 - reported_output]
        assert result.status_code == 200, result.text
        assert run["modelUsage"] == {"outputLimit": 125, "outputCharged": reported_output + 20,
            "reportedInputTokens": 142, "reportedOutputTokens": reported_output + 20,
            "calls": 2, "callsWithUsage": 2, "repairCalls": 1}
        assert run["proposal"]["graph"]["nodes"][0]["componentId"] == "geometry.circle"


@pytest.mark.parametrize("scenario", ["repair", "repair_too_expensive", "missing_count", "missing_usage", "under_count", "input_only_under_count"])
def test_openai_cost_budget_reserves_before_inference(client, monkeypatch, scenario):
    monkeypatch.setenv("MANIM_STUDIO_LLM_PROVIDER", "openai")
    monkeypatch.setenv("MANIM_STUDIO_LLM_MODEL", "fixture-model")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")
    monkeypatch.setenv("MANIM_STUDIO_PROPOSAL_COST_LIMIT_USD", "0.001")
    monkeypatch.setenv("MANIM_STUDIO_MODEL_INPUT_USD_PER_MILLION", "2")
    monkeypatch.setenv("MANIM_STUDIO_MODEL_OUTPUT_USD_PER_MILLION", "4")
    counts, limits = [], []
    draft = _addition("fabricated.circle").model_dump(mode="json", by_alias=True)
    repair = {"nodes": [{"nodeId": "circle", "componentId": "geometry.circle"}], "summary": "Use Circle."}

    def respond(request, **kwargs):
        body = json.loads(request.data)
        if request.full_url.endswith("/input_tokens"):
            counts.append(body)
            if scenario == "missing_count":
                return io.BytesIO(b'{}')
            tokens = 300 if len(counts) == 2 and scenario == "repair_too_expensive" else 100
            return io.BytesIO(json.dumps({"input_tokens": tokens}).encode())
        assert counts[-1] == {key: body[key] for key in ("model", "input", "text")}
        limits.append(body["max_output_tokens"])
        first = len(limits) == 1
        result = {"status": "completed", "output_text": json.dumps(draft if first else repair)}
        if scenario != "missing_usage":
            result["usage"] = {"input_tokens": 101 if scenario.endswith("under_count") else 100}
            if scenario != "input_only_under_count":
                result["usage"]["output_tokens"] = 70 if first else 30
        return io.BytesIO(json.dumps(result).encode())

    run_id = str(uuid4())
    with patch("app.ai.urllib.request.urlopen", side_effect=respond):
        response = client.post("/api/ai/proposals", json=BODY, headers={"X-Proposal-Run-ID": run_id})
    run = client.get(f"/api/ai/proposal-runs/{run_id}").json()
    charged = Decimal(run["modelCost"]["chargedUsd"])
    if scenario == "repair":
        assert response.status_code == 200, response.text
        assert limits == [200, 80] and charged == Decimal("0.0008")
        assert run["status"] == "ready_for_review"
    elif scenario == "missing_count":
        assert response.status_code == 503 and limits == [] and charged == 0
        assert run["status"] == "failed"
    else:
        assert response.status_code == 429 and limits == [200]
        assert run["status"] == "budget_exhausted" and run["proposal"] is None
        assert charged == {"repair_too_expensive": Decimal("0.00048"), "missing_usage": Decimal("0.001"),
                           "under_count": Decimal("0.000482"), "input_only_under_count": Decimal("0.001002")}[scenario]

from __future__ import annotations

from contextlib import contextmanager
from uuid import uuid4

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app import main as app_main
from app import rendering
from app.hosted_controls import HostedControls, RateLimit
from app.rendering import RenderManager, RenderSubmission
from app.schemas import NodeGraph, SceneConfig


def _minimal_app(*, tuple_headers: bool = False, preset_nosniff: bool = False) -> FastAPI | object:
    if tuple_headers:
        async def raw_asgi(scope, receive, send):
            if scope["type"] == "http":
                headers = [(b"content-type", b"application/json"), (b"content-length", b"15")]
                if preset_nosniff:
                    headers.append((b"X-Content-Type-Options", b"nosniff"))
                await send({"type": "http.response.start", "status": 200, "headers": tuple(headers)})
                await send({"type": "http.response.body", "body": b'{"status":"ok"}'})

        return raw_asgi

    application = FastAPI()

    @application.get("/api/ping")
    def ping() -> dict[str, str]:
        return {"status": "ok"}

    @application.post("/api/renders")
    async def render(request: Request) -> dict[str, int]:
        return {"bytes": len(await request.body())}

    @application.post("/api/projects/{project_id}/assets")
    async def upload(project_id: str, request: Request) -> dict[str, int]:
        return {"bytes": len(await request.body())}

    return application


@pytest.mark.parametrize(
    "var_name",
    [
        "MANIM_STUDIO_RENDER_WORKERS",
        "MANIM_STUDIO_RENDER_TIMEOUT_SECONDS",
        "MANIM_STUDIO_PIPELINE_WORKERS",
        "MANIM_STUDIO_PIPELINE_TIMEOUT_SECONDS",
        "MANIM_STUDIO_MAX_ASSET_BYTES",
    ],
)
@pytest.mark.parametrize("bad_value", ["0", "-1", "-100", "abc", "1.5"])
def test_validate_startup_config_rejects_invalid_positive_int_env_vars(
    monkeypatch: pytest.MonkeyPatch, var_name: str, bad_value: str, tmp_path
) -> None:
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv(var_name, bad_value)
    with pytest.raises(ValueError, match=var_name):
        app_main.validate_startup_config()
    with pytest.raises(ValueError, match=var_name):
        with TestClient(app_main.app):
            pass


@pytest.mark.parametrize(
    "var_name",
    [
        "MANIM_STUDIO_RENDER_WORKERS",
        "MANIM_STUDIO_RENDER_TIMEOUT_SECONDS",
        "MANIM_STUDIO_PIPELINE_WORKERS",
        "MANIM_STUDIO_PIPELINE_TIMEOUT_SECONDS",
        "MANIM_STUDIO_MAX_ASSET_BYTES",
        "MANIM_STUDIO_LLM_PROVIDER",
        "MANIM_STUDIO_OPENAI_BASE_URL",
        "MANIM_STUDIO_OLLAMA_URL",
    ],
)
@pytest.mark.parametrize("empty_value", ["", "   "])
def test_validate_startup_config_treats_whitespace_empty_as_default(
    monkeypatch: pytest.MonkeyPatch, var_name: str, empty_value: str, tmp_path
) -> None:
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv(var_name, empty_value)
    app_main.validate_startup_config()
    with TestClient(app_main.app) as client:
        assert client.get("/api/health").status_code == 200


@pytest.mark.parametrize("provider", ["openai", "codex", "ollama", "disabled", "OpenAI"])
def test_validate_startup_config_accepts_known_llm_providers(
    monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    monkeypatch.setenv("MANIM_STUDIO_LLM_PROVIDER", provider)
    app_main.validate_startup_config()


@pytest.mark.parametrize("provider", ["anthropic", "bedrock", "invalid"])
def test_validate_startup_config_rejects_unknown_llm_provider(
    monkeypatch: pytest.MonkeyPatch, provider: str, tmp_path
) -> None:
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MANIM_STUDIO_LLM_PROVIDER", provider)
    with pytest.raises(ValueError, match="MANIM_STUDIO_LLM_PROVIDER"):
        app_main.validate_startup_config()
    with pytest.raises(ValueError, match="MANIM_STUDIO_LLM_PROVIDER"):
        with TestClient(app_main.app):
            pass


@pytest.mark.parametrize(
    "provider, url_var",
    [
        ("openai", "MANIM_STUDIO_OPENAI_BASE_URL"),
        ("ollama", "MANIM_STUDIO_OLLAMA_URL"),
    ],
)
@pytest.mark.parametrize(
    "bad_url",
    [
        "not-a-url",
        "ftp://example.com/v1",
        "https://",
        "http:///v1",
        "http://:11434",
        "http://127.0.0.1:notaport",
        "https://api.openai.com/v1 extra",
    ],
)
def test_validate_startup_config_rejects_malformed_url_for_active_provider(
    monkeypatch: pytest.MonkeyPatch, provider: str, url_var: str, bad_url: str, tmp_path
) -> None:
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MANIM_STUDIO_LLM_PROVIDER", provider)
    monkeypatch.setenv(url_var, bad_url)
    with pytest.raises(ValueError, match=url_var):
        app_main.validate_startup_config()
    with pytest.raises(ValueError, match=url_var):
        with TestClient(app_main.app):
            pass


def test_validate_startup_config_ignores_inactive_provider_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MANIM_STUDIO_LLM_PROVIDER", "openai")
    monkeypatch.setenv("MANIM_STUDIO_OPENAI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("MANIM_STUDIO_OLLAMA_URL", "not-a-url")
    app_main.validate_startup_config()

    monkeypatch.setenv("MANIM_STUDIO_LLM_PROVIDER", "ollama")
    monkeypatch.setenv("MANIM_STUDIO_OLLAMA_URL", "http://127.0.0.1:11434")
    monkeypatch.setenv("MANIM_STUDIO_OPENAI_BASE_URL", "not-a-url")
    app_main.validate_startup_config()

    monkeypatch.setenv("MANIM_STUDIO_LLM_PROVIDER", "disabled")
    app_main.validate_startup_config()


def test_render_manager_validates_explicit_zero_and_negative_bounds(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))

    with pytest.raises(ValueError, match="MANIM_STUDIO_RENDER_WORKERS"):
        RenderManager(max_workers=0, queue_mode="celery")
    with pytest.raises(ValueError, match="MANIM_STUDIO_RENDER_WORKERS"):
        RenderManager(max_workers=0, queue_mode="remote")
    with pytest.raises(ValueError, match="MANIM_STUDIO_RENDER_WORKERS"):
        RenderManager(max_workers=-1, queue_mode="celery")
    with pytest.raises(ValueError, match="MANIM_STUDIO_RENDER_TIMEOUT_SECONDS"):
        RenderManager(timeout_seconds=0, queue_mode="celery")
    with pytest.raises(ValueError, match="MANIM_STUDIO_RENDER_TIMEOUT_SECONDS"):
        RenderManager(timeout_seconds=-5, queue_mode="celery")

    monkeypatch.setenv("MANIM_STUDIO_RENDER_WORKERS", "0")
    with pytest.raises(ValueError, match="MANIM_STUDIO_RENDER_WORKERS"):
        RenderManager(queue_mode="celery")

    monkeypatch.setenv("MANIM_STUDIO_RENDER_WORKERS", "")
    monkeypatch.setenv("MANIM_STUDIO_RENDER_TIMEOUT_SECONDS", "   ")
    manager = RenderManager(queue_mode="celery")
    assert manager.max_workers == 1
    assert manager.timeout_seconds == 240


def test_render_manager_create_cleans_up_new_dir_on_db_failure_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    manager = RenderManager(queue_mode="celery")
    graph = NodeGraph(nodes=[], edges=[])
    scene = SceneConfig()

    failing_id = str(uuid4())
    monkeypatch.setattr(rendering, "uuid4", lambda: failing_id)

    original_session_scope = rendering.session_scope

    @contextmanager
    def failing_commit_scope():
        with original_session_scope() as session:
            yield session
            raise RuntimeError("simulated DB commit failure")

    monkeypatch.setattr(rendering, "session_scope", failing_commit_scope)
    with pytest.raises(RuntimeError, match="simulated DB commit failure"):
        manager.create(graph, [], scene, "from manim import *\n")
    assert not (manager.root / failing_id).exists()

    # An existing directory must NOT be deleted when DB persistence fails.
    existing_id = str(uuid4())
    existing_dir = manager.root / existing_id
    existing_dir.mkdir(parents=True)
    marker = existing_dir / "keep.txt"
    marker.write_text("existing", encoding="utf-8")
    monkeypatch.setattr(rendering, "uuid4", lambda: existing_id)

    with pytest.raises(RuntimeError, match="simulated DB commit failure"):
        manager.create(graph, [], scene, "from manim import *\n")
    assert existing_dir.is_dir()
    assert marker.read_text(encoding="utf-8") == "existing"


def test_render_manager_create_preserves_existing_dir_on_idempotency_replay(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    manager = RenderManager(queue_mode="celery")
    monkeypatch.setattr(manager, "_dispatch_celery", lambda _job_id: None)
    graph = NodeGraph(nodes=[], edges=[])
    scene = SceneConfig()
    submission = RenderSubmission(key_hash="k" * 64, request_hash="r" * 64)

    first = manager.create(graph, [], scene, "from manim import *\n")
    first_dir = manager._job_dir(first.id)
    assert (first_dir / "scene.py").is_file()

    # Normal idempotency-key replay (in local mode via IntegrityError before mkdir, and in hosted mode via _replay)
    # must preserve first_dir.
    with rendering.session_scope() as session:
        session.add(
            rendering.RenderSubmissionRecord(
                key_hash=submission.key_hash,
                request_hash=submission.request_hash,
                job_id=first.id,
            )
        )
    replayed_before_mkdir = manager.create(graph, [], scene, "from manim import *\n", submission=submission)
    assert replayed_before_mkdir.id == first.id
    assert first_dir.is_dir()
    assert (first_dir / "scene.py").is_file()

    # Now simulate a concurrent race where job_dir is created before DB commit fails with IntegrityError:
    # the newly created race_dir must be cleaned up, while winner_dir remains intact on replay.
    winner_job = manager.create(graph, [], scene, "from manim import *\n")
    winner_dir = manager._job_dir(winner_job.id)
    race_submission = RenderSubmission(key_hash="m" * 64, request_hash="r" * 64)
    race_id = str(uuid4())
    monkeypatch.setattr(rendering, "uuid4", lambda: race_id)
    original_session_scope = rendering.session_scope
    calls = 0

    @contextmanager
    def race_commit_scope():
        nonlocal calls
        calls += 1
        if calls == 1:
            try:
                with original_session_scope() as session:
                    yield session
                    raise IntegrityError("INSERT", {}, Exception("duplicate key"))
            except IntegrityError:
                with original_session_scope() as winner:
                    winner.add(
                        rendering.RenderSubmissionRecord(
                            key_hash=race_submission.key_hash,
                            request_hash=race_submission.request_hash,
                            job_id=winner_job.id,
                        )
                    )
                raise
        else:
            with original_session_scope() as session:
                yield session

    monkeypatch.setattr(rendering, "session_scope", race_commit_scope)
    replayed_after_mkdir = manager.create(graph, [], scene, "from manim import *\n", submission=race_submission)
    assert replayed_after_mkdir.id == winner_job.id
    assert winner_dir.is_dir()
    assert (winner_dir / "scene.py").is_file()
    assert not (manager.root / race_id).exists()


@pytest.mark.parametrize("bad_asset_bytes", ["0", "-10", "not-an-int"])
def test_hosted_controls_validates_max_asset_bytes(
    monkeypatch: pytest.MonkeyPatch, bad_asset_bytes: str
) -> None:
    monkeypatch.setenv("MANIM_STUDIO_MAX_ASSET_BYTES", bad_asset_bytes)
    with pytest.raises(ValueError, match="MANIM_STUDIO_MAX_ASSET_BYTES"):
        HostedControls(_minimal_app())


def test_hosted_controls_allows_empty_max_asset_bytes_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MANIM_STUDIO_MAX_ASSET_BYTES", "   ")
    controls = HostedControls(_minimal_app())
    assert controls.max_upload_bytes == 100 * 1024 * 1024 + 1024 * 1024


def test_hosted_controls_sets_nosniff_on_early_rejections_and_responses() -> None:
    controls = HostedControls(
        _minimal_app(),
        token="secret-token",
        rate_limits={"render": RateLimit(1, 60)},
        max_request_bytes=1024,
        max_upload_bytes=1024 * 1024 + 64,
        max_concurrent_uploads=1,
    )
    client = TestClient(controls)

    unauth = client.get("/api/ping")
    assert unauth.status_code == 401
    assert unauth.headers["x-content-type-options"] == "nosniff"

    auth = {"Authorization": "Bearer secret-token"}
    ok = client.get("/api/ping", headers=auth)
    assert ok.status_code == 200
    assert ok.headers["x-content-type-options"] == "nosniff"

    first_render = client.post("/api/renders", content=b"{}", headers=auth)
    assert first_render.status_code == 200
    assert first_render.headers["x-content-type-options"] == "nosniff"

    rate_limited = client.post("/api/renders", content=b"{}", headers=auth)
    assert rate_limited.status_code == 429
    assert rate_limited.headers["x-content-type-options"] == "nosniff"

    declared_large = client.post("/api/projects/p/assets", content=b"x" * (1024 * 1024 + 65), headers=auth)
    assert declared_large.status_code == 413
    assert declared_large.headers["x-content-type-options"] == "nosniff"

    def oversized_chunks():
        for _ in range(1025):
            yield b"x" * 1024

    chunked_large = client.post("/api/projects/p/assets", content=oversized_chunks(), headers=auth)
    assert chunked_large.status_code == 413
    assert chunked_large.headers["x-content-type-options"] == "nosniff"

    controls.uploads_in_flight = 1
    busy = client.post("/api/projects/p/assets", content=b"x", headers=auth)
    assert busy.status_code == 429
    assert busy.headers["x-content-type-options"] == "nosniff"


def test_hosted_controls_nosniff_handles_tuple_headers_without_duplication() -> None:
    tuple_client = TestClient(HostedControls(_minimal_app(tuple_headers=True)))
    res = tuple_client.get("/api/ping")
    assert res.status_code == 200
    assert res.headers.get_list("x-content-type-options") == ["nosniff"]

    dedup_client = TestClient(HostedControls(_minimal_app(tuple_headers=True, preset_nosniff=True)))
    dedup_res = dedup_client.get("/api/ping")
    assert dedup_res.status_code == 200
    assert dedup_res.headers.get_list("x-content-type-options") == ["nosniff"]

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from scripts import check_hosted_release as gate
from scripts.check_hosted_release import (
    LIFECYCLE_BROWSER_TESTS,
    REQUIRED_BROWSER_TESTS,
    REQUIRED_LIMIT_CHECKS,
    REQUIRED_OPERATION_CHECKS,
    REQUIRED_RECOVERY_CHECKS,
    RESTORE_BROWSER_TEST,
    check_config,
    main,
)

REPO = Path(__file__).resolve().parents[3]
PASSWORDS = {"a": "first-account-password-1", "b": "second-account-password-2"}


@pytest.fixture
def accounts(tmp_path):
    path = tmp_path / "accounts.json"
    path.write_text(json.dumps({"accounts": {key: {"username": f"user-{key}", "password": value}
                                             for key, value in PASSWORDS.items()}}))
    os.chmod(path, 0o600)
    return path


def environment(accounts: Path, **overrides: str) -> dict[str, str]:
    values = {"MANIM_STUDIO_E2E_HOSTED_URL": "https://localhost:8453", "MANIM_STUDIO_E2E_HOSTED_ACCOUNTS": str(accounts),
              "MANIM_STUDIO_E2E_HOSTED_AI": "enabled", "MANIM_STUDIO_E2E_REQUIRE_HOSTED": "1",
              "MANIM_STUDIO_E2E_LOCAL_CERT": "1"}
    values.update(overrides)
    return {key: value for key, value in values.items() if value is not None}


def report(tmp_path: Path, statuses: dict[str, str] | None = None, annotations: dict[str, list] | None = None,
           include_restore: bool = False, include_lifecycle: bool = False) -> Path:
    statuses, annotations = statuses or {}, annotations or {}
    required = {**REQUIRED_BROWSER_TESTS, **({RESTORE_BROWSER_TEST[0]: (RESTORE_BROWSER_TEST[1],)} if include_restore else {}),
                **({LIFECYCLE_BROWSER_TESTS[0]: LIFECYCLE_BROWSER_TESTS[1]} if include_lifecycle else {})}
    suites = []
    for file, titles in required.items():
        specs = [{"title": title, "file": file, "tests": [{
            "status": statuses.get(title, "expected"), "annotations": annotations.get(title, []),
            "results": [{"status": "passed" if statuses.get(title, "expected") == "expected" else "failed"}]}]}
            for title in titles if statuses.get(title) != "missing"]
        suites.append({"title": file, "file": file, "specs": specs, "suites": []})
    path = tmp_path / "hosted-report.json"
    path.write_text(json.dumps({"suites": suites}))
    return path


def test_missing_staging_configuration_fails(tmp_path):
    errors = check_config({}, final=False)
    joined = " ".join(errors)
    for name in ("MANIM_STUDIO_E2E_HOSTED_URL", "MANIM_STUDIO_E2E_HOSTED_AI", "MANIM_STUDIO_E2E_REQUIRE_HOSTED",
                 "MANIM_STUDIO_E2E_HOSTED_ACCOUNTS"):
        assert name in joined
    assert main(["config"], environ={}) == 1


def test_disposable_configuration_passes_but_final_needs_a_trusted_public_address(accounts):
    assert check_config(environment(accounts), final=False) == []
    final = " ".join(check_config(environment(accounts), final=True))
    assert "not loopback" in final and "trusted certificate" in final
    public = environment(accounts, MANIM_STUDIO_E2E_HOSTED_URL="https://studio.internal.example",
                         MANIM_STUDIO_E2E_LOCAL_CERT=None)
    assert check_config(public, final=True) == []


def test_configuration_rejects_paths_shared_credentials_and_open_permissions(accounts):
    assert check_config(environment(accounts, MANIM_STUDIO_E2E_HOSTED_URL="https://host.example/app"), final=False)
    shared = json.loads(accounts.read_text())
    shared["accounts"]["b"]["password"] = shared["accounts"]["a"]["password"]
    accounts.write_text(json.dumps(shared))
    assert any("separate" in error for error in check_config(environment(accounts), final=False))
    if os.name == "posix":
        os.chmod(accounts, 0o644)
        assert any("0600" in error for error in check_config(environment(accounts), final=False))


def test_all_required_browser_tests_passing_passes(tmp_path, accounts):
    assert main(["report", "--playwright", str(report(tmp_path))], environ=environment(accounts)) == 0


@pytest.mark.parametrize("outcome, message", [("skipped", "was skipped"), ("missing", "did not run"),
                                              ("flaky", "only passed on retry"), ("unexpected", "failed")])
def test_any_skipped_missing_flaky_or_failed_hosted_test_fails(tmp_path, accounts, capsys, outcome, message):
    title = REQUIRED_BROWSER_TESTS["hosted-beta.spec.ts"][3]
    path = report(tmp_path, {title: outcome})
    assert main(["report", "--playwright", str(path)], environ=environment(accounts)) == 1
    assert message in capsys.readouterr().out


def test_gaps_are_reported_and_block_only_the_final_gate(tmp_path, accounts, capsys):
    title = REQUIRED_BROWSER_TESTS["hosted-beta.spec.ts"][2]
    path = report(tmp_path, annotations={title: [{"type": "hosted-gap", "description": "AI disabled"}]})
    assert main(["report", "--playwright", str(path)], environ=environment(accounts)) == 0
    assert "GAP  hosted-beta.spec.ts: AI disabled" in capsys.readouterr().out
    assert main(["report", "--playwright", str(path), "--final"], environ=environment(accounts)) == 1


def test_recovery_and_rehearsal_evidence_are_required(tmp_path, accounts, capsys):
    recovery = tmp_path / "recovery.json"
    checks = [{"name": name, "status": "passed"} for name in REQUIRED_RECOVERY_CHECKS]
    checks[-2]["status"] = "failed"
    recovery.write_text(json.dumps({"checks": checks}))
    rehearsal = tmp_path / "evidence"
    rehearsal.mkdir()
    (rehearsal / "restore.failed.json").write_text("{}")
    path = report(tmp_path, include_restore=True)
    arguments = ["report", "--playwright", str(path), "--recovery", str(recovery), "--rehearsal", str(rehearsal)]
    assert main(arguments, environ=environment(accounts)) == 1
    output = capsys.readouterr().out
    assert "'worker_restart_retry' failed" in output and "phase 'restore.failed' failed" in output
    assert "phase 'upgrade' has no evidence" in output


def test_uploaded_files_with_credentials_or_session_cookies_fail(tmp_path, accounts, capsys):
    leaked = tmp_path / "upload"
    leaked.mkdir()
    (leaked / "trace.txt").write_text(f"password={PASSWORDS['b']}")
    (leaked / "headers.txt").write_text("Cookie: __Host-manim-studio=" + "x" * 43)
    path = report(tmp_path)
    assert main(["report", "--playwright", str(path), "--scan", str(leaked)], environ=environment(accounts)) == 1
    output = capsys.readouterr().out
    assert "contains an account password" in output and "contains a session cookie" in output


def test_required_titles_match_the_hosted_specs():
    for file, titles in {**REQUIRED_BROWSER_TESTS, RESTORE_BROWSER_TEST[0]: (RESTORE_BROWSER_TEST[1],),
                         LIFECYCLE_BROWSER_TESTS[0]: LIFECYCLE_BROWSER_TESTS[1]}.items():
        source = (REPO / "e2e" / file).read_text(encoding="utf-8").replace("\\'", "'")
        for title in titles:
            assert f"test('{title}'" in source, f"{file} no longer defines '{title}'"


def test_missing_evidence_files_fail_with_a_clear_reason(tmp_path, accounts, capsys):
    arguments = ["report", "--playwright", str(report(tmp_path)), str(tmp_path / "restore.json"),
                 "--recovery", str(tmp_path / "recovery.json"), "--rehearsal", str(tmp_path / "evidence")]
    assert main(arguments, environ=environment(accounts)) == 1
    output = capsys.readouterr().out
    assert "restore.json is missing" in output and "recovery.json is missing" in output and "evidence is missing" in output


def test_host_operations_and_backup_status_are_checked(tmp_path, accounts, capsys):
    operations = tmp_path / "operations.json"
    operations.write_text(json.dumps({"checks": {name: {"status": "passed"} for name in REQUIRED_OPERATION_CHECKS[:-1]}
                                      | {"restart_recovery": {"status": "failed"}}}))
    backup = tmp_path / "backup-status.json"
    backup.write_text(json.dumps({"lastSuccessAt": "2026-12-04T03:30:00Z", "snapshot": "abc",
                                  "lastError": "RuntimeError('repository unreachable')"}))
    arguments = ["report", "--playwright", str(report(tmp_path)), "--operations", str(operations), "--backup", str(backup)]
    assert main(arguments, environ=environment(accounts)) == 1
    output = capsys.readouterr().out
    assert "'restart_recovery' failed" in output and "the last run failed" in output
    backup.write_text(json.dumps({"lastSuccessAt": "2026-12-04T03:30:00Z", "snapshot": "abc", "lastError": None}))
    operations.write_text(json.dumps({"checks": {name: {"status": "passed"} for name in REQUIRED_OPERATION_CHECKS}}))
    assert main(arguments, environ=environment(accounts)) == 0


def test_lifecycle_tests_are_required_on_request_and_link_tokens_never_upload(tmp_path, accounts, capsys):
    path = report(tmp_path)
    assert main(["report", "--playwright", str(path), "--lifecycle"], environ=environment(accounts)) == 1
    assert "hosted-lifecycle.spec.ts" in capsys.readouterr().out
    leaked = tmp_path / "evidence.md"
    leaked.write_text("opened https://staging.example/#invite=" + "a" * 43)
    assert main(["report", "--playwright", str(path), "--scan", str(leaked)], environ=environment(accounts)) == 1
    assert "invite or reset link token" in capsys.readouterr().out
    leaked.write_text("opened https://staging.example/#invite=[redacted]")
    assert main(["report", "--playwright", str(path), "--scan", str(leaked)], environ=environment(accounts)) == 0


API_IMAGE = "sha256:" + "a" * 64
WEB_IMAGE = "sha256:" + "b" * 64
COMMIT = "1234567890abcdef1234567890abcdef12345678"
OLD_COMMIT = "a" * 40
CONTAINERS = {"api": "1" * 64, "web": "2" * 64, "render-worker": "3" * 64}
ORIGIN = "https://staging.example"


def observed_identity() -> dict:
    observed = {"provenanceVersion": 1, "commit": COMMIT, "origin": ORIGIN, "composeProject": "staging",
                "apiImageId": API_IMAGE, "webImageId": WEB_IMAGE, "services": {}}
    for name, container in CONTAINERS.items():
        observed["services"][name] = {"containerId": container, "imageId": WEB_IMAGE if name == "web" else API_IMAGE,
                                      "revision": COMMIT}
        if name != "web":
            observed["services"][name]["sandboxMount"] = "/run/manim-studio"
    observed["services"]["sandbox-broker"] = {
        "processId": 42, "socket": "/run/manim-studio/sandbox.sock", "imageId": API_IMAGE, "revision": COMMIT,
    }
    return observed


def final_evidence(tmp_path: Path, image: str = API_IMAGE, backup_hours_ago: float = 2) -> list[str]:
    stored = (datetime.now(UTC) - timedelta(hours=backup_hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    (tmp_path / "recovery.json").write_text(json.dumps({"apiImage": image, "checks": [
        {"name": name, "status": "passed"} for name in REQUIRED_RECOVERY_CHECKS]}))
    (tmp_path / "limits.json").write_text(json.dumps({"image": image, "checks": {
        name: {"status": "passed"} for name in REQUIRED_LIMIT_CHECKS}}))
    (tmp_path / "backup.json").write_text(json.dumps({"image": image, "lastSuccessAt": stored,
                                                      "snapshot": "abc", "lastError": None}))

    for key in ("identity", "identity-after"):
        (tmp_path / f"{key}.json").write_text(json.dumps(observed_identity()))
    return ["--recovery", str(tmp_path / "recovery.json"), "--limits", str(tmp_path / "limits.json"),
            "--backup", str(tmp_path / "backup.json"), "--identity", str(tmp_path / "identity.json"),
            "--identity-after", str(tmp_path / "identity-after.json"), "--commit", COMMIT]


def staging(accounts: Path) -> dict[str, str]:
    return environment(accounts, MANIM_STUDIO_E2E_HOSTED_URL="https://staging.example", MANIM_STUDIO_E2E_LOCAL_CERT=None)


def test_final_sign_off_fails_with_only_core_browser_results(tmp_path, accounts, capsys):
    assert main(["report", "--final", "--playwright", str(report(tmp_path))], environ=staging(accounts)) == 1
    output = capsys.readouterr().out
    for flag in ("--recovery", "--limits", "--backup", "--identity", "--identity-after"):
        assert f"needs {flag} evidence" in output


def test_final_sign_off_requires_the_lifecycle_tests(tmp_path, accounts, capsys):
    arguments = ["report", "--final", "--playwright", str(report(tmp_path)), *final_evidence(tmp_path)]
    assert main(arguments, environ=staging(accounts)) == 1
    assert "hosted-lifecycle.spec.ts" in capsys.readouterr().out


def test_final_sign_off_passes_with_full_evidence_from_the_deployed_images(tmp_path, accounts):
    arguments = ["report", "--final", "--playwright", str(report(tmp_path, include_lifecycle=True)),
                 *final_evidence(tmp_path)]
    assert main(arguments, environ=staging(accounts)) == 0


def test_final_sign_off_rejects_evidence_from_other_images_or_commits(tmp_path, accounts, capsys):
    path = str(report(tmp_path, include_lifecycle=True))
    arguments = ["report", "--final", "--playwright", path, *final_evidence(tmp_path, image="sha256:" + "c" * 64)]
    assert main(arguments, environ=staging(accounts)) == 1
    assert "not the deployed" in capsys.readouterr().out
    arguments = ["report", "--final", "--playwright", path, *final_evidence(tmp_path)][:-1] + ["fedcba98"]
    assert main(arguments, environ=staging(accounts)) == 1
    assert "not the commit being signed off" in capsys.readouterr().out


def test_scan_gates_uploads_on_credentials(tmp_path, accounts):
    upload = tmp_path / "upload"
    upload.mkdir()
    (upload / "report.json").write_text('{"ok": true}')
    assert main(["scan", str(upload)], environ=environment(accounts)) == 0
    (upload / "trace.txt").write_text(f"password={PASSWORDS['a']}")
    assert main(["scan", str(upload)], environ=environment(accounts)) == 1


def test_final_sign_off_rejects_a_stale_backup(tmp_path, accounts, capsys):
    arguments = ["report", "--final", "--playwright", str(report(tmp_path, include_lifecycle=True)),
                 *final_evidence(tmp_path, backup_hours_ago=30)]
    assert main(arguments, environ=staging(accounts)) == 1
    assert "more than 26 h" in capsys.readouterr().out


@pytest.mark.parametrize("component,field,value,diagnostic", [
    ("api", "revision", OLD_COMMIT, "api image OCI revision"),
    ("web", "revision", None, "web image OCI revision"),
    ("render-worker", "revision", COMMIT[:8], "render-worker image OCI revision"),
    ("sandbox-broker", "imageId", "sha256:" + "c" * 64, "sandbox-broker does not use the expected"),
    ("sandbox-broker", "processId", 0, "not the observed running systemd broker"),
    ("api", "sandboxMount", "/tmp/other-socket", "does not mount the observed broker"),
    ("web", "containerId", "short", "has no observed running container"),
])
def test_final_report_refuses_incomplete_or_mixed_runtime_provenance(tmp_path, accounts, capsys, component, field, value, diagnostic):
    args = ["report", "--final", "--playwright", str(report(tmp_path, include_lifecycle=True)), *final_evidence(tmp_path)]
    changed = observed_identity()
    changed["services"][component][field] = value
    for key in ("identity", "identity-after"):
        (tmp_path / f"{key}.json").write_text(json.dumps(changed))
    assert main(args, environ=staging(accounts)) == 1
    assert diagnostic in capsys.readouterr().out


def test_rejects_stamp_only_identity_or_a_deployment_change_during_checks(tmp_path, accounts, capsys):
    args = ["report", "--final", "--playwright", str(report(tmp_path, include_lifecycle=True)), *final_evidence(tmp_path)]
    (tmp_path / "identity-after.json").write_text(json.dumps({"commit": COMMIT, "origin": ORIGIN,
                                                            "apiImageId": API_IMAGE, "webImageId": WEB_IMAGE}))
    assert main(args, environ=staging(accounts)) == 1
    assert "observed immutable image provenance is missing" in capsys.readouterr().out
    changed = observed_identity()
    changed["services"]["web"]["containerId"] = "f" * 64
    (tmp_path / "identity-after.json").write_text(json.dumps(changed))
    assert main(args, environ=staging(accounts)) == 1
    assert "deployment changed during release checks" in capsys.readouterr().out
    del args[-2:]
    assert main(args, environ=staging(accounts)) == 1
    assert "full 40-character candidate SHA" in capsys.readouterr().out


@pytest.fixture
def identity_host(monkeypatch):
    revisions = {API_IMAGE: COMMIT, WEB_IMAGE: COMMIT, "sha256:" + "c" * 64: OLD_COMMIT}
    containers = {
        f"staging-{name}-1": [container, WEB_IMAGE if name == "web" else API_IMAGE, "true"]
        + (["/run/manim-studio"] if name != "web" else [])
        for name, container in CONTAINERS.items()
    }
    broker = {"pid": 42, "image": API_IMAGE, "apiOrigin": ORIGIN}
    calls = []

    def capture(*args):
        calls.append(args)
        if args[:2] == ("docker", "inspect"):
            if args[-1] == CONTAINERS["api"]:
                assert 'eq (index (split . "=") 0) "MANIM_STUDIO_PUBLIC_ORIGIN"' in args[-2]
                return f'{gate.PUBLIC_ORIGIN_KEY}={broker["apiOrigin"]}'
            return " ".join(containers[args[-1]])
        assert args[:3] == ("docker", "image", "inspect")
        assert gate.OCI_REVISION in args[-2]
        return args[-1] + " " + json.dumps(revisions[args[-1]])

    monkeypatch.setattr(gate, "_capture", capture)
    monkeypatch.setattr(gate, "_broker_image", lambda: (broker["pid"], broker["image"]))
    return revisions, containers, broker, calls


def test_identity_cli_observes_container_ids_and_pinned_image_metadata(identity_host, tmp_path):
    _, _, _, calls = identity_host
    out = tmp_path / "identity.json"
    assert main(["identity", "--compose-project", "staging", "--commit", COMMIT, "--origin", ORIGIN,
                 "--out", str(out)], environ={}) == 0
    assert json.loads(out.read_text()) == observed_identity()
    assert [args[-1] for args in calls if args[:3] == ("docker", "image", "inspect")] == [API_IMAGE, WEB_IMAGE]


@pytest.mark.parametrize("case,diagnostic", [
    ("stale-api", "not the commit being signed off"),
    ("stale-web", "web image OCI revision"),
    ("missing-web", "web image OCI revision"),
    ("wrong-worker", "render-worker does not use the expected immutable"),
    ("wrong-broker", "sandbox-broker does not use the expected immutable"),
    ("stopped-web", "Could not observe the running web container"),
    ("wrong-origin", "configured public origin differs"),
])
def test_identity_cli_does_not_stamp_candidate_sha_onto_wrong_images(identity_host, tmp_path, capsys, case, diagnostic):
    revisions, containers, broker, _ = identity_host
    other = "sha256:" + "c" * 64
    if case == "stale-api":
        revisions[API_IMAGE] = OLD_COMMIT
    elif case == "stale-web":
        revisions[WEB_IMAGE] = OLD_COMMIT
    elif case == "missing-web":
        revisions[WEB_IMAGE] = None
    elif case == "wrong-worker":
        containers["staging-render-worker-1"][1] = other
    elif case == "wrong-broker":
        broker["image"] = other
    elif case == "stopped-web":
        containers["staging-web-1"][2] = "false"
    elif case == "wrong-origin":
        broker["apiOrigin"] = "https://other.example"
    out = tmp_path / "identity.json"
    assert main(["identity", "--compose-project", "staging", "--commit", COMMIT, "--origin", ORIGIN,
                 "--out", str(out)], environ={}) == 1
    assert diagnostic in capsys.readouterr().err
    assert not out.exists()


def test_broker_image_is_read_from_the_live_systemd_process_argv(tmp_path, monkeypatch):
    proc = tmp_path / "proc"
    (proc / "42").mkdir(parents=True)
    source = proc / "42" / "cmdline"
    real_path = gate.Path
    monkeypatch.setattr(gate, "Path", lambda name: proc if name == "/proc" else real_path(name))
    pids = iter(["42", "42", "42", "42", "91"])

    def capture(*command):
        assert command == ("systemctl", "show", "--property=MainPID", "--value", "manim-studio-broker.service")
        return next(pids)

    monkeypatch.setattr(gate, "_capture", capture)
    args = [b"/usr/bin/python3", b"/opt/manim-studio/services/api/app/sandbox_transport.py", b"serve",
            b"/run/manim-studio/sandbox.sock", API_IMAGE.encode(), b""]
    source.write_bytes(b"\0".join(args))
    assert gate._broker_image() == (42, API_IMAGE)
    source.write_bytes(b"\0".join([*args[:4], b"manim-studio-render:beta", b""]))
    with pytest.raises(RuntimeError, match="immutable sandbox image ID"):
        gate._broker_image()
    source.write_bytes(b"\0".join(args))
    with pytest.raises(RuntimeError, match="changed while its identity"):
        gate._broker_image()


def test_final_report_cannot_replace_the_trusted_ci_sha_or_reuse_one_observation(tmp_path, accounts, capsys):
    args = ["report", "--final", "--playwright", str(report(tmp_path, include_lifecycle=True)), *final_evidence(tmp_path)]
    assert main(args, environ=staging(accounts) | {"GITHUB_SHA": OLD_COMMIT}) == 1
    assert "differs from the trusted GitHub candidate SHA" in capsys.readouterr().out
    args[args.index("--identity-after") + 1] = str(tmp_path / "identity.json")
    assert main(args, environ=staging(accounts)) == 1
    assert "requires separate observations" in capsys.readouterr().out


def test_public_staging_requests_cannot_schedule_or_upload_from_a_self_hosted_runner():
    jobs = yaml.safe_load((REPO / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    guard, staging_job = jobs["hosted-staging-eligibility"], jobs["hosted-release-gate"]
    assert guard["runs-on"] == "ubuntu-24.04" and guard["permissions"] == {}
    assert "environment" not in guard and "secrets." not in json.dumps(guard)
    assert 'if [[ "$REPOSITORY_PRIVATE" != true ]]' in guard["steps"][0]["run"]
    assert "github.event.repository.private == true && startsWith(github.ref, 'refs/tags/v')" in guard["if"]
    assert "inputs.hosted == 'staging'" in guard["if"] and "inputs.hosted == 'both'" in guard["if"]
    assert staging_job["needs"] == "hosted-staging-eligibility"
    assert "github.event.repository.private == true" in staging_job["if"]
    assert "ubuntu-" not in staging_job["runs-on"]
    for public_check in ("hosted-disposable-stack", "image-scan"):
        assert "hosted-staging-eligibility" not in json.dumps(jobs[public_check])


def test_hosted_compose_binds_all_runtime_services_to_prebuilt_images():
    base = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
    hosted = yaml.load((REPO / "docker-compose.hosted.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)["services"]
    assert all(service in base for service in ("api", "migrate", "render-worker", "web"))
    images = {role: hosted[role]["image"] for role in ("api", "migrate", "render-worker", "web")}
    assert len({images[role] for role in ("api", "migrate", "render-worker")}) == 1
    assert "MANIM_STUDIO_HOSTED_API_IMAGE" in images["api"] and "MANIM_STUDIO_HOSTED_WEB_IMAGE" in images["web"]
    assert all(hosted[role]["pull_policy"] == "never" for role in images)
    for image in ("api", "web"):
        source = (REPO / f"Dockerfile.{image}").read_text()
        assert "ARG MANIM_STUDIO_SOURCE_REVISION" in source
        assert 'org.opencontainers.image.revision="${MANIM_STUDIO_SOURCE_REVISION}"' in source

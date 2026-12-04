import json
import os
from pathlib import Path

import pytest

from scripts.check_hosted_release import (
    LIFECYCLE_BROWSER_TESTS,
    REQUIRED_BROWSER_TESTS,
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
           include_restore: bool = False) -> Path:
    statuses, annotations = statuses or {}, annotations or {}
    required = {**REQUIRED_BROWSER_TESTS, **({RESTORE_BROWSER_TEST[0]: (RESTORE_BROWSER_TEST[1],)} if include_restore else {})}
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

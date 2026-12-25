"""Release gate for the invite-only hosted beta.

    python3 services/api/scripts/check_hosted_release.py config [--final]
    python3 services/api/scripts/check_hosted_release.py report --playwright hosted.json [restore.json] \\
        [--recovery recovery.json] [--limits limits.json] [--rehearsal WORK/evidence] [--final] \\
        [--scan FILE_OR_DIR ...] [--summary gate.json]

`config` fails when the staging configuration a hosted run needs is missing or unsafe. `report` fails when any
required hosted test is missing, skipped, failed or flaky, when required evidence is missing or failed, or when
an uploaded file contains an account password or a session cookie. `--final` applies the rules for the final
HTTPS address: a publicly trusted certificate, a non-loopback origin, and no accepted host gaps.
Ordinary CI does not run this gate; it only runs the unit tests for it.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

REQUIRED_BROWSER_TESTS = {
    "hosted-beta.spec.ts": (
        "rejects anonymous, cross-site and signup requests before sign-in",
        "both accounts sign in, create, save, reopen, preview, render and download their own work",
        "each account owns an asset, a template, an AI run and a scene revision",
        "each account is denied the other account's records even with exact IDs",
        "mutating requests need the session's own CSRF token and the public Origin",
        "signing out revokes the session on the server and leaves the other account signed in",
    ),
}
LIFECYCLE_BROWSER_TESTS = ("hosted-lifecycle.spec.ts", (
    "an operator invite enrolls a new account through a single-use link",
    "a reset link sets a new password and signs out every session",
    "changing the password keeps this session and signs out the other browsers",
    "sign out everywhere ends every session of the account",
    "Download my data exports the account's own work and nothing else",
    "deleting the account refuses sign-in afterwards and leaves other accounts intact",
))
RESTORE_BROWSER_TEST = ("hosted-restore.spec.ts",
                        "restored accounts reopen every restored project and download its verified MP4 from History")
REQUIRED_RECOVERY_CHECKS = ("preflight", "queued_render_quota", "storage_quota_and_interrupted_upload",
                            "storage_quota_blocks_publication", "render_deletion_reclaims_storage",
                            "pool_interruption_retry", "worker_restart_retry",
                            "clean_final_state")
REQUIRED_LIMIT_CHECKS = ("cgroup_files", "memory_limit_enforced", "pids_limit_enforced", "cpu_limit_enforced",
                         "file_size_limit_enforced", "render_memory_profile", "isolation", "probe_cleanup")
REQUIRED_OPERATION_CHECKS = ("wall_clock_limit", "certificate_renewal", "restart_recovery")
REQUIRED_REHEARSAL_PHASES = ("legacy", "premigrate-backup", "upgrade", "backup", "downgrade", "restore", "rollback")
SESSION_COOKIE = re.compile(r"__Host-manim-studio=[A-Za-z0-9_-]{43}")
LINK_TOKEN = re.compile(r"#(?:invite|reset)=[A-Za-z0-9_-]{43}")
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
FULL_COMMIT = re.compile(r"[0-9a-f]{40}")
IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")
CONTAINER_ID = re.compile(r"[0-9a-f]{64}")
OCI_REVISION = "org.opencontainers.image.revision"
PUBLIC_ORIGIN_KEY = "MANIM_STUDIO_PUBLIC_ORIGIN"
BROKER_UNIT = "manim-studio-broker.service"
BROKER_SOCKET = PurePosixPath("/run/manim-studio/sandbox.sock")
CONTAINER_SERVICES = ("api", "web", "render-worker")
PROVENANCE_SERVICES = (*CONTAINER_SERVICES, "sandbox-broker")


def check_config(environ: dict[str, str], *, final: bool) -> list[str]:
    errors = []
    url = environ.get("MANIM_STUDIO_E2E_HOSTED_URL", "")
    parsed = urlsplit(url)
    if not url:
        errors.append("MANIM_STUDIO_E2E_HOSTED_URL is not set.")
    elif parsed.scheme != "https" or not parsed.hostname or url != f"https://{parsed.netloc}":
        errors.append("MANIM_STUDIO_E2E_HOSTED_URL must be one exact HTTPS origin without a path.")
    elif final and parsed.hostname in LOOPBACK:
        errors.append("The final release check must use the deployed HTTPS address, not loopback.")
    if environ.get("MANIM_STUDIO_E2E_HOSTED_AI") not in {"enabled", "disabled"}:
        errors.append("MANIM_STUDIO_E2E_HOSTED_AI must declare 'enabled' or 'disabled'.")
    if final and environ.get("MANIM_STUDIO_E2E_LOCAL_CERT") == "1":
        errors.append("The final address must present a trusted certificate; unset MANIM_STUDIO_E2E_LOCAL_CERT.")
    if environ.get("MANIM_STUDIO_E2E_REQUIRE_HOSTED") != "1":
        errors.append("Set MANIM_STUDIO_E2E_REQUIRE_HOSTED=1 so unconfigured hosted tests fail instead of skipping.")
    accounts_path = environ.get("MANIM_STUDIO_E2E_HOSTED_ACCOUNTS", "")
    if not accounts_path:
        errors.append("MANIM_STUDIO_E2E_HOSTED_ACCOUNTS is not set.")
        return errors
    path = Path(accounts_path)
    if not path.is_file():
        return [*errors, "MANIM_STUDIO_E2E_HOSTED_ACCOUNTS does not name a file."]
    if os.name == "posix" and path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        errors.append("The accounts file must not be readable by group or others (use mode 0600).")
    try:
        accounts = json.loads(path.read_text(encoding="utf-8-sig"))["accounts"]
        a, b = accounts["a"], accounts["b"]
        if not all(isinstance(item.get(field), str) and item[field] for item in (a, b) for field in ("username", "password")):
            raise KeyError
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return [*errors, "The accounts file needs accounts a and b with a username and password each."]
    if a["username"] == b["username"] or a["password"] == b["password"]:
        errors.append("Accounts a and b need separate usernames and passwords.")
    return errors


def playwright_tests(report: dict) -> dict[tuple[str, str], dict]:
    """Map (file name, title) to the final outcome and annotations of each test in a Playwright JSON report."""
    found: dict[tuple[str, str], dict] = {}

    def walk(suite: dict, file: str | None) -> None:
        file = Path(suite.get("file") or file or "").name
        for spec in suite.get("specs", []):
            for test in spec.get("tests", []):
                annotations = [*test.get("annotations", [])]
                for result in test.get("results", []):
                    annotations.extend(result.get("annotations", []))
                found[(Path(spec.get("file") or file).name, spec["title"])] = {
                    "status": test.get("status"), "annotations": annotations,
                    "results": [result.get("status") for result in test.get("results", [])]}
        for child in suite.get("suites", []):
            walk(child, file)

    for suite in report.get("suites", []):
        walk(suite, None)
    return found


def check_browser(reports: list[dict], required: dict[str, tuple[str, ...]]) -> tuple[list[str], list[str]]:
    tests = {key: value for report in reports for key, value in playwright_tests(report).items()}
    errors, gaps = [], []
    for file, titles in required.items():
        for title in titles:
            outcome = tests.get((file, title))
            if outcome is None:
                errors.append(f"{file}: '{title}' did not run.")
            elif outcome["status"] == "skipped":
                errors.append(f"{file}: '{title}' was skipped.")
            elif outcome["status"] == "flaky":
                errors.append(f"{file}: '{title}' only passed on retry ({outcome['results']}).")
            elif outcome["status"] != "expected":
                errors.append(f"{file}: '{title}' failed ({outcome['results']}).")
            gaps.extend(f"{file}: {item.get('description', '')}" for item in (outcome or {}).get("annotations", [])
                        if item.get("type") == "hosted-gap")
    return errors, gaps


def check_checks(name: str, evidence: dict, required: tuple[str, ...]) -> list[str]:
    results = evidence.get("checks", {})
    if isinstance(results, list):
        results = {item.get("name"): item for item in results}
    errors = []
    for check in required:
        status = (results.get(check) or {}).get("status")
        if status is None:
            errors.append(f"{name}: '{check}' did not run.")
        elif status not in {"passed", "gap"}:
            errors.append(f"{name}: '{check}' {status}.")
    return errors


def check_backup_status(status: dict, max_age_hours: float | None = None) -> list[str]:
    """backup_hosted.py's status file: a stored snapshot and no error since, recent enough at sign-off."""
    errors = []
    if max_age_hours is not None and status.get("lastSuccessAt"):
        age = datetime.now(UTC) - datetime.fromisoformat(status["lastSuccessAt"].replace("Z", "+00:00"))
        if age > timedelta(hours=max_age_hours):
            errors.append(f"backup: the last stored snapshot is {age} old (more than {max_age_hours:g} h).")
    if not status.get("lastSuccessAt") or not status.get("snapshot"):
        errors.append("backup: no successful encrypted snapshot was recorded.")
    if status.get("lastError"):
        errors.append(f"backup: the last run failed: {status['lastError']}")
    return errors


def _matches(pattern: re.Pattern[str], value: object) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def check_identity(identity: dict, commit: str | None, origin: str | None, evidence: dict[str, str | None],
                   *, final: bool = False) -> list[str]:
    """Final sign-off trusts the candidate SHA, not the operator's declaration of what runs."""
    errors = []
    revision = identity.get("commit")
    for field in ("commit", "apiImageId", "webImageId", "origin"):
        if not identity.get(field):
            errors.append(f"identity: '{field}' is missing.")
    if final and not _matches(FULL_COMMIT, commit):
        errors.append("identity: the commit being signed off must be the full 40-character candidate SHA.")
    if commit and revision != commit:
        errors.append("identity: the observed deployment is not the commit being signed off.")
    if final and not origin:
        errors.append("identity: the HTTPS origin tested by the release gate is required.")
    if origin and identity.get("origin") != origin:
        errors.append("identity: the deployment origin differs from the tested HTTPS origin.")
    if final:
        observed = identity.get("services")
        if identity.get("provenanceVersion") != 1 or not isinstance(observed, dict):
            errors.append("identity: observed immutable image provenance is missing; rerun deployment identity.")
        else:
            if not _matches(FULL_COMMIT, revision):
                errors.append("identity: the observed image revisions do not identify a full source commit.")
            for name in PROVENANCE_SERVICES:
                item = observed.get(name)
                if not isinstance(item, dict):
                    errors.append(f"identity: {name} has no observed image provenance.")
                    continue
                image = item.get("imageId")
                expected = identity.get("webImageId" if name == "web" else "apiImageId")
                if not _matches(IMAGE_ID, image) or image != expected:
                    errors.append(f"identity: {name} does not use the expected immutable deployed image ID.")
                if not _matches(FULL_COMMIT, item.get("revision")) or item["revision"] != commit or item["revision"] != revision:
                    errors.append(f"identity: {name} image OCI revision is missing or does not match the full candidate SHA.")
                if name == "sandbox-broker":
                    pid = item.get("processId")
                    if type(pid) is not int or pid < 1 or item.get("socket") != str(BROKER_SOCKET):
                        errors.append("identity: sandbox-broker is not the observed running systemd broker.")
                else:
                    if not _matches(CONTAINER_ID, item.get("containerId")):
                        errors.append(f"identity: {name} has no observed running container ID.")
                    if name != "web" and item.get("sandboxMount") != str(BROKER_SOCKET.parent):
                        errors.append(f"identity: {name} does not mount the observed broker socket directory read-only.")
    for name, image in evidence.items():
        if image is None:
            errors.append(f"{name}: the evidence does not name its image.")
        elif identity.get("apiImageId") and image != identity["apiImageId"]:
            errors.append(f"{name}: ran on image {image}, not the deployed {identity['apiImageId']}.")
    return errors


def _capture(*command: str) -> str:
    return subprocess.check_output(command, text=True, timeout=30).strip()


def _broker_image() -> tuple[int, str]:
    def main_pid() -> int:
        raw = _capture("systemctl", "show", "--property=MainPID", "--value", BROKER_UNIT)
        if not re.fullmatch(r"[1-9][0-9]*", raw):
            raise RuntimeError("The production render broker systemd service has no running main process.")
        return int(raw)

    pid = main_pid()
    with (Path("/proc") / str(pid) / "cmdline").open("rb") as stream:
        argv = stream.read(8193)
    # The broker is a host service, not a container. Read the actual running argv,
    # never broker.env: its current contents may not match an already-running service.
    args = argv.removesuffix(b"\0").split(b"\0")
    if (len(argv) > 8192 or not argv.endswith(b"\0") or len(args) != 5 or args[0] != b"/usr/bin/python3"
            or not os.fsdecode(args[1]).endswith("/services/api/app/sandbox_transport.py")
            or not PurePosixPath(os.fsdecode(args[1])).is_absolute()
            or args[2:4] != [b"serve", os.fsencode(str(BROKER_SOCKET))]):
        raise RuntimeError("The running systemd broker does not use the documented production command and socket.")
    image = os.fsdecode(args[4])
    if not _matches(IMAGE_ID, image):
        raise RuntimeError("The running systemd broker does not use an immutable sandbox image ID.")
    if main_pid() != pid:
        raise RuntimeError("The systemd render broker changed while its identity was being observed.")
    return pid, image


def deployment_identity(project: str, commit: str, origin: str) -> dict:
    """Observe running container IDs and their immutable images; do not stamp a supplied claim into evidence."""
    if not _matches(FULL_COMMIT, commit):
        raise ValueError("Supply the full 40-character candidate SHA.")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", project):
        raise ValueError("Invalid staging Compose project name.")
    revisions: dict[str, str | None] = {}

    def provenance(image: str) -> dict:
        if image not in revisions:
            template = '{{.Id}} {{json (index .Config.Labels "' + OCI_REVISION + '")}}'
            inspected_id, label = _capture("docker", "image", "inspect", "--format", template, image).split(" ", 1)
            if inspected_id != image:
                raise RuntimeError("Docker did not return the requested immutable image ID.")
            revisions[image] = json.loads(label)
        return {"imageId": image, "revision": revisions[image]}

    services = {}
    for name in CONTAINER_SERVICES:
        template = '{{.Id}} {{.Image}} {{.State.Running}}'
        if name != "web":
            # Only observe the one mount that must lead to the same broker we inspect.
            template += ('{{range .Mounts}}{{if eq .Destination "/run/manim-studio"}} {{.Source}}'
                         '{{if .RW}}:rw{{end}}{{end}}{{end}}')
        parts = _capture("docker", "inspect", "--type=container", "--format", template, f"{project}-{name}-1").split()
        if (len(parts) != (3 if name == "web" else 4) or not _matches(CONTAINER_ID, parts[0])
                or not _matches(IMAGE_ID, parts[1]) or parts[2] != "true"):
            raise RuntimeError(f"Could not observe the running {name} container and its immutable image ID.")
        services[name] = {"containerId": parts[0], **provenance(parts[1])}
        if name != "web":
            services[name]["sandboxMount"] = parts[3]

    # Never emit a container's environment: filter inside Docker's template to the public setting only.
    selected_origin = _capture(
        "docker", "inspect", "--type=container", "--format",
        '{{range .Config.Env}}{{if eq (index (split . "=") 0) "' + PUBLIC_ORIGIN_KEY + '"}}{{println .}}{{end}}{{end}}',
        services["api"]["containerId"],
    )
    if selected_origin != f"{PUBLIC_ORIGIN_KEY}={origin}":
        raise RuntimeError("The running API's configured public origin differs from the requested HTTPS origin.")
    observed_origin = selected_origin.partition("=")[2]
    pid, broker_image = _broker_image()
    services["sandbox-broker"] = {"processId": pid, "socket": str(BROKER_SOCKET), **provenance(broker_image)}
    # 'commit' and 'origin' are observed values, never a supplied assertion written into evidence.
    observed = {"provenanceVersion": 1, "commit": services["api"]["revision"], "origin": observed_origin,
                "composeProject": project, "apiImageId": services["api"]["imageId"],
                "webImageId": services["web"]["imageId"], "services": services}
    errors = check_identity(observed, commit, origin, {}, final=True)
    if errors:
        raise RuntimeError(" ".join(errors))
    return observed


def check_rehearsal(directory: Path) -> list[str]:
    errors = [f"rehearsal: phase '{path.stem}' failed." for path in sorted(directory.glob("*.failed.json"))]
    for phase in REQUIRED_REHEARSAL_PHASES:
        if not (directory / f"{phase}.json").is_file():
            errors.append(f"rehearsal: phase '{phase}' has no evidence.")
    restore = directory / "restore.json"
    if restore.is_file() and not json.loads(restore.read_text(encoding="utf-8")).get("verifiedMp4s"):
        errors.append("rehearsal: the restore verified no MP4.")
    return errors


def scan_for_secrets(paths: list[Path], secrets: list[str]) -> list[str]:
    errors = []
    files = [item for path in paths for item in ([path] if path.is_file() else sorted(path.rglob("*"))) if item.is_file()]
    for file in files:
        content = file.read_bytes()
        if any(secret.encode() in content for secret in secrets if len(secret) >= 8):
            errors.append(f"{file} contains an account password.")
        text = content.decode("latin-1")
        if SESSION_COOKIE.search(text):
            errors.append(f"{file} contains a session cookie.")
        if LINK_TOKEN.search(text):
            errors.append(f"{file} contains an account invite or reset link token.")
    return errors


def account_passwords(files: list[Path], environ: dict[str, str]) -> list[str]:
    paths = [*files] + ([Path(environ["MANIM_STUDIO_E2E_HOSTED_ACCOUNTS"])]
                        if environ.get("MANIM_STUDIO_E2E_HOSTED_ACCOUNTS") else [])
    return [item.get("password", "") for path in paths if path.is_file()
            for item in load(path).get("accounts", {}).values()]


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def main(argv: list[str] | None = None, environ: dict[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    config = commands.add_parser("config")
    config.add_argument("--final", action="store_true")
    identity = commands.add_parser("identity", help="record the running deployment's commit, images and origin")
    identity.add_argument("--compose-project", required=True)
    identity.add_argument("--commit", required=True)
    identity.add_argument("--origin", required=True)
    identity.add_argument("--out", type=Path, required=True)
    scan = commands.add_parser("scan", help="fail if files that will be uploaded hold credentials")
    scan.add_argument("paths", type=Path, nargs="+")
    scan.add_argument("--secrets", type=Path, nargs="*", default=[])
    report = commands.add_parser("report")
    report.add_argument("--playwright", type=Path, nargs="+", required=True, help="Playwright JSON reports")
    report.add_argument("--recovery", type=Path)
    report.add_argument("--limits", type=Path)
    report.add_argument("--rehearsal", type=Path, help="the rehearsal's evidence directory")
    report.add_argument("--lifecycle", action="store_true", help="require the account lifecycle browser tests")
    report.add_argument("--operations", type=Path, help="verify_host_operations.py evidence")
    report.add_argument("--backup", type=Path, help="backup_hosted.py status file")
    report.add_argument("--final", action="store_true",
                        help="release sign-off: requires lifecycle, recovery, limits, backup and identity evidence")
    report.add_argument("--identity", type=Path, help="the deployment identity observed before checks")
    report.add_argument("--identity-after", type=Path, help="the deployment identity observed after checks")
    report.add_argument("--commit", help="the commit being signed off (default: GITHUB_SHA)")
    report.add_argument("--scan", type=Path, nargs="*", default=[], help="files or directories that will be uploaded")
    report.add_argument("--secrets", type=Path, nargs="*", default=[],
                        help="more accounts files whose passwords must not appear in uploaded files")
    report.add_argument("--summary", type=Path)
    args = parser.parse_args(argv)
    environ = dict(os.environ if environ is None else environ)
    gaps: list[str] = []
    if args.command == "identity":
        try:
            recorded = deployment_identity(args.compose_project, args.commit, args.origin)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            print(f"FAIL deployment identity: {error}", file=sys.stderr)
            return 1
        args.out.write_text(json.dumps(recorded, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(recorded, indent=2))
        return 0
    if args.command == "scan":
        errors = scan_for_secrets([path for path in args.paths if path.exists()], account_passwords(args.secrets, environ))
        for error in errors:
            print(f"FAIL {error}")
        print("No credentials found." if not errors else f"Credential scan failed with {len(errors)} problem(s).")
        return 1 if errors else 0
    if args.command == "config":
        errors = check_config(environ, final=args.final)
    else:
        if args.final:
            # Sign-off needs the whole evidence set, not just the browser suites.
            args.lifecycle = True
            required_evidence = {"--recovery": args.recovery, "--limits": args.limits, "--backup": args.backup,
                                 "--identity": args.identity, "--identity-after": args.identity_after}
            for flag, value in required_evidence.items():
                if value is None:
                    print(f"FAIL Release sign-off needs {flag} evidence.")
            if None in required_evidence.values():
                print("Hosted release gate failed: required evidence was not supplied.")
                return 1
        required = dict(REQUIRED_BROWSER_TESTS)
        if args.rehearsal:
            required[RESTORE_BROWSER_TEST[0]] = (RESTORE_BROWSER_TEST[1],)
        if args.lifecycle:
            required[LIFECYCLE_BROWSER_TESTS[0]] = LIFECYCLE_BROWSER_TESTS[1]
        missing = [path for path in [*args.playwright, args.recovery, args.limits, args.operations, args.backup,
                                     args.identity, args.identity_after] if path and not path.is_file()]
        if args.rehearsal and not args.rehearsal.is_dir():
            missing.append(args.rehearsal)
        errors = [f"{path} is missing; its checks did not complete." for path in missing]
        found, gaps = check_browser([load(path) for path in args.playwright if path.is_file()], required)
        errors += found
        if args.recovery and args.recovery.is_file():
            recovery = load(args.recovery)
            errors += check_checks("recovery", recovery, REQUIRED_RECOVERY_CHECKS)
            gaps += recovery.get("gaps", [])
        if args.limits and args.limits.is_file():
            limits = load(args.limits)
            errors += check_checks("render limits", limits, REQUIRED_LIMIT_CHECKS)
            gaps += limits.get("gaps", [])
        if args.operations and args.operations.is_file():
            errors += check_checks("host operations", load(args.operations), REQUIRED_OPERATION_CHECKS)
        if args.backup and args.backup.is_file():
            errors += check_backup_status(load(args.backup), 26 if args.final else None)
        if args.rehearsal and args.rehearsal.is_dir():
            errors += check_rehearsal(args.rehearsal)
        if args.final and gaps:
            errors += [f"Open gap at the final address: {gap}" for gap in gaps]
        if args.identity and args.identity.is_file():
            evidence_images = {}
            if args.recovery and args.recovery.is_file():
                evidence_images["recovery"] = load(args.recovery).get("apiImage")
            if args.limits and args.limits.is_file():
                evidence_images["render limits"] = load(args.limits).get("image")
            if args.backup and args.backup.is_file():
                evidence_images["backup"] = load(args.backup).get("image")
            identity_before = load(args.identity)
            ci_commit = environ.get("GITHUB_SHA")
            if args.final and ci_commit and args.commit and args.commit != ci_commit:
                errors.append("identity: requested commit differs from the trusted GitHub candidate SHA.")
            expected_commit = ci_commit or args.commit
            expected_origin = environ.get("MANIM_STUDIO_E2E_HOSTED_URL")
            errors += check_identity(identity_before, expected_commit, expected_origin, evidence_images, final=args.final)
            if args.identity_after and args.identity_after.is_file():
                if args.final and args.identity.samefile(args.identity_after):
                    errors.append("identity: final sign-off requires separate observations before and after the checks.")
                identity_after = load(args.identity_after)
                errors += check_identity(identity_after, expected_commit, expected_origin, {}, final=args.final)
                if identity_before != identity_after:
                    errors.append("identity: deployment changed during release checks.")
        errors += scan_for_secrets([path for path in [*args.playwright, *args.scan] if path.exists()],
                                   account_passwords(args.secrets, environ))
    for gap in gaps:
        print(f"GAP  {gap}")
    for error in errors:
        print(f"FAIL {error}")
    if args.command == "report" and args.summary:
        args.summary.write_text(json.dumps({"passed": not errors, "errors": errors, "gaps": gaps}, indent=2) + "\n",
                                encoding="utf-8")
    print("Hosted release gate passed." if not errors else f"Hosted release gate failed with {len(errors)} problem(s).")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())

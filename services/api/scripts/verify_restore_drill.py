"""Restore drill on the intended host: record what two accounts hold, then check a restored stack serves the same.

    python3 verify_restore_drill.py record  --origin https://staging.example --accounts accounts.json --out before.json
    # take a backup, restore it into a clean stack (backup_hosted.py restore, then load, then compose up)
    python3 verify_restore_drill.py compare --origin https://staging.example --accounts accounts.json \\
        --before before.json --started-at 2026-12-05T03:00:00Z --out restore.json

`compare` reopens every recorded project, downloads every recorded MP4, and checks it against its manifest and the
SHA-256 recorded before the backup. It also checks that neither account can open the other's projects. Its output is
the evidence for e2e/hosted-restore.spec.ts (MANIM_STUDIO_E2E_RESTORE_EVIDENCE), which reopens them in the browser.
No credentials are written to either file.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import ssl
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rehearse_hosted_restore import Rehearsal  # noqa: E402
from verify_hosted_recovery import StagingAccount  # noqa: E402


def accounts(path: Path, origin: str, context: ssl.SSLContext) -> dict[str, StagingAccount]:
    stored = json.loads(path.read_text(encoding="utf-8-sig"))["accounts"]
    return {key: StagingAccount(origin, stored[key]["username"], stored[key]["password"], context) for key in ("a", "b")}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("record", "compare"))
    parser.add_argument("--origin", required=True)
    parser.add_argument("--accounts", type=Path, required=True)
    parser.add_argument("--before", type=Path, help="the record output (compare only)")
    parser.add_argument("--started-at", help="when the restore began, ISO 8601, to report the recovery time")
    parser.add_argument("--ca-file", help="trust this certificate instead of the system store")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    context = ssl.create_default_context(cafile=args.ca_file)
    signed_in = accounts(args.accounts, args.origin, context)
    current = {key: Rehearsal.snapshot(account) for key, account in signed_in.items()}
    if args.action == "record":
        if not any(render["sha256"] for value in current.values() for render in value["renders"]):
            parser.error("Record after at least one account has a verified MP4, so the drill can check one.")
        args.out.write_text(json.dumps({"recordedAt": datetime.now(UTC).isoformat(), **current}, indent=2) + "\n",
                            encoding="utf-8")
        print(f"Recorded {sum(len(v['projects']) for v in current.values())} projects and "
              f"{sum(len(v['renders']) for v in current.values())} renders.")
        return
    if args.before is None:
        parser.error("compare needs --before")
    before = json.loads(args.before.read_text(encoding="utf-8"))
    verified = []
    for key, account in signed_in.items():
        assert current[key] == before[key], f"Account {key} differs after the restore"
        for project in current[key]["projects"]:
            assert account.get(f"/api/projects/{project['id']}")["name"] == project["name"]
            assert account.get(f"/api/projects/{project['id']}/scenes"), "A restored project has no scenes"
        for render in current[key]["renders"]:
            if render["sha256"] is None:
                continue
            manifest = account.get(f"/api/renders/{render['id']}/manifest")
            status, _, movie = account.call(f"/api/renders/{render['id']}/artifacts")
            digest = hashlib.sha256(movie).hexdigest()
            assert status == 200 and digest == render["sha256"] == manifest["verification"]["sha256"], render
            verified.append({"account": key, "render": render["id"], "project": render["project"], "sha256": digest})
        other = signed_in["b" if key == "a" else "a"]
        for project in current[key]["projects"]:
            assert other.call(f"/api/projects/{project['id']}")[0] == 404, "Isolation changed after the restore"
    assert verified, "The restored stack served no verified MP4"
    evidence = {"origin": args.origin, "checkedAt": datetime.now(UTC).isoformat(), "verifiedMp4s": verified,
                "projects": {key: [project["id"] for project in value["projects"]] for key, value in current.items()}}
    if args.started_at:
        started = datetime.fromisoformat(args.started_at.replace("Z", "+00:00"))
        evidence["secondsToAllVerified"] = round((datetime.now(UTC) - started).total_seconds(), 1)
    args.out.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print(f"Verified {len(verified)} restored MP4s against their manifests and the pre-backup record.")


if __name__ == "__main__":
    main()

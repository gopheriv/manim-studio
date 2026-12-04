"""Measure an export and previews at the same time on a hosted stack.

    python3 services/api/scripts/measure_export_preview.py https://staging.example --accounts accounts.json \\
        --evidence export-preview.json [--ca-file site.crt]

Account a starts a 1080p export. While it renders, account b requests a preview frame (timed). Account a also asks
for a preview, which the per-account limit (one active render, previews included) refuses until a's export finishes.
The export must still publish a verified MP4. No credentials are written to the evidence.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import ssl
import sys
import time
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_compose_rendering import SCENE, wait_for  # noqa: E402
from verify_hosted_recovery import LONG_SCENE, StagingAccount, terminal_job  # noqa: E402


def preview(account: StagingAccount) -> tuple[int, float, str]:
    started = time.monotonic()
    status, _, body = account.call("/api/graphs/preview-frame",
                                   {**{key: SCENE[key] for key in ("graph", "timeline", "scene")}, "time": 0.2}, timeout=300)
    return status, round(time.monotonic() - started, 1), body[:200].decode(errors="replace") if status != 200 else ""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("origin")
    parser.add_argument("--accounts", type=Path, required=True)
    parser.add_argument("--ca-file")
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    context = ssl.create_default_context(cafile=args.ca_file)
    stored = json.loads(args.accounts.read_text(encoding="utf-8-sig"))["accounts"]
    a, b = (StagingAccount(args.origin, stored[key]["username"], stored[key]["password"], context) for key in ("a", "b"))

    idle_status, idle_seconds, _ = preview(b)
    assert idle_status == 200, f"Baseline preview failed: {idle_status}"
    started = time.monotonic()
    status, _, body = a.call("/api/renders", LONG_SCENE, key=uuid4().hex)
    assert status == 202, (status, body[:300])
    job = json.loads(body)
    wait_for(lambda: a.get(f"/api/renders/{job['id']}")["status"] == "running", "The export did not start", 180)
    during_status, during_seconds, during_detail = preview(b)
    own_status, _, own_detail = preview(a)
    exported = terminal_job(a, job["id"], timeout=600)
    export_seconds = round(time.monotonic() - started, 1)
    assert exported["status"] == "succeeded", exported
    manifest = a.get(exported["manifestUrl"])
    status, _, movie = a.call(exported["artifactUrl"])
    assert status == 200 and manifest["verification"]["sha256"] == hashlib.sha256(movie).hexdigest()
    result = {
        "origin": args.origin,
        "previewIdleSeconds": idle_seconds,
        "previewDuringOtherAccountsExport": {"status": during_status, "seconds": during_seconds, "detail": during_detail},
        "previewDuringOwnExport": {"status": own_status, "detail": own_detail},
        "exportSeconds": export_seconds, "exportJob": job["id"], "exportSha256": manifest["verification"]["sha256"],
    }
    args.evidence.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    assert during_status == 200, f"Another account's preview failed during an export: {during_status} {during_detail}"
    assert own_status == 429 and "busy" in own_detail, f"The exporting account's preview was not held: {own_status}"


if __name__ == "__main__":
    main()

"""Measure live graph generation and diagnosed repairs through Manim Studio's proposal endpoint."""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import os
import statistics
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter, sleep
from unittest.mock import patch

API_ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(API_ROOT))

from fastapi.testclient import TestClient

from app.compiler import compile_graph
from app.graph_patches import AIProposalRequest, GraphProposalReview, PatchApplication, apply_graph_patch
from app.verification.math import verify_symbolic_claims
from app.registry import COMPONENT_BY_ID
from app.schemas import GraphNode, RenderJobResponse, SymbolicClaim
from app.render_identity import ArtifactManifest
from app.telemetry import logger


DATASET = API_ROOT / "tests" / "fixtures" / "generation_eval.json"
REPAIR_DATASET = DATASET.with_name("repair_eval.json")
GATES = {"firstPassPatchValidity": .85, "patchValidityAfterRepair": .95}


class Observations(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.events: list[dict] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.events.append(json.loads(record.getMessage()))


def proposal_request(case: dict) -> AIProposalRequest:
    mode = case.get("mode", "generate")
    preview = {"pixelWidth": 320, "pixelHeight": 180, "frameRate": 12} if mode == "repair" else {}
    return AIProposalRequest.model_validate({"mode": mode, "prompt": case["prompt"],
                                            "graph": case.get("graph", {}), "timeline": case.get("timeline", []),
                                            "scene": case.get("scene", preview)})


def matches_parameters(node: GraphNode, expected: dict) -> bool:
    defaults = COMPONENT_BY_ID[node.component_id]["parameters"]
    return all(node.parameters.get(key, defaults[key]["default"]) == value for key, value in expected.items())


def equivalent(expression: str, expected: str) -> bool:
    if not expression:
        return False
    claim = SymbolicClaim(operation="equivalent", expression=expression, expected=expected)
    return verify_symbolic_claims([claim])[0].status == "verified"


def grade_repair(expected: dict, base: AIProposalRequest, proposal: GraphProposalReview) -> list[str]:
    nodes = [{**node.model_dump(by_alias=True), **expected.get("nodes", {}).get(node.id, {})}
             for node in base.graph.nodes]
    events = [{**event.model_dump(by_alias=True), **expected.get("events", {}).get(event.id, {})}
              for event in base.timeline]
    base_edges = {edge.id: edge for edge in base.graph.edges}
    retained_edges = {edge.id: edge for edge in proposal.graph.edges if edge.id in base_edges}
    new_edges = [edge.model_dump(by_alias=True, exclude={"id"})
                 for edge in proposal.graph.edges if edge.id not in base_edges]
    expected_edges = expected.get("connections", [])
    failures = []
    if nodes != [node.model_dump(by_alias=True) for node in proposal.graph.nodes]:
        failures.append("repair_nodes")
    if events != [event.model_dump(by_alias=True) for event in proposal.timeline]:
        failures.append("repair_timeline")
    if retained_edges != base_edges or new_edges != expected_edges:
        failures.append("repair_connections")
    if proposal.scene != base.scene:
        failures.append("repair_scene_settings")
    if [operation.op for operation in proposal.patch.operations] != expected["operations"]:
        failures.append("repair_operations")
    if not proposal.repair_evidence or not proposal.patch.evidence_ids:
        failures.append("repair_evidence")
    return failures


def grade(case: dict, base: AIProposalRequest, proposal: GraphProposalReview) -> tuple[list[str], bool | None]:
    if base.mode == "repair":
        return grade_repair(case["repair"], base, proposal), None
    graph = proposal.graph
    nodes = {node.id: node for node in graph.nodes}
    failures = []
    for expected in case.get("nodes", []):
        if not any(node.component_id == expected["component"] and matches_parameters(node, expected["parameters"])
                   for node in graph.nodes):
            failures.append(f"node:{expected['component']}")
    for expected in case.get("events", []):
        if not any(nodes[event.node_id].component_id == expected["component"]
                   and ("start" not in expected or event.start == expected["start"])
                   and ("duration" not in expected or event.duration == expected["duration"])
                   for event in proposal.timeline):
            failures.append(f"event:{expected['component']}")
    for expected in case.get("connections", []):
        if not any(nodes[edge.source].component_id == expected["source"]
                   and ("sourceId" not in expected or edge.source == expected["sourceId"])
                   and nodes[edge.target].component_id == expected["target"]
                   and edge.target_handle == expected["handle"]
                   and matches_parameters(nodes[edge.source], expected.get("parameters", {}))
                   for edge in graph.edges):
            failures.append(f"connection:{expected['target']}.{expected['handle']}")
    if (any(nodes.get(node.id) != node for node in base.graph.nodes)
            or any(edge not in graph.edges for edge in base.graph.edges)
            or any(event not in proposal.timeline for event in base.timeline)):
        failures.append("base_changed")
    math_checks = []
    if expected := case.get("expression"):
        matched = any(node.component_id == expected["component"]
                      and equivalent(str(node.parameters.get("expression", "")), expected["expected"])
                      for node in graph.nodes)
        math_checks.append(matched)
        if not matched:
            failures.append("expression")
    if expected := case.get("proof"):
        proved = any(finding.status == "verified" and not finding.override and finding.property == expected["operation"]
                     and equivalent(finding.expression, expected["expression"])
                     and equivalent(finding.expected, expected["expected"])
                     for finding in proposal.math_findings)
        math_checks.append(proved)
        if not proved:
            failures.append("proof")
    return failures, all(math_checks) if math_checks else None


def verify_render(client: TestClient, proposal: GraphProposalReview) -> dict:
    started = perf_counter()
    body = proposal.model_dump(mode="json", by_alias=True, include={"graph", "timeline", "scene"})
    submitted = client.post("/api/renders", json=body)
    if submitted.status_code != 202:
        return {"verified": False, "status": f"submit_http_{submitted.status_code}"}
    job = RenderJobResponse.model_validate(submitted.json())
    job_url = f"/api/renders/{job.id}"
    while job.status in {"queued", "running"}:
        if perf_counter() - started > 300:
            client.post(job_url + "/cancel")
            return {"verified": False, "status": "timeout"}
        sleep(.5)
        polled = client.get(job_url)
        if polled.status_code != 200:
            client.post(job_url + "/cancel")
            return {"verified": False, "status": f"poll_http_{polled.status_code}"}
        job = RenderJobResponse.model_validate(polled.json())
    if job.status != "succeeded" or not job.manifest_url or not job.artifact_url:
        return {"verified": False, "status": job.status, "diagnostics": [issue.code for issue in job.diagnostics]}
    manifest_response = client.get(job.manifest_url)
    download = client.get(job.artifact_url)
    if manifest_response.status_code != 200 or download.status_code != 200:
        return {"verified": False, "status": "artifact_unavailable"}
    manifest = ArtifactManifest.model_validate(manifest_response.json())
    verification = manifest.verification
    verified = (verification.decoded and manifest.identity.ir_digest == proposal.ir_digest
                and verification.sha256 == hashlib.sha256(download.content).hexdigest())
    return {"verified": verified, "status": job.status, "durationMs": round((perf_counter() - started) * 1000),
            "sha256": verification.sha256, "width": verification.width, "height": verification.height,
            "visualStatus": job.visual_status, "visualFindings": job.visual_finding_count}


def measure_case(client: TestClient, case: dict, capture: Observations, *, render: bool = False) -> dict:
    base = proposal_request(case)
    base_codes = []
    if base.mode == "repair":
        initial = compile_graph(base.graph, base.timeline, base.scene)
        base_codes = sorted({issue.code for issue in initial.issues})
        if initial.valid or case["repair"]["diagnostic"] not in base_codes:
            raise ValueError(f"Repair fixture {case['id']} must reproduce its declared compiler diagnostic.")
    capture.events.clear()
    started = perf_counter()
    response = client.post("/api/ai/proposals", json=base.model_dump(mode="json", by_alias=True))
    latency = round((perf_counter() - started) * 1000)
    request_id = response.headers.get("X-Request-ID")
    events = [event for event in capture.events if event.get("request_id") == request_id]
    model_calls = [event for event in events if event.get("stage") == "model_generation"]
    repairs = sum(event["operation"] == "repair" for event in model_calls)
    drafts = [event for event in events if event["event"] == "generation_draft"]
    usage = [event for event in events if event["event"] == "model_usage"]
    valid = False
    render_result = None
    operations = []
    math_passed = False if "expression" in case or "proof" in case else None
    if response.status_code == 200:
        proposal = GraphProposalReview.model_validate(response.json())
        applied = apply_graph_patch(PatchApplication(graph=base.graph, timeline=base.timeline, scene=base.scene,
                                                     patch=proposal.patch))
        compiled = compile_graph(applied.graph, applied.timeline, applied.scene)
        valid = bool(proposal.patch.operations) and compiled.valid and bool(compiled.code) and (
            applied.ir_digest == proposal.ir_digest == compiled.ir_digest
            and (applied.graph, applied.timeline, applied.scene) == (proposal.graph, proposal.timeline, proposal.scene)
        )
        failures, math_passed = grade(case, base, proposal)
        operations = [operation.op for operation in proposal.patch.operations]
        if not valid:
            failures.append("patch_validation")
        if render and valid and not failures:
            render_result = verify_render(client, proposal)
            if not render_result["verified"]:
                failures.append("render_verification")
    else:
        failures = [f"http_{response.status_code}"]
        if response.headers.get("Content-Type", "").startswith("application/json"):
            detail = response.json().get("detail")
            if isinstance(detail, list):
                failures.extend(sorted({item["code"] for item in detail if isinstance(item, dict) and "code" in item}))
        failures.extend(sorted({f"{event['stage']}:{event['error_type']}" for event in events
                                if event.get("outcome") == "error" and "stage" in event}))
    if request_id is None or not events:
        failures.append("missing_request_telemetry")
    if base.mode == "repair" and repairs != 1:
        failures.append("repair_attempt_count")
    known_usage = bool(usage) and len(usage) == len(model_calls) and all(
        "input_tokens" in item and "output_tokens" in item for item in usage)
    return {"id": case["id"], "status": response.status_code, "latencyMs": latency,
            "modelMs": sum(item["duration_ms"] for item in model_calls),
            "firstPassValid": valid and repairs == 0 and bool(model_calls) if base.mode == "generate" else None,
            "patchValid": valid, "baseDiagnostics": base_codes, "operations": operations, "render": render_result,
            "repairAttempts": repairs, "taskPassed": valid and not failures, "mathPassed": math_passed,
            "failures": failures, "draftNodes": sum(item["nodes"] for item in drafts),
            "unregisteredNodes": sum(item["unregistered_nodes"] for item in drafts),
            "unretrievedNodes": sum(item["unretrieved_nodes"] for item in drafts),
            "inputTokens": sum(item["input_tokens"] for item in usage) if known_usage else None,
            "outputTokens": sum(item["output_tokens"] for item in usage) if known_usage else None}


def summarize(rows: list[dict], pricing: tuple[float, float] | None = None) -> dict:
    cases = len(rows)
    repaired = [row for row in rows if row["repairAttempts"]]
    math_cases = [row for row in rows if row["mathPassed"] is not None]
    metered = [row for row in rows if row["inputTokens"] is not None]
    times = sorted(row["latencyMs"] for row in rows)
    generation = [row for row in rows if row["firstPassValid"] is not None]
    first_pass = sum(row["firstPassValid"] for row in generation) / len(generation) if generation else None
    final_validity = sum(row["patchValid"] for row in rows) / cases
    passed = sum(row["taskPassed"] for row in rows)
    input_tokens = sum(row["inputTokens"] for row in metered) if len(metered) == cases else None
    output_tokens = sum(row["outputTokens"] for row in metered) if len(metered) == cases else None
    nodes = sum(row["draftNodes"] for row in rows)
    return {"cases": cases, "firstPassPatchValidity": first_pass, "patchValidityAfterRepair": final_validity,
            "gatesPassed": (first_pass is None or first_pass >= GATES["firstPassPatchValidity"])
            and final_validity >= GATES["patchValidityAfterRepair"],
            "tasksPassed": passed, "mathPassed": sum(row["mathPassed"] for row in math_cases), "mathCases": len(math_cases),
            "repairCases": len(repaired), "repairSuccessRate": (sum(row["taskPassed"] for row in repaired) / len(repaired)) if repaired else None,
            "verifiedRenders": sum(bool(row["render"] and row["render"]["verified"]) for row in rows),
            "averageRepairAttempts": statistics.mean(row["repairAttempts"] for row in rows),
            "draftNodes": nodes, "unregisteredNodeFrequency": sum(row["unregisteredNodes"] for row in rows) / nodes if nodes else None,
            "unretrievedNodes": sum(row["unretrievedNodes"] for row in rows), "medianMs": statistics.median(times),
            "p95Ms": times[math.ceil(.95 * cases) - 1], "inputTokens": input_tokens, "outputTokens": output_tokens,
            "meteredCases": len(metered), "userAcceptance": None,
            "estimatedUsdPerSuccessfulTask": ((pricing[0] * input_tokens + pricing[1] * output_tokens) / 1_000_000 / passed)
            if pricing and input_tokens is not None and output_tokens is not None and passed else None,
            "failureCounts": dict(Counter(failure for row in rows for failure in row["failures"]))}


def run(client: TestClient, cases: list[dict], *, render: bool = False, progress: bool = False) -> list[dict]:
    capture = Observations()
    old_level, old_propagate = logger.level, logger.propagate
    logger.setLevel(logging.INFO)
    logger.propagate = False
    logger.addHandler(capture)
    try:
        with patch("app.retrieval.knowledge._configured_semantic_adapters", return_value=None):
            rows = []
            for case in cases:
                if progress:
                    print(f"Evaluating {case['id']}", file=sys.stderr, flush=True)
                rows.append(measure_case(client, case, capture, render=render))
            return rows
    finally:
        logger.removeHandler(capture)
        logger.setLevel(old_level)
        logger.propagate = old_propagate


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=("openai", "ollama", "codex"), required=True)
    parser.add_argument("--mode", choices=("generate", "repair"), default="generate")
    parser.add_argument("--dataset", type=Path)
    parser.add_argument("--render", action="store_true", help="Render and verify proposals that pass the scene checks.")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--usd-per-million", nargs=2, type=float, metavar=("INPUT", "OUTPUT"))
    parser.add_argument("--fail-on-gate", action="store_true")
    args = parser.parse_args()
    if args.usd_per_million and any(not math.isfinite(rate) or rate < 0 for rate in args.usd_per_million):
        parser.error("Token rates must be finite and nonnegative.")
    dataset_path = args.dataset or (REPAIR_DATASET if args.mode == "repair" else DATASET)
    payload = dataset_path.read_bytes()
    dataset = json.loads(payload)
    cases = dataset.get("cases", [])
    if dataset.get("schemaVersion") != "1.0.0" or not cases or len({case["id"] for case in cases}) != len(cases):
        parser.error("Use a nonempty version 1 fixture with unique case IDs.")
    cases = [{**case, "mode": args.mode} for case in cases]
    for case in cases:
        proposal_request(case)

    with TemporaryDirectory(prefix="m2m-generation-benchmark-") as data, patch.dict(os.environ, {
        "MANIM_STUDIO_DATA_DIR": data, "DATABASE_URL": "", "MANIM_STUDIO_AUTO_CREATE_SCHEMA": "true",
        "MANIM_STUDIO_RENDER_QUEUE": "local", "MANIM_STUDIO_ARTIFACT_STORE": "local",
        "MANIM_STUDIO_LLM_PROVIDER": args.provider,
    }):
        from app.ai import ProviderUnavailable, configured_provider

        try:
            provider = configured_provider()
        except ProviderUnavailable as error:
            parser.error(str(error))
        from app.main import app, render_manager

        logging.getLogger("httpx").setLevel(logging.WARNING)
        try:
            with TestClient(app, raise_server_exceptions=False) as client:
                rows = run(client, cases, render=args.render, progress=True)
        finally:
            render_manager.executor.shutdown()
    pricing = tuple(args.usd_per_million) if args.usd_per_million else None
    summary = summarize(rows, pricing)
    report = {"schemaVersion": "1.0.0", "datasetSha256": hashlib.sha256(payload).hexdigest(),
              "provider": args.provider, "model": provider.model or None, "retrieval": "offline", "mode": args.mode,
              "gates": {key: value for key, value in GATES.items() if args.mode == "generate" or key != "firstPassPatchValidity"},
              "usdPerMillion": pricing, "summary": summary, "cases": rows}
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    if args.fail_on_gate and not summary["gatesPassed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()

"""Measure offline retrieval on the fixed, graded English and Russian fixture."""
from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

API_ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(API_ROOT))

from app.retrieval.knowledge import KnowledgeIndex, _example_records, _installed_api_records, _records_from_seed, _registry_records
from app.registry import COMPONENT_BY_ID


FIXTURES = API_ROOT / "tests" / "fixtures"
CUTOFFS = (1, 5, 10)


def load_cases(path: Path) -> tuple[str, list[dict]]:
    dataset = json.loads(path.read_text(encoding="utf-8"))
    if dataset.get("schemaVersion") != "1.0.0" or not dataset.get("cases"):
        raise ValueError("The benchmark requires a nonempty version 1 fixture.")
    cases = []
    for index, case in enumerate(dataset["cases"], 1):
        relevant = case["relevant"] if "relevant" in case else dict.fromkeys(case["expected"], 1)
        if set(relevant) - COMPONENT_BY_ID.keys() or any(grade not in (1, 2, 3) for grade in relevant.values()):
            raise ValueError(f"Invalid relevance judgments in case {index}.")
        cases.append({"id": f"registry-{index}", "language": "en", "scenario": "registry", **case, "relevant": relevant})
    if len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Retrieval case IDs must be unique.")
    return dataset["supportedManimVersion"], cases


def _dcg(grades: list[int]) -> float:
    return sum((2**grade - 1) / math.log2(rank + 1) for rank, grade in enumerate(grades, 1))


def run_benchmark(index: KnowledgeIndex, version: str, cases: list[dict]) -> dict:
    records = {record.id: record for record in index.records}
    rows = []
    with patch("app.retrieval.knowledge._configured_semantic_adapters", return_value=None):
        for case in cases:
            requested_version = case.get("manimVersion", version)
            started = perf_counter()
            results = index.search_components(case["query"], limit=case.get("limit", 10), manim_version=requested_version,
                                              include_dependencies=case.get("includeDependencies", False))
            latency = (perf_counter() - started) * 1000
            ids = [match["component"]["id"] for match in results]
            expected = case["relevant"]
            expected_ids = set(expected)
            grades = [expected.get(component_id, 0) for component_id in ids[:10]]
            first = next((rank for rank, grade in enumerate(grades, 1) if grade), None)
            required_evidence = case.get("evidenceKinds", {})
            matches = {item["component"]["id"]: item for item in results[:10]}
            evidence_hits = sum(
                any(evidence["kind"] == kind for evidence in matches.get(component_id, {}).get("evidence", ()))
                for component_id, kind in required_evidence.items()
            )
            relevant_matches = [item for item in results[:10] if item["component"]["id"] in expected_ids]
            grounded = sum(any(
                (record := records.get(evidence["recordId"])) is not None
                and item["component"]["id"] in record.component_ids
                and (not record.supported_manim_versions or requested_version in record.supported_manim_versions)
                for evidence in item["evidence"]
            ) for item in relevant_matches)
            rows.append({
                "id": case["id"], "language": case["language"], "scenario": case["scenario"],
                "relevantCount": len(expected), "retrieved": ids,
                "missedAt5": sorted(expected_ids - set(ids[:5])),
                "missedAt10": sorted(expected_ids - set(ids[:10])),
                "excludedAt3": sorted(set(case.get("excludeTop3", ())) & set(ids[:3])),
                "recall": {str(k): len(expected_ids & set(ids[:k])) / len(expected) for k in CUTOFFS} if expected else {},
                "mrr": (1 / first if first else 0) if expected else None,
                "ndcg": (_dcg(grades) / _dcg(sorted(expected.values(), reverse=True)[:10])) if expected else None,
                "expectedEvidence": len(required_evidence), "evidenceHits": evidence_hits,
                "retrievedRelevant": len(relevant_matches), "groundedRelevant": grounded,
                "incompatible": [key for key in ids if key not in COMPONENT_BY_ID
                                 or requested_version not in COMPONENT_BY_ID[key]["supportedManimVersions"]],
                "latencyMs": latency,
            })
    return {"version": version, "records": len(records), "overall": summarize(rows), "languages": {
        language: summarize([row for row in rows if row["language"] == language])
        for language in sorted({row["language"] for row in rows})
    }, "cases": rows}


def summarize(rows: list[dict]) -> dict:
    positive = [row for row in rows if row["relevantCount"]]
    negative = [row for row in rows if not row["relevantCount"]]
    times = sorted(row["latencyMs"] for row in rows)
    return {
        "queries": len(rows), "positiveQueries": len(positive),
        "recall": {str(k): statistics.mean(row["recall"][str(k)] for row in positive) if positive else None for k in CUTOFFS},
        "mrrAt10": statistics.mean(row["mrr"] for row in positive) if positive else None,
        "ndcgAt10": statistics.mean(row["ndcg"] for row in positive) if positive else None,
        "emptyQueriesPassed": sum(not row["retrieved"] for row in negative), "emptyQueries": len(negative),
        "ambiguousViolations": sum(bool(row["excludedAt3"]) for row in rows),
        "incompatibleResults": sum(len(row["incompatible"]) for row in rows),
        "evidenceHits": sum(row["evidenceHits"] for row in rows), "expectedEvidence": sum(row["expectedEvidence"] for row in rows),
        "groundedRelevant": sum(row["groundedRelevant"] for row in rows), "retrievedRelevant": sum(row["retrievedRelevant"] for row in rows),
        "medianMs": statistics.median(times), "p95Ms": times[math.ceil(.95 * len(times)) - 1],
    }


def builtin_index() -> KnowledgeIndex:
    return KnowledgeIndex(_records_from_seed() + _installed_api_records() + _registry_records() + _example_records())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=FIXTURES / "rag_bilingual_eval.json")
    parser.add_argument("--output", type=Path, help="Write the full JSON report to this file.")
    args = parser.parse_args()
    version, cases = load_cases(args.dataset)
    report = run_benchmark(builtin_index(), version, cases)
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "cases"}, indent=2))


if __name__ == "__main__":
    main()

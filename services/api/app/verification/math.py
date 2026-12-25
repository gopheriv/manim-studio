"""Resolve scene claims and run symbolic checks before compiler emission."""
from __future__ import annotations

import math
import os
import subprocess
import sys
from concurrent.futures import Future
from fractions import Fraction
from functools import cache, lru_cache
from pathlib import Path
from threading import BoundedSemaphore, Lock
from typing import Any

from pydantic import TypeAdapter, ValidationError

from ..analytic_motion import build_analytic_path
from ..schemas import MathFinding, SymbolicClaim, TangentClaim, ValidationIssue
from .matrix import matrix_finding

_CLAIMS = TypeAdapter(list[SymbolicClaim | TangentClaim])
_FINDINGS = TypeAdapter(list[MathFinding])
_WORKER_SLOTS = BoundedSemaphore(2)
MAX_SYMBOLIC_CLAIMS = 8
_WORKER_TIMEOUT_SECONDS = 45 if sys.platform == "win32" else 15
# A worker needs a few seconds to start on Windows, so a check that has to wait gets that long.
_SLOT_SECONDS = 15 if sys.platform == "win32" else 5
_running: dict[bytes, Future[tuple[MathFinding, ...]]] = {}
_running_lock = Lock()


class _Busy(TimeoutError):
    """No worker was free, which says nothing about the claim."""


@lru_cache(maxsize=128)
def _verify_payload(payload: bytes) -> tuple[MathFinding, ...]:
    if not _WORKER_SLOTS.acquire(timeout=_SLOT_SECONDS):
        raise _Busy
    try:
        environment = {key: value for key, value in os.environ.items() if key.upper() in {
            "SYSTEMROOT", "WINDIR", "PATH", "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA",
            "PYTHONUSERBASE", "TEMP", "TMP", "LANG", "LC_ALL",
        }}
        result = subprocess.run([sys.executable, "-m", "app.verification.symbolic_worker"], input=payload,
                                capture_output=True, timeout=_WORKER_TIMEOUT_SECONDS, check=True,
                                cwd=Path(__file__).resolve().parents[2], env=environment)
        return tuple(_FINDINGS.validate_json(result.stdout))
    finally:
        _WORKER_SLOTS.release()


def _verify_once(payload: bytes) -> tuple[MathFinding, ...]:
    """The editor validates, evaluates and compiles a scene at the same time. They share one proof of its claims."""
    with _running_lock:
        shared = _running.get(payload)
        if shared is None:
            own = _running[payload] = Future()
    if shared is not None:
        return shared.result(timeout=_SLOT_SECONDS + _WORKER_TIMEOUT_SECONDS)
    try:
        result = _verify_payload(payload)
        own.set_result(result)
        return result
    except BaseException as error:
        own.set_exception(error)
        raise
    finally:
        with _running_lock:
            del _running[payload]


def verify_symbolic_claims(claims: list[SymbolicClaim | TangentClaim]) -> list[MathFinding]:
    if not claims:
        return []
    if len(claims) > MAX_SYMBOLIC_CLAIMS:
        raise ValueError(f"At most {MAX_SYMBOLIC_CLAIMS} symbolic claims can be verified together.")
    message = "Symbolic verification could not finish within its worker limits."
    try:
        results = _verify_once(_CLAIMS.dump_json(claims))
        if len(results) == len(claims):
            return [result.model_copy(deep=True) for result in results]
    except _Busy:
        message = "Other symbolic checks are still running. Check this scene again in a moment."
    except (subprocess.SubprocessError, OSError, ValidationError):
        pass
    return [
        MathFinding(status="error", property="tangent_alignment" if isinstance(claim, TangentClaim) else claim.operation,
                    expression=claim.expression,
                    expected=f"A tangent segment at x = {claim.at_x:g}" if isinstance(claim, TangentClaim) else claim.expected,
                    method="verification", assumptions=[], message=message)
        for claim in claims
    ]


def symbolic_claim(parameters: dict[str, Any], source_expression: str | None = None) -> SymbolicClaim:
    return SymbolicClaim(operation=parameters["operation"], expression=source_expression or parameters["expression"],
                         expected=parameters["expected"], domain=parameters["domain"], assumption=parameters["assumption"],
                         interval=tuple(parameters["interval"]) if parameters["restrict_interval"] else None,
                         point=parameters["point"], direction=parameters["direction"])


def _vector(values: Any) -> tuple[Fraction, Fraction]:
    x, y = values
    return Fraction(str(x)), Fraction(str(y))


def _display(vector: tuple[Fraction, Fraction]) -> str:
    return f"({vector[0]}, {vector[1]})"


def _point_finding(point: dict[str, Any], reference_kind: str, reference: dict[str, Any]) -> MathFinding:
    x, y = _vector((point["x"], point["y"]))
    if reference_kind == "circle":
        radius = Fraction(str(reference["radius"]))
        holds = x*x + y*y <= radius*radius
        property_name = "point_in_circle"
        expected = f"Circle centered at (0, 0) with radius {radius}"
    else:
        start, end = _vector(reference["start"]), _vector(reference["end"])
        dx, dy = end[0] - start[0], end[1] - start[1]
        ox, oy = x - start[0], y - start[1]
        if start == end:
            return MathFinding(status="error", property="point_on_segment", expression=_display((x, y)),
                               expected="A line segment with distinct endpoints", method="exact_arithmetic",
                               assumptions=["Authored geometry before animation"], message="The line has coincident endpoints.")
        holds = dx*oy == dy*ox and 0 <= dx*ox + dy*oy <= dx*dx + dy*dy
        property_name = "point_on_segment"
        expected = f"Closed segment {_display(start)} to {_display(end)}"
    return MathFinding(status="verified" if holds else "disproved", property=property_name,
                       expression=_display((x, y)), expected=expected, method="exact_arithmetic",
                       assumptions=["Dot center in scene coordinates before animation"],
                       message=("The authored point satisfies this geometric relation." if holds else
                                "The authored point lies outside the specified region."))


def _force_finding(sources: dict[str, str], definitions: dict[str, dict[str, Any]],
                   parameters: dict[str, dict[str, Any]], incoming: dict[tuple[str, str], list[str]]) -> MathFinding:
    @cache
    def vector(node_id: str) -> tuple[Fraction, Fraction] | None:
        kind = definitions[node_id]["kind"]
        values = parameters[node_id]
        if kind in {"force_vector", "acceleration_value"}:
            return _vector((values["x"], values["y"]))
        if kind == "gravity_vector":
            return Fraction(0), -Fraction(str(values["g"]))
        if kind == "mechanics_net_force":
            vectors = [vector(child) for child in incoming[node_id, "forces"]]
            if all(item is not None for item in vectors):
                return sum(item[0] for item in vectors), sum(item[1] for item in vectors)
        if kind == "force_to_acceleration":
            force = vector(incoming[node_id, "force"][0])
            mass = Fraction(str(parameters[incoming[node_id, "mass"][0]]["mass"]))
            if force is not None:
                return force[0] / mass, force[1] / mass
        return None

    force, acceleration = vector(sources["force"]), vector(sources["acceleration"])
    assumptions = ["Constant net force and positive inertial mass", "SI units and a common inertial coordinate frame"]
    if force is None or acceleration is None:
        return MathFinding(status="unsupported", property="newtons_second_law", expression="Connected net force",
                           expected="Mass × acceleration", method="verification", assumptions=assumptions,
                           message="These blocks do not provide constant quantities for an exact check.")
    mass = Fraction(str(parameters[sources["mass"]]["mass"]))
    expected = mass * acceleration[0], mass * acceleration[1]
    holds = force == expected
    return MathFinding(status="verified" if holds else "disproved", property="newtons_second_law",
                       expression=f"{_display(force)} N", expected=f"{_display(expected)} N",
                       method="exact_arithmetic", assumptions=assumptions,
                       message=("The net force equals mass times acceleration on both axes." if holds else
                                "The net force differs from mass times acceleration."))


def _path_position_finding(path_id: str, kinds: dict[str, str], parameters: dict[str, dict[str, Any]],
                           incoming: dict[tuple[str, str], list[str]], claim: dict[str, Any]) -> MathFinding:
    time, tolerance = claim["time"], claim["tolerance"]
    expected = tuple(claim["expected"])
    target = f"({expected[0]:.12g}, {expected[1]:.12g}) m within {tolerance:.12g} m"
    assumptions = ["Physical seconds measured from the path's start", "One meter per untransformed scene unit",
                   "Ideal model with the connected and authored parameters",
                   "One numerical position check with an absolute Euclidean tolerance"]
    try:
        path = build_analytic_path(path_id, kinds, parameters, incoming)
    except ValueError:
        return MathFinding(status="unsupported", property="path_position", expression=f"Position at {time:g} s",
                           expected=target, method="numerical_tolerance", assumptions=assumptions,
                           message="The connected path depends on a quantity outside the supported analytic models.")
    # Permit roundoff when an authored decimal matches a computed endpoint.
    if time - path.duration > 4 * math.ulp(path.duration):
        return MathFinding(status="error", property="path_position", expression=f"Position at {time:g} s",
                           expected=target, method="numerical_tolerance", assumptions=assumptions,
                           message=f"The requested time is outside the modeled interval [0, {path.duration:.12g}] s.")
    actual = path.position(min(time, path.duration))
    distance = math.dist(actual, expected)
    holds = distance <= tolerance
    return MathFinding(status="verified" if holds else "disproved", property="path_position",
                       expression=f"({actual[0]:.12g}, {actual[1]:.12g}) m at {time:g} s",
                       expected=target, method="numerical_tolerance", assumptions=assumptions,
                       message=("The predicted position is within the specified tolerance." if holds
                                else "The predicted position is outside the specified tolerance."),
                       counterexample=None if holds else f"Position error {distance:.12g} m exceeds {tolerance:.12g} m.")


def _tangent_claim(curve_id: str, line_id: str, at_x: float, definitions: dict[str, dict[str, Any]],
                   parameters: dict[str, dict[str, Any]], incoming: dict[tuple[str, str], list[str]],
                   ) -> TangentClaim | MathFinding:
    curve = parameters[curve_id]
    axes_id = next(iter(incoming.get((curve_id, "axes"), [])), None)
    message = ""
    status = "error"
    if axes_id is None or definitions[axes_id]["kind"] not in {"axes", "number_plane"}:
        status = "unsupported"
        message = "Connect an explicit Axes or Number Plane block to the Function Graph."
    elif not curve["x_min"] < at_x < curve["x_max"]:
        message = "Choose an x strictly inside the plotted interval."
    elif definitions[line_id]["kind"] == "plot_tangent_at_x":
        if next(iter(incoming.get((line_id, "graph"), [])), None) != curve_id:
            message = "Connect the Tangent at x block to the same Function Graph that supplies the expression."
        elif next(iter(incoming.get((line_id, "axes"), [])), None) != axes_id:
            message = "Connect the Tangent at x block to the same axes as its Function Graph."
        elif not curve["x_min"] < parameters[line_id]["at_x"] < curve["x_max"]:
            message = "Place the tangent strictly inside the plotted interval."
    elif parameters[line_id]["start"] == parameters[line_id]["end"]:
        message = "The line segment needs distinct endpoints."
    if message:
        return MathFinding(status=status, property="tangent_alignment", expression=curve["expression"],
                           expected=f"A tangent segment at x = {at_x:g}", method="domain_analysis",
                           assumptions=["Authored geometry before timeline transforms"], message=message)
    axes = parameters[axes_id]
    line = parameters[line_id]
    bounds = (axes["x_min"], axes["x_max"], axes["y_min"], axes["y_max"])
    if definitions[line_id]["kind"] == "plot_tangent_at_x":
        return TangentClaim(expression=curve["expression"], at_x=at_x, start=(0, 0), end=(0, 0), axes_bounds=bounds,
                            axes_lengths=(axes["x_length"], axes["y_length"]), line_at_x=line["at_x"])
    return TangentClaim(expression=curve["expression"], at_x=at_x, start=tuple(line["start"]), end=tuple(line["end"]),
                        axes_bounds=bounds, axes_lengths=(axes["x_length"], axes["y_length"]))


def verify_scene_math(definitions: dict[str, dict[str, Any]], parameters: dict[str, dict[str, Any]],
                      incoming: dict[tuple[str, str], list[str]]) -> tuple[list[MathFinding], list[ValidationIssue]]:
    symbolic_kinds = {"control_verify_expression", "control_verify_tangent"}
    nodes = sorted(node_id for node_id, component in definitions.items() if component["kind"] in symbolic_kinds)
    if len(nodes) > MAX_SYMBOLIC_CLAIMS:
        return [], [ValidationIssue(code="math.claim_limit", nodeId=nodes[MAX_SYMBOLIC_CLAIMS],
                                    message=f"A scene supports up to {MAX_SYMBOLIC_CLAIMS} symbolic claims.")]
    claims: list[SymbolicClaim | TangentClaim] = []
    references: list[tuple[str, str | None]] = []
    reports: list[tuple[str, str | None, MathFinding]] = []
    for node_id in nodes:
        source = next(iter(incoming.get((node_id, "function"), [])), None)
        if definitions[node_id]["kind"] == "control_verify_tangent":
            if source is None:
                raise RuntimeError(f"Tangent verification node '{node_id}' is missing a function source.")
            claim = _tangent_claim(source, incoming[node_id, "line"][0], parameters[node_id]["at_x"],
                                   definitions, parameters, incoming)
            if isinstance(claim, MathFinding):
                reports.append((node_id, source, claim))
                continue
        else:
            claim = symbolic_claim(parameters[node_id], parameters[source]["expression"] if source else None)
        references.append((node_id, source))
        claims.append(claim)
    reports.extend((node_id, source, result) for (node_id, source), result
                   in zip(references, verify_symbolic_claims(claims), strict=True))
    kinds = {node_id: definition["kind"] for node_id, definition in definitions.items()}
    for node_id, definition in sorted(definitions.items()):
        if definition["kind"] == "control_verify_point":
            point, reference = (incoming[node_id, handle][0] for handle in ("point", "reference"))
            result = _point_finding(parameters[point], definitions[reference]["kind"], parameters[reference])
            reports.append((node_id, point, result))
        elif definition["kind"] == "control_verify_force":
            sources_by_port = {handle: incoming[node_id, handle][0] for handle in ("force", "mass", "acceleration")}
            result = _force_finding(sources_by_port, definitions, parameters, incoming)
            reports.append((node_id, sources_by_port["force"], result))
        elif definition["kind"] == "control_verify_matrix":
            source = incoming[node_id, "calculation"][0]
            inputs = {handle: parameters[providers[0]] for (target, handle), providers in incoming.items()
                      if target == source}
            result = matrix_finding(definitions[source]["kind"], inputs, parameters[node_id]["expected"])
            reports.append((node_id, source, result))
        elif definition["kind"] == "control_verify_path_position":
            source = incoming[node_id, "trajectory"][0]
            reports.append((node_id, source, _path_position_finding(source, kinds, parameters, incoming,
                                                                   parameters[node_id])))
    findings = []
    issues = []
    for node_id, source, result in sorted(reports, key=lambda report: report[0]):
        inconclusive = result.status in {"unknown", "unsupported"}
        can_override = "allow_inconclusive" in parameters[node_id]
        override = inconclusive and parameters[node_id].get("allow_inconclusive", False)
        findings.append(result.model_copy(update={"node_id": node_id, "source_node_id": source, "override": override}))
        if result.status != "verified" and not override:
            resolution = "Correct the claim or its connected inputs."
            if inconclusive and can_override:
                resolution = "Revise the claim or enable Allow Inconclusive to continue with the reported status."
            fields = ("expected",) if "expected" in parameters[node_id] else ()
            if result.property == "path_position":
                fields = ("time",) if result.status == "error" else ("expected", "time", "tolerance")
            elif result.property == "tangent_alignment":
                fields = ("at_x",)
            issues.append(ValidationIssue(code=f"math.{result.status}", nodeId=node_id, targetId=source,
                                          property=result.property, message=result.message, resolution=resolution,
                                          parameters=fields))
    return findings, issues

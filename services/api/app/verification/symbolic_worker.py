"""Run bounded symbolic proofs in a child process with a fixed JSON protocol."""
from __future__ import annotations

import ast
import math
import sys
from decimal import Decimal

import sympy as sp
from pydantic import TypeAdapter
from sympy.calculus.util import continuous_domain

from ..schemas import MathFinding, SymbolicClaim, TangentClaim
from .safe_expression import InvalidExpression, parse_expression


class Unsupported(ValueError):
    pass


_FUNCTIONS = {"sin": sp.sin, "cos": sp.cos, "tan": sp.tan, "exp": sp.exp, "log": sp.log, "abs": sp.Abs}
_EXACT = {math.pi: sp.pi, math.e: sp.E}
_UNDEFINED = (sp.zoo, sp.nan, sp.oo, -sp.oo)


def _rational(value: float) -> sp.Rational:
    return sp.Rational(str(value))


def _convert(source: str, x: sp.Symbol, *, evaluate: bool) -> sp.Expr:
    tree = parse_expression(source, {"x"})

    def build(node: ast.expr, depth: int) -> tuple[sp.Expr, int]:
        if depth > 14:
            raise Unsupported("Symbolic expressions support at most 14 levels of nesting.")
        if isinstance(node, ast.Name):
            return x, 1
        if isinstance(node, ast.Constant):
            if node.value in _EXACT:
                # Written out in full, which is how read_formula spells pi and e.
                return _EXACT[node.value], 1
            if isinstance(node.value, int):
                value = sp.Integer(node.value)
            else:
                literal = ast.get_source_segment(source, node).replace("_", "")
                decimal = Decimal(literal)
                if decimal.as_tuple().exponent < -12 or decimal.adjusted() > 12:
                    raise Unsupported("Symbolic constants are limited to 12 digits of magnitude and precision.")
                value = sp.Rational(literal)
            if abs(value) > 10**12 or value.q > 10**12:
                raise Unsupported("Symbolic constants are limited to 12 digits of magnitude and precision.")
            return value, 1
        if isinstance(node, ast.UnaryOp):
            operand, cost = build(node.operand, depth + 1)
            return (sp.Mul(-1, operand, evaluate=evaluate) if isinstance(node.op, ast.USub) else operand), cost
        if isinstance(node, ast.Call):
            argument, cost = build(node.args[0], depth + 1)
            if node.func.id == "sqrt":
                return sp.Pow(argument, sp.S.Half, evaluate=evaluate), cost + 1
            return _FUNCTIONS[node.func.id](argument, evaluate=evaluate), cost + 1
        if isinstance(node.op, ast.Mod):
            raise Unsupported("Symbolic proofs do not yet cover the remainder operator.")
        left, left_cost = build(node.left, depth + 1)
        right, right_cost = build(node.right, depth + 1)
        cost = left_cost + right_cost
        if isinstance(node.op, ast.Pow):
            exponent = sp.Rational(str(ast.literal_eval(node.right)))
            if exponent.q not in (1, 2):
                raise Unsupported("Symbolic powers support integer and half-integer exponents.")
            cost = left_cost * max(1, int(sp.ceiling(abs(exponent)))) + 1
        if cost > 128:
            raise Unsupported("The symbolic expansion budget was exceeded.")
        if isinstance(node.op, ast.Add):
            result = sp.Add(left, right, evaluate=evaluate)
        elif isinstance(node.op, ast.Sub):
            result = sp.Add(left, sp.Mul(-1, right, evaluate=evaluate), evaluate=evaluate)
        elif isinstance(node.op, ast.Mult):
            result = sp.Mul(left, right, evaluate=evaluate)
        elif isinstance(node.op, ast.Div):
            result = sp.Mul(left, sp.Pow(right, -1, evaluate=evaluate), evaluate=evaluate)
        else:
            result = sp.Pow(left, exponent, evaluate=evaluate)
        return result, cost

    return build(tree.body, 0)[0]


def _domain(claim: SymbolicClaim) -> sp.Set:
    if claim.domain == "complex":
        if claim.interval is not None or claim.assumption in {"positive", "nonnegative"}:
            raise Unsupported("Ordered intervals and sign assumptions require a real or integer domain.")
        return sp.S.Complexes - {0} if claim.assumption == "nonzero" else sp.S.Complexes
    domain = sp.S.Reals if claim.domain == "real" else sp.S.Integers
    if claim.interval is not None:
        low, high = map(_rational, claim.interval)
        domain = domain.intersect(sp.Interval(low, high))
    if claim.assumption == "positive":
        return domain.intersect(sp.Interval.open(0, sp.oo))
    if claim.assumption == "nonnegative":
        return domain.intersect(sp.Interval(0, sp.oo))
    return domain - {0} if claim.assumption == "nonzero" else domain


def _natural_domain(expression: sp.Expr, x: sp.Symbol, complex_domain: bool) -> sp.Set:
    if expression.has(*_UNDEFINED):
        return sp.S.EmptySet
    carrier = sp.S.Complexes if complex_domain else sp.S.Reals
    if complex_domain:
        if expression.has(sp.Abs, sp.log, sp.tan):
            raise Unsupported("Complex proofs currently cover arithmetic, integer powers, sin, cos, and exp.")
    domain = carrier if complex_domain else continuous_domain(expression, x, carrier)
    for power in expression.atoms(sp.Pow):
        if complex_domain and not power.exp.is_Integer:
            raise Unsupported("Complex proofs currently require integer exponents.")
        if power.exp < 0:
            domain -= sp.solveset(power.base, x, domain=carrier)
    return domain


def _samples(domain: sp.Set, interval: tuple[float, float] | None, complex_domain: bool) -> list[sp.Expr]:
    points = [sp.S.Zero, sp.S.NegativeOne, sp.S.One, sp.Integer(-2), sp.Integer(2), -sp.S.Half, sp.S.Half]
    if interval is not None:
        low, high = map(_rational, interval)
        points.extend([low, high, (low + high) / 2, sp.ceiling(low), sp.floor(high)])
    if complex_domain:
        points.extend([sp.I, 1 + sp.I])
    return [point for point in dict.fromkeys(points) if domain.contains(point) is sp.S.true]


def verify(claim: SymbolicClaim) -> MathFinding:
    assumptions = [f"x belongs to the {claim.domain} numbers"]
    if claim.assumption != "none":
        assumptions.append(f"x is {claim.assumption}")
    if claim.interval is not None:
        assumptions.append(f"x is in [{claim.interval[0]:g}, {claim.interval[1]:g}]")
    if claim.operation == "limit":
        assumptions.append(f"x approaches {claim.point:g} from {claim.direction}")
    if claim.operation == "derivative_at":
        assumptions.append(f"two-sided derivative at x = {claim.point:g}")

    def finding(status, message, method="verification", counterexample=None):
        return MathFinding(status=status, property=claim.operation, expression=claim.expression,
                           expected=claim.expected, method=method, assumptions=assumptions,
                           message=message, counterexample=counterexample)

    try:
        domain = _domain(claim)
        if domain.is_empty is True:
            return finding("error", "The interval and assumptions leave an empty domain.", "domain_analysis")
        complex_domain = claim.domain == "complex"
        neutral = sp.Symbol("x", real=True) if not complex_domain else sp.Symbol("x")
        raw = _convert(claim.expression, neutral, evaluate=False)
        raw_expected = _convert(claim.expected, neutral, evaluate=False)
        natural = _natural_domain(raw, neutral, complex_domain)
        expected_domain = _natural_domain(raw_expected, neutral, complex_domain)
        if claim.operation in {"derivative_at", "definite_integral"}:
            if claim.domain != "real" or raw_expected.has(neutral):
                raise Unsupported("This calculation requires a real domain and a constant expected result.")
            expression = _convert(claim.expression, neutral, evaluate=True)
            expected = _convert(claim.expected, neutral, evaluate=True)
            if expected.is_finite is not True or expected.is_real is not True:
                return finding("error", "The expected result must be a finite real number.")
            if claim.operation == "derivative_at":
                point = _rational(claim.point)
                available = natural.intersect(domain)
                if available.interior.contains(point) is not sp.S.true:
                    return finding("unknown", "The function's domain does not cover both sides of this point.", "domain_analysis")
                quotient = (expression - expression.subs(neutral, point)) / (neutral - point)
                values = [sp.limit(quotient, neutral, point, dir=side) for side in ("-", "+")]
            else:
                if claim.interval is None:
                    raise Unsupported("A definite integral requires two finite interval bounds.")
                left, right = map(_rational, claim.interval)
                if left >= right or sp.Interval(left, right).is_subset(natural.intersect(domain)) is not True:
                    return finding("unknown", "The full integration interval must lie in the function's real domain.", "domain_analysis")
                values = [sp.integrate(expression, (neutral, left, right))]
            for value in values:
                if value in (sp.oo, -sp.oo):
                    return finding("disproved", "The calculation is not finite.", "symbolic", str(value))
                if value.is_finite is not True or value.is_real is not True or value.has(sp.Integral, sp.Limit):
                    return finding("unknown", "The exact value could not be established.")
            differences = [sp.simplify(value - expected) for value in values]
            if all(difference == 0 for difference in differences):
                return finding("verified", "The exact calculation equals the expected value.", "symbolic")
            if any(difference.is_zero is False for difference in differences):
                return finding("disproved", "An exact result differs from the expected value.", "symbolic",
                               ", ".join(str(value) for value in values))
            return finding("unknown", "The exact value could not be compared to the expected value.")
        if claim.operation == "limit":
            if claim.domain != "real" or raw_expected.has(neutral):
                raise Unsupported("Limits require a real domain and a constant expected result.")
            point = _rational(claim.point)
            sides = {"left": ("-",), "right": ("+",), "both": ("-", "+")}[claim.direction]
            available = natural.intersect(domain)
            for side in sides:
                half = sp.Interval.open(-sp.oo, point) if side == "-" else sp.Interval.open(point, sp.oo)
                if available.intersect(half).closure.contains(point) is not sp.S.true:
                    return finding("unknown", "The stated domain does not establish every requested approach direction.", "domain_analysis")
            expression = _convert(claim.expression, neutral, evaluate=True)
            expected = _convert(claim.expected, neutral, evaluate=True)
            if expected.has(*_UNDEFINED) or expected.is_real is not True:
                return finding("error", "The expected limit must be a finite constant.", "domain_analysis")
            results = [sp.limit(expression, neutral, point, dir=side) for side in sides]
            for result, side in zip(results, sides, strict=True):
                if result in (sp.oo, -sp.oo) or (result - expected).is_zero is False:
                    approach = "left" if side == "-" else "right"
                    return finding("disproved", "A one-sided limit differs from the expected value.", "symbolic",
                                   f"From the {approach}: {result}")
            if all(not result.has(*_UNDEFINED, sp.Limit, sp.AccumBounds) and sp.simplify(result - expected) == 0
                   for result in results):
                return finding("verified", "The requested limit equals the expected value.", "symbolic")
            return finding("unknown", "The limit could not be proved.")

        defined = natural.intersect(expected_domain)
        covered = domain.is_subset(defined)
        if covered is not True:
            missing = domain - defined
            if isinstance(missing, sp.FiniteSet):
                witness = f"x = {next(iter(missing))}"
            else:
                samples = _samples(domain, claim.interval, complex_domain)
                witness = next((f"x = {value}" for value in samples if defined.contains(value) is sp.S.false), None)
            if witness is not None or covered is False or missing.is_empty is False:
                return finding("disproved", "At least one expression is undefined on the stated domain.", "domain_analysis", witness)
            if missing.is_empty is not True:
                return finding("unknown", "The expressions' domains could not be established.", "domain_analysis")

        properties = {}
        if not complex_domain:
            properties["real"] = True
            if domain.is_subset(sp.Interval.open(0, sp.oo)) is True:
                properties["positive"] = True
            elif domain.is_subset(sp.Interval.open(-sp.oo, 0)) is True:
                properties["negative"] = True
            elif domain.is_subset(sp.Interval(0, sp.oo)) is True:
                properties["nonnegative"] = True
            if claim.assumption == "nonzero":
                properties["nonzero"] = True
            if claim.domain == "integer" and claim.operation == "equivalent":
                properties["integer"] = True
        x = sp.Symbol("x", **properties)
        actual = _convert(claim.expression, x, evaluate=True)
        expected = _convert(claim.expected, x, evaluate=True)
        if claim.operation in {"derivative", "antiderivative"}:
            if claim.domain == "integer":
                raise Unsupported("Calculus claims require a continuous real or complex domain.")
            to_differentiate, raw_derivative = (actual, raw) if claim.operation == "derivative" else (expected, raw_expected)
            if not complex_domain:
                source = claim.expression if claim.operation == "derivative" else claim.expected
                for absolute in _convert(source, neutral, evaluate=True).atoms(sp.Abs):
                    cusps = sp.solveset(absolute.args[0], neutral, domain=sp.S.Reals)
                    if domain.intersect(cusps).is_empty is not True:
                        return finding("unknown", "Differentiability at absolute-value boundaries could not be established.", "domain_analysis")
                differentiable = _natural_domain(raw_derivative, neutral, False).interior
                if domain.is_subset(differentiable) is not True:
                    return finding("unknown", "The stated domain includes points where differentiability is unproved.", "domain_analysis")
            if claim.operation == "derivative":
                actual = sp.diff(to_differentiate, x)
            else:
                expected = sp.diff(to_differentiate, x)
        if actual.has(*_UNDEFINED) or expected.has(*_UNDEFINED):
            return finding("unknown", "Symbolic evaluation did not produce finite expressions.")
        difference = sp.simplify(actual - expected)
        if difference == 0:
            return finding("verified", "Symbolic comparison proves the claim on the stated domain.", "symbolic")
        for point in _samples(domain, claim.interval, complex_domain):
            left, right = actual.subs(x, point), expected.subs(x, point)
            if not (left.has(*_UNDEFINED) or right.has(*_UNDEFINED)) and sp.simplify(left - right).is_zero is False:
                return finding("disproved", "An exact value in the stated domain disproves the claim.",
                               "exact_counterexample", f"x = {point}: {left} ≠ {right}")
        return finding("unknown", "Symbolic comparison could not prove the claim or find an exact counterexample.")
    except (InvalidExpression, Unsupported) as error:
        return finding("unsupported", str(error))
    except NotImplementedError:
        return finding("unknown", "Symbolic domain analysis could not finish.", "domain_analysis")
    except (ValueError, TypeError, ArithmeticError):
        return finding("error", "The symbolic operation could not be evaluated.")


def verify_tangent(claim: TangentClaim) -> MathFinding:
    expected = f"A tangent segment at x = {claim.at_x:g}"
    assumptions = ["Real function with a finite two-sided derivative",
                   "Authored geometry before timeline transforms", "Exact authored decimal coordinates"]

    def finding(status, message, method="symbolic", counterexample=None):
        return MathFinding(status=status, property="tangent_alignment", expression=claim.expression,
                           expected=expected, assumptions=assumptions, method=method, message=message,
                           counterexample=counterexample)

    try:
        x = sp.Symbol("x", real=True)
        point = _rational(claim.at_x)
        raw = _convert(claim.expression, x, evaluate=False)
        interior = _natural_domain(raw, x, False).interior.contains(point)
        if interior is sp.S.false:
            return finding("disproved", "The function is not defined throughout a real neighborhood of the chosen point.",
                           "domain_analysis")
        if interior is not sp.S.true:
            return finding("unknown", "A real neighborhood of the chosen point could not be established.",
                           "domain_analysis")
        curve = _convert(claim.expression, x, evaluate=True)
        height = curve.subs(x, point)
        if height.is_real is not True or height.is_finite is not True:
            return finding("unknown", "The function value at the chosen point could not be established.")

        h = sp.Symbol("h", real=True)
        quotient = (curve.subs(x, point + h) - height) / h
        left, right = (sp.limit(quotient, h, 0, dir=side) for side in ("-", "+"))
        if left in (sp.oo, -sp.oo) or right in (sp.oo, -sp.oo):
            return finding("disproved", "The derivative is not finite at the chosen point.",
                           counterexample=f"Left slope {left}, right slope {right}")
        if any(slope.has(*_UNDEFINED, sp.Limit, sp.AccumBounds) or slope.is_real is not True
               or slope.is_finite is not True for slope in (left, right)):
            return finding("unknown", "The one-sided slopes could not be established.")
        agreement = sp.simplify(left - right).is_zero
        if agreement is False:
            return finding("disproved", "The one-sided slopes differ at the chosen point.",
                           counterexample=f"Left slope {left}, right slope {right}")
        if agreement is not True:
            return finding("unknown", "The one-sided slopes could not be proved equal.")

        if claim.line_at_x is not None:
            # Built through (x0, f(x0)) with slope f'(x0) on this graph; the claim holds exactly when x0 is the claimed x.
            if _rational(claim.line_at_x) != point:
                return finding("disproved", "The tangent is drawn at a different x than the claim.",
                               counterexample=f"Tangent at x = {claim.line_at_x:g}")
            return finding("verified", "The tangent is constructed on this graph at the claimed point with slope "
                                       f"{sp.simplify(left)}, and the derivative is finite there.")

        x_min, x_max, y_min, y_max = map(_rational, claim.axes_bounds)
        width, height_units = map(_rational, claim.axes_lengths)
        sx, sy = width / (x_max - x_min), height_units / (y_max - y_min)
        px, py = sx * (point - (x_min + x_max) / 2), sy * (height - (y_min + y_max) / 2)
        (ax, ay), (bx, by) = (tuple(map(_rational, endpoint)) for endpoint in (claim.start, claim.end))
        dx, dy = bx - ax, by - ay
        direction = sp.simplify(dy * sx - dx * sy * left).is_zero
        if not dx or direction is False:
            return finding("disproved", "The line direction differs from the tangent direction on these axes.",
                           counterexample=f"Scene slope {dy / dx if dx else 'vertical'}; tangent slope {sp.simplify(sy * left / sx)}")
        if not min(ax, bx) <= px <= max(ax, bx):
            return finding("disproved", "The tangent point lies beyond the endpoints of the segment.",
                           counterexample=f"Scene x = {px}")
        contact = sp.simplify((py - ay) * dx - (px - ax) * dy).is_zero
        if contact is False:
            return finding("disproved", "The line does not pass through the plotted point.",
                           counterexample=f"Scene point ({px}, {py})")
        if direction is True and contact is True:
            return finding("verified", "The segment passes through the plotted point and matches its tangent direction.")
        return finding("unknown", "The segment alignment could not be established exactly.")
    except (InvalidExpression, Unsupported) as error:
        return finding("unsupported", str(error), "verification")
    except NotImplementedError:
        return finding("unknown", "Symbolic domain or slope analysis could not finish.", "domain_analysis")
    except (ValueError, TypeError, ArithmeticError):
        return finding("error", "The tangent claim could not be evaluated.", "verification")


def main() -> None:
    if sys.platform == "linux":
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (4, 5))
        resource.setrlimit(resource.RLIMIT_AS, (384 * 1024 * 1024, 384 * 1024 * 1024))
    claims = TypeAdapter(list[SymbolicClaim | TangentClaim]).validate_json(sys.stdin.buffer.read(32 * 1024))
    findings = [verify_tangent(claim) if isinstance(claim, TangentClaim) else verify(claim) for claim in claims]
    sys.stdout.buffer.write(TypeAdapter(list[MathFinding]).dump_json(findings, by_alias=True))


if __name__ == "__main__":
    main()

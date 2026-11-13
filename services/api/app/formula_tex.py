from __future__ import annotations

"""The restricted LaTeX math subset accepted by formula parameters.

Formulas are rendered by ManimCE's default template (amsmath + amssymb) in math mode. The rules allow
standard school and university notation while keeping file, shell, macro and environment commands out.
"""

import re

ALLOWED_FORMULA_COMMANDS = frozenset({
    # Structure
    "frac", "dfrac", "tfrac", "sqrt", "binom", "left", "right", "big", "Big", "bigg", "Bigg", "displaystyle",
    "boxed", "overline", "underline", "bar", "hat", "tilde", "vec", "dot", "ddot", "prime",
    "overbrace", "underbrace",
    # Fonts and words inside math
    "mathrm", "mathbf", "mathit", "mathsf", "mathcal", "mathbb", "text", "operatorname",
    # Spacing
    "quad", "qquad",
    # Greek
    "alpha", "beta", "gamma", "delta", "epsilon", "varepsilon", "zeta", "eta", "theta", "vartheta", "iota",
    "kappa", "lambda", "mu", "nu", "xi", "pi", "varpi", "rho", "varrho", "sigma", "varsigma", "tau", "upsilon",
    "phi", "varphi", "chi", "psi", "omega",
    "Gamma", "Delta", "Theta", "Lambda", "Xi", "Pi", "Sigma", "Upsilon", "Phi", "Psi", "Omega",
    # Operators and functions
    "sin", "cos", "tan", "sec", "csc", "cot", "arcsin", "arccos", "arctan", "sinh", "cosh", "tanh",
    "log", "ln", "lg", "exp", "lim", "limsup", "liminf", "max", "min", "sup", "inf", "det", "deg", "gcd",
    "sum", "prod", "int", "iint", "iiint", "oint", "partial", "nabla", "infty",
    # Relations and arrows
    "le", "leq", "ge", "geq", "ne", "neq", "approx", "equiv", "sim", "simeq", "cong", "propto", "ll", "gg",
    "to", "rightarrow", "leftarrow", "leftrightarrow", "Rightarrow", "Leftarrow", "Leftrightarrow",
    "implies", "iff", "mapsto", "in", "notin", "subset", "subseteq", "supset", "supseteq", "cup", "cap",
    "setminus", "emptyset", "forall", "exists", "perp", "parallel", "angle", "circ",
    # Binary operators and punctuation
    "cdot", "times", "div", "pm", "mp", "ast", "star", "ldots", "cdots", "dots", "vdots", "ddots",
    "mid", "vert", "lvert", "rvert", "langle", "rangle", "lfloor", "rfloor", "lceil", "rceil",
})

# Math-mode characters. Excluded: $ (mode switch), % (comment), # (macro argument), & (alignment).
FORMULA_PATTERN = re.compile(r"^[A-Za-z0-9 +\-*/=^_(){}\[\].,;:!?'|<>~\\]+$")

# Common Unicode math a model or a teacher types, mapped to the TeX the template understands.
_UNICODE_TEX = {
    "′": "'", "″": "''", "’": "'", "−": "-", "–": "-", "×": r"\times ", "·": r"\cdot ",
    "⋅": r"\cdot ", "÷": r"\div ", "±": r"\pm ", "≤": r"\le ", "≥": r"\ge ", "≠": r"\neq ",
    "≈": r"\approx ", "≡": r"\equiv ", "→": r"\to ", "⇒": r"\Rightarrow ", "∞": r"\infty ",
    "∂": r"\partial ", "∇": r"\nabla ", "∑": r"\sum ", "∫": r"\int ", "√": r"\sqrt ",
    "∈": r"\in ", "°": r"^{\circ}",
    "α": r"\alpha ", "β": r"\beta ", "γ": r"\gamma ", "δ": r"\delta ", "ε": r"\epsilon ",
    "θ": r"\theta ", "λ": r"\lambda ", "μ": r"\mu ", "π": r"\pi ", "ρ": r"\rho ",
    "σ": r"\sigma ", "τ": r"\tau ", "φ": r"\phi ", "ω": r"\omega ",
    "Δ": r"\Delta ", "Σ": r"\Sigma ", "Ω": r"\Omega ",
}
_SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻", "0123456789-")
_SUBSCRIPTS = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")
_SUPERSCRIPT_RUN = re.compile("[⁰¹²³⁴-⁹⁻]+")
_SUBSCRIPT_RUN = re.compile("[₀-₉]+")


def normalize_formula(value: str) -> str:
    """Rewrite Unicode math symbols (x², f′, −, ≤, π, …) as the equivalent TeX. ASCII input is returned unchanged."""
    if value.isascii():
        return value
    value = _SUPERSCRIPT_RUN.sub(lambda match: "^{" + match.group().translate(_SUPERSCRIPTS) + "}", value)
    value = _SUBSCRIPT_RUN.sub(lambda match: "_{" + match.group().translate(_SUBSCRIPTS) + "}", value)
    value = "".join(_UNICODE_TEX.get(character, character) for character in value)
    return re.sub(r"(\\[A-Za-z]+) (?=[^A-Za-z])", r"\1", value).rstrip()


def formula_error(value: str, *, balanced: bool = True) -> str | None:
    """Return why a formula falls outside the supported subset, or None when it is accepted."""
    if not FORMULA_PATTERN.fullmatch(value):
        characters = sorted({character for character in value if not FORMULA_PATTERN.fullmatch(character)})
        return f"Formula contains characters outside the supported math subset: {' '.join(characters)}."
    unsupported = sorted(set(re.findall(r"\\([A-Za-z]+)", value)) - ALLOWED_FORMULA_COMMANDS)
    if unsupported:
        return f"Formula command(s) not supported: {', '.join(unsupported)}."
    if balanced:
        return brace_error(value)
    return None


def brace_error(value: str) -> str | None:
    depth = 0
    for character in re.sub(r"\\[{}]", "", value):
        depth += {"{": 1, "}": -1}.get(character, 0)
        if depth < 0:
            break
    return None if depth == 0 else "Formula braces { } are unbalanced."

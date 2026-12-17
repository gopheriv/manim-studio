"""Identity propagated from the browser session to synchronous and background work."""
from __future__ import annotations

import os
from contextvars import ContextVar

from .config import VALID_ACCESS_MODES

account_id: ContextVar[str | None] = ContextVar("account_id", default=None)


def hosted_mode() -> bool:
    value = os.environ.get("MANIM_STUDIO_ACCESS_MODE", "local")
    if value not in VALID_ACCESS_MODES:
        raise ValueError("MANIM_STUDIO_ACCESS_MODE must be local or hosted.")
    return value == "hosted"

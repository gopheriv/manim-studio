import pytest
from fastapi import HTTPException

from app import account_quotas
from app.account_context import account_id


def admit(owner, clock):
    token = account_id.set(owner)
    try:
        account_quotas.admit_preview(clock=lambda: clock[0])
    finally:
        account_id.reset(token)


def test_previews_are_limited_per_account_and_the_window_reopens(monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_PREVIEWS_PER_MINUTE", "2")
    account_quotas._preview_times.clear()
    clock = [100.0]
    admit("alice", clock)
    admit("alice", clock)
    with pytest.raises(HTTPException) as refused:
        admit("alice", clock)
    assert refused.value.status_code == 429 and refused.value.detail.startswith("Too many preview requests")
    assert refused.value.headers == {"Retry-After": "60"}
    admit("bob", clock)  # Another account has its own budget.
    clock[0] += 60
    admit("alice", clock)


def test_local_mode_has_no_account_and_no_preview_limit(monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_PREVIEWS_PER_MINUTE", "1")
    for _ in range(3):
        account_quotas.admit_preview()

"""A shared daily AI ceiling holds across accounts, retries and concurrent requests, on top of per-account caps."""
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException

from app.account_context import account_id
from app.account_quotas import reserve_ai_call, settle_ai_call
from app.manage_accounts import create_account


@pytest.fixture
def budget(monkeypatch, tmp_path):
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "hosted")
    monkeypatch.setenv("MANIM_STUDIO_PUBLIC_ORIGIN", "https://studio.example.test")
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_BILLING_MODEL", "pinned-model")
    monkeypatch.setenv("MANIM_STUDIO_MODEL_INPUT_USD_PER_MILLION", "1")
    monkeypatch.setenv("MANIM_STUDIO_MODEL_OUTPUT_USD_PER_MILLION", "1")
    monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_AI_MICROUSD_PER_DAY", "1000")
    monkeypatch.setenv("MANIM_STUDIO_AI_MICROUSD_PER_DAY_TOTAL", "1500")
    return [create_account(name, f"{name} password 1234") for name in ("alice", "bob", "carol")]


def reserve(owner: str, cost: int):
    token = account_id.set(owner)
    try:
        return reserve_ai_call("pinned-model", cost, 0)  # 1 µ$ per token at these rates.
    finally:
        account_id.reset(token)


def settle(owner: str, reservation, actual: int) -> None:
    token = account_id.set(owner)
    try:
        settle_ai_call(reservation, "pinned-model", {"input_tokens": actual, "output_tokens": 0})
    finally:
        account_id.reset(token)


def test_the_shared_ceiling_stops_spending_that_each_account_could_still_afford(budget):
    alice, bob, _ = budget
    first = reserve(alice, 900)
    with pytest.raises(HTTPException, match="shared AI budget"):
        reserve(bob, 700)  # Bob is under his own 1000, but together they would pass 1500.
    reserve(bob, 600)
    with pytest.raises(HTTPException, match="your daily AI budget"):
        reserve(alice, 200)  # Alice's own cap still applies first.
    settle(alice, first, 100)  # The provider reported less than reserved, which frees shared budget.
    reserve(bob, 300)


def test_retries_reserve_again_and_unknown_usage_keeps_the_conservative_charge(budget):
    alice, bob, _ = budget
    for _ in range(3):  # A request retried after provider failures is charged for each attempt.
        reservation = reserve(alice, 300)
        token = account_id.set(alice)
        try:
            settle_ai_call(reservation, "pinned-model", None)
        finally:
            account_id.reset(token)
    with pytest.raises(HTTPException, match="your daily AI budget"):
        reserve(alice, 200)
    with pytest.raises(HTTPException, match="shared AI budget"):
        reserve(bob, 700)


def test_concurrent_reservations_never_overshoot_the_shared_ceiling(budget):
    def attempt(owner):
        try:
            reserve(owner, 400)
            return 400
        except HTTPException:
            return 0

    with ThreadPoolExecutor(6) as pool:
        granted = sum(pool.map(attempt, budget * 2))
    assert 0 < granted <= 1500

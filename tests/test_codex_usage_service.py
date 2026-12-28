"""`CodexUsageService`: reading the account's usage and spending a reset credit."""

from unittest.mock import create_autospec

import pytest

from app.services.codex.client import CodexClient
from app.services.codex_usage.service import CodexUsageService, ResetOutcome

_ANSWER = {
    "rateLimits": {
        "planType": "plus",
        "primary": {"usedPercent": 100, "windowDurationMins": 300, "resetsAt": 1798507776},
        "secondary": {"usedPercent": 16, "windowDurationMins": 10080, "resetsAt": 1799076191},
    },
    "rateLimitResetCredits": {"availableCount": 2, "credits": []},
    "ordinaryUsageAllowed": False,
}


async def test_usage_carries_the_reset_credits() -> None:
    client = create_autospec(CodexClient, instance=True)
    client.call.return_value = _ANSWER

    usage = await CodexUsageService().latest(client)

    assert usage is not None
    assert usage.plan_type == "plus"
    assert usage.primary is not None and usage.primary.used_percent == 100
    assert usage.reset_credits == 2
    client.call.assert_awaited_once_with("account/rateLimits/read", {})


async def test_an_account_without_credits_reads_zero() -> None:
    client = create_autospec(CodexClient, instance=True)
    client.call.return_value = {"rateLimits": _ANSWER["rateLimits"]}

    usage = await CodexUsageService().latest(client)

    assert usage is not None and usage.reset_credits == 0


@pytest.mark.parametrize(
    ("outcome", "lifts"),
    [
        ("reset", True),
        ("alreadyRedeemed", True),
        ("noCredit", False),
        ("nothingToReset", False),
    ],
)
async def test_spending_a_credit_reports_what_codex_did(outcome: str, lifts: bool) -> None:
    client = create_autospec(CodexClient, instance=True)
    client.call.return_value = {"outcome": outcome}

    result = await CodexUsageService().use_reset_credit(client)

    assert result is ResetOutcome(outcome)
    assert result.lifts_limit is lifts
    method, params = client.call.await_args.args
    assert method == "account/rateLimitResetCredit/consume"
    assert params["idempotencyKey"]

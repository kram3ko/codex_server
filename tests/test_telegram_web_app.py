"""`TelegramWebAppAuth` against launch data signed the way Telegram signs it."""

import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import pytest

from app.services.auth.telegram_web_app import InvalidLaunchData, TelegramWebAppAuth

BOT_TOKEN = "42:test-token"
SIGNED_AT = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
MAX_AGE = timedelta(hours=1)
TG_USER_ID = 777


def _launch_data(token: str = BOT_TOKEN, user_id: int | None = TG_USER_ID) -> str:
    fields = {"auth_date": str(int(SIGNED_AT.timestamp())), "query_id": "q1"}
    if user_id is not None:
        fields["user"] = json.dumps({"id": user_id, "first_name": "V"})
    check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def _auth(token: str = BOT_TOKEN) -> TelegramWebAppAuth:
    return TelegramWebAppAuth(lambda: token, MAX_AGE)


def test_launch_data_signed_by_the_bot_names_its_user() -> None:
    assert _auth().user_id(_launch_data(), now=SIGNED_AT + timedelta(minutes=5)) == TG_USER_ID


def test_launch_data_signed_by_another_bot_is_refused() -> None:
    with pytest.raises(InvalidLaunchData):
        _auth().user_id(_launch_data(token="99:other"), now=SIGNED_AT)


def test_old_launch_data_is_refused() -> None:
    with pytest.raises(InvalidLaunchData):
        _auth().user_id(_launch_data(), now=SIGNED_AT + MAX_AGE + timedelta(seconds=1))


def test_launch_data_without_a_user_is_refused() -> None:
    with pytest.raises(InvalidLaunchData):
        _auth().user_id(_launch_data(user_id=None), now=SIGNED_AT)


def test_nothing_is_accepted_while_the_bot_is_not_configured() -> None:
    with pytest.raises(InvalidLaunchData):
        _auth(token="").user_id(_launch_data(), now=SIGNED_AT)

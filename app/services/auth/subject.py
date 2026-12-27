"""Who a session token stands for: a web account by email, or a Telegram user.

Telegram users signed in from the Mini App have no email, so their tokens
carry the Telegram id under a prefix no email can start with.
"""

_TELEGRAM_PREFIX = "tg:"


def telegram_subject(tg_user_id: int) -> str:
    return f"{_TELEGRAM_PREFIX}{tg_user_id}"


def telegram_id_of(subject: str) -> int | None:
    if not subject.startswith(_TELEGRAM_PREFIX):
        return None
    return int(subject.removeprefix(_TELEGRAM_PREFIX))

"""Per-user pub/sub: sidebar busy-індикатор без polling."""

from typing import Any

import orjson
import structlog
from redis.exceptions import RedisError

from app.services.cache.default import cache
from app.services.chat_activity.schemas import ChatActivityKind

# Every turn start, whoever owns the chat, for those that deliver turns
# outside the panel (Telegram follows its chats' turns from here).
TURN_STARTS_CHANNEL = "chat_activity:turn_started"

log = structlog.get_logger(__name__)


def channel_for_user(user_id: int) -> str:
    return f"chat_activity:{user_id}"


async def publish_turn_started(user_id: int, chat_id: int, turn_id: int) -> None:
    await _publish(user_id, chat_id, ChatActivityKind.STARTED, turn_id=turn_id)
    try:
        await cache.current().publish(TURN_STARTS_CHANNEL, str(turn_id))
    except (RedisError, OSError) as exc:
        log.warning("turn_start_publish_failed", turn_id=turn_id, exc_info=exc)


async def publish_turn_ended(user_id: int, chat_id: int, turn_id: int) -> None:
    await _publish(user_id, chat_id, ChatActivityKind.ENDED, turn_id=turn_id)


async def publish_message_changed(user_id: int, chat_id: int, message_id: int) -> None:
    await _publish(user_id, chat_id, ChatActivityKind.MESSAGE_CHANGED, message_id=message_id)


async def _publish(user_id: int, chat_id: int, kind: ChatActivityKind, **ids: int) -> None:
    """Telemetry boundary — Redis hiccup / network не повинна валити turn-lifecycle CAS."""
    payload = orjson.dumps({"chat_id": chat_id, "kind": kind.value, **ids})
    try:
        await cache.current().publish(channel_for_user(user_id), payload)
    except (RedisError, OSError) as exc:
        log.warning(
            "chat_activity_publish_failed",
            user_id=user_id,
            chat_id=chat_id,
            kind=kind.value,
            exc_info=exc,
        )


def deserialize(raw: bytes | str) -> dict[str, Any] | None:
    try:
        data = orjson.loads(raw)
    except orjson.JSONDecodeError:
        log.warning("chat_activity_bad_payload")
        return None
    return data if isinstance(data, dict) else None

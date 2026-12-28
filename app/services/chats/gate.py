"""One change at a time per chat: a reply starting, a call starting, history going back.

Each of them checks the others before it acts; holding the gate across the
check and the act keeps two of them from both seeing a free chat.
"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# Keeps these locks apart from the other advisory locks in the database.
_NAMESPACE = 7341902


async def hold_chat(db: AsyncSession, chat_id: int) -> None:
    """Waits for the gate; it opens when the session's transaction ends."""
    await db.execute(
        text("SELECT pg_advisory_xact_lock(:namespace, :chat_id)"),
        {"namespace": _NAMESPACE, "chat_id": chat_id},
    )

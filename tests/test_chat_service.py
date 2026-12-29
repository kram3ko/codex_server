"""`ChatService` listing and search against a real database."""

from datetime import UTC, datetime

from app.models import Chat, ChatSource, Message, MessageRole, User, UserRole
from app.services.chats.service import ChatService, snippet_around
from app.services.messages.service import MessageService


async def _user(db) -> User:
    user = User(role=UserRole.USER, email="chats@example.com")
    db.add(user)
    await db.flush()
    return user


async def _chat(
    db, user: User, title: str, *texts: str, source: ChatSource = ChatSource.WEB
) -> Chat:
    chat = Chat(user_id=user.id, source=source, title=title)
    db.add(chat)
    await db.flush()
    for text in texts:
        db.add(Message(chat_id=chat.id, role=MessageRole.USER, text=text))
    await db.flush()
    return chat


async def test_pinned_chats_come_first_and_archived_ones_apart(database_sessions) -> None:
    chats = ChatService()
    async with database_sessions() as db:
        user = await _user(db)
        older = await _chat(db, user, "older")
        newer = await _chat(db, user, "newer")
        archived = await _chat(db, user, "archived")
        older.pinned_at = datetime.now(UTC)
        archived.archived_at = datetime.now(UTC)
        await db.flush()

        listed = await chats.list_for_user(db, user.id, source=ChatSource.WEB)
        put_away = await chats.list_for_user(db, user.id, source=ChatSource.WEB, archived=True)

    assert [chat.title for chat in listed] == ["older", "newer"]
    assert newer in listed
    assert [chat.title for chat in put_away] == ["archived"]


async def test_search_finds_a_chat_once_by_its_newest_matching_message(database_sessions) -> None:
    chats = ChatService()
    async with database_sessions() as db:
        user = await _user(db)
        await _chat(db, user, "Deploy", "set up nginx", "nginx needs a reload")
        await _chat(db, user, "nginx notes")
        await _chat(db, user, "Lunch", "pizza")

        hits = await chats.search(db, user.id, "NGINX", source=ChatSource.WEB, limit=10)

    assert [(hit.chat.title, hit.snippet) for hit in hits] == [
        ("Deploy", "nginx needs a reload"),
        ("nginx notes", ""),
    ]


async def test_search_takes_percent_and_underscore_literally(database_sessions) -> None:
    chats = ChatService()
    async with database_sessions() as db:
        user = await _user(db)
        await _chat(db, user, "Plain", "a b c")

        hits = await chats.search(db, user.id, "%", source=ChatSource.WEB, limit=10)

    assert hits == []


async def test_a_message_without_a_chat_never_goes_into_an_archived_one(database_sessions) -> None:
    chats = ChatService()
    async with database_sessions() as db:
        user = await _user(db)
        archived = await _chat(db, user, "put away")
        archived.archived_at = datetime.now(UTC)
        await db.flush()

        chosen = await chats.get_or_create_for_web(db, user.id)

    assert chosen.id != archived.id
    assert chosen.archived_at is None


def test_a_snippet_is_cut_around_the_match() -> None:
    text = "x" * 200 + "needle" + "y" * 200
    snippet = snippet_around(text, "NEEDLE")
    assert snippet.startswith("…") and snippet.endswith("…")
    assert "needle" in snippet


async def test_listing_and_search_without_a_source_take_telegram_chats_too(
    database_sessions,
) -> None:
    chats = ChatService()
    async with database_sessions() as db:
        user = await _user(db)
        await _chat(db, user, "web", "deploy nginx")
        await _chat(db, user, "bot", "nginx from the bot", source=ChatSource.TELEGRAM)

        listed = await chats.list_for_user(db, user.id)
        hits = await chats.search(db, user.id, "nginx", source=None, limit=10)
        web_hits = await chats.search(db, user.id, "nginx", source=ChatSource.WEB, limit=10)

    assert {chat.title for chat in listed} == {"web", "bot"}
    assert {hit.chat.title for hit in hits} == {"web", "bot"}
    assert [hit.chat.title for hit in web_hits] == ["web"]


async def test_a_fresh_context_leaves_earlier_messages_out_of_a_new_thread(database_sessions):
    async with database_sessions() as db:
        user = await _user(db)
        chat = await _chat(db, user, "Topic", "old question", "old answer")
        chat.codex_thread_id = "thread"
        await db.flush()

        await ChatService().start_fresh_context(db, chat.id)
        db.add(Message(chat_id=chat.id, role=MessageRole.USER, text="new question"))
        await db.flush()
        await db.refresh(chat)

        assert chat.codex_thread_id is None
        recent = await MessageService().list_recent(
            db, chat.id, after_id=chat.history_after_message_id
        )
        assert [message.text for message in recent] == ["new question"]

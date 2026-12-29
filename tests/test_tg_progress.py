"""`TurnProgressReporter`: the status line and the reply growing in one message."""

import pytest

from app.tg.delivery import progress
from app.tg.delivery.progress import TurnProgressReporter
from app.tg.delivery.target import TgTarget


class _StatusMessage:
    def __init__(self) -> None:
        self.deleted = False
        self.edited_text: str | None = None
        self.reply_markup: object | None = object()

    async def delete(self) -> None:
        self.deleted = True

    async def edit_text(self, text: str, *, reply_markup=None) -> None:
        self.edited_text = text
        self.reply_markup = reply_markup


class _Bot:
    """Records what is sent; each send returns the next stubbed message."""

    def __init__(self) -> None:
        self.answers: list[tuple[str, object | None]] = []
        self._next_status: _StatusMessage | None = None

    def stub_next_status(self, status: _StatusMessage) -> None:
        self._next_status = status

    async def send_message(
        self, *, chat_id: int, text: str, message_thread_id=None, reply_markup=None
    ) -> _StatusMessage:
        self.answers.append((text, reply_markup))
        status = self._next_status or _StatusMessage()
        self._next_status = None
        return status


def _reporter(bot: _Bot) -> TurnProgressReporter:
    return TurnProgressReporter(bot, TgTarget(chat_id=1, thread_id=None), 7, draft_enabled=False)


async def _setup_reporter_with_status() -> tuple[TurnProgressReporter, _Bot, _StatusMessage]:
    bot = _Bot()
    status = _StatusMessage()
    bot.stub_next_status(status)
    reporter = _reporter(bot)
    await reporter.refresh_status()
    return reporter, bot, status


@pytest.mark.asyncio
async def test_stop_deletes_status_message() -> None:
    reporter, _bot, status = await _setup_reporter_with_status()

    await reporter.stop()

    # Прибираємо статус повністю — фінального "Завершено" немає (юзеру важлива
    # сама відповідь, а не post-факт індикатор).
    assert status.deleted is True


def test_status_text_thinking_when_no_active_tool() -> None:
    reporter = _reporter(_Bot())

    assert reporter.compose_status_text() == "⏳ Thinking…"


@pytest.mark.asyncio
async def test_status_text_shows_only_running_tool() -> None:
    reporter = _reporter(_Bot())

    await reporter.note_tool("read_file")
    assert reporter.compose_status_text() == "🔧 read_file"

    await reporter.mark_tool_done("read_file")
    # Завершені тулзи не висять у статусі — лишається базовий "Thinking".
    assert reporter.compose_status_text() == "⏳ Thinking…"

    await reporter.note_tool("write_file")
    assert reporter.compose_status_text() == "🔧 write_file"


@pytest.mark.asyncio
async def test_refresh_status_creates_message_without_tools() -> None:
    originator = _Bot()
    reporter = _reporter(originator)

    await reporter.refresh_status()

    assert len(originator.answers) == 1
    assert originator.answers[0][0].startswith("⏳ Thinking…")
    assert originator.answers[0][1] is not None


@pytest.mark.asyncio
async def test_note_partial_ignores_empty_buffer() -> None:
    originator = _Bot()
    reporter = _reporter(originator)

    await reporter.note_partial("   ")

    # Порожній/пробільний буфер не створює стрім-бульбашку.
    assert originator.answers == []


@pytest.mark.asyncio
async def test_note_partial_mirrors_buffer_into_single_message() -> None:
    originator = _Bot()
    reporter = _reporter(originator)
    chunk = "Привіт. " * 40

    await reporter.note_partial(chunk)

    # Один редагований меседж, не серія бульбашок.
    assert len(originator.answers) == 1
    assert "Привіт" in originator.answers[0][0]


@pytest.mark.asyncio
async def test_note_partial_throttles_consecutive_calls() -> None:
    originator = _Bot()
    reporter = _reporter(originator)
    big = "Привіт. " * 40

    await reporter.note_partial(big)
    await reporter.note_partial(big + "ще трошки тексту, але одразу після першого виклику")

    assert len(originator.answers) == 1, "second call must hit throttle window"


@pytest.mark.asyncio
async def test_note_partial_edits_existing_message_after_throttle(monkeypatch) -> None:
    monkeypatch.setattr(progress, "_STREAM_THROTTLE_S", 0.0)
    originator = _Bot()
    status = _StatusMessage()
    originator.stub_next_status(status)
    reporter = _reporter(originator)

    await reporter.note_partial("Привіт. " * 40)
    await reporter.note_partial("Привіт. " * 40 + "продовження після троттлу")

    # Бульбашка створюється раз, далі лише edit_text того ж меседжа.
    assert len(originator.answers) == 1
    assert status.edited_text is not None
    assert "продовження" in status.edited_text


@pytest.mark.asyncio
async def test_finalize_stream_publishes_and_returns_visible() -> None:
    originator = _Bot()
    reporter = _reporter(originator)

    returned = await reporter.finalize_stream("Фінальна відповідь")

    assert returned == "Фінальна відповідь"
    assert len(originator.answers) == 1
    assert "Фінальна" in originator.answers[0][0]


@pytest.mark.asyncio
async def test_a_reply_is_not_shown_before_its_first_sentence() -> None:
    bot = _Bot()
    reporter = _reporter(bot)

    await reporter.note_partial("П")
    assert bot.answers == []

    await reporter.note_partial("Привіт.")
    assert len(bot.answers) == 1

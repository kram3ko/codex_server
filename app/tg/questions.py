"""Codex's questions in Telegram: a button per suggested answer.

A press sends the answer as the user's message, which joins the running
turn as the panel's answer does; typing any other answer works the same.
Options are kept in Redis for the life of the turn's stream, since a
button's data cannot hold them, and a press is checked against the chat.
"""

import orjson
from aiogram import Bot
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.config import settings
from app.db.base import SessionLocal
from app.grpc_generated.codex.v1 import chat_pb2
from app.services.cache.default import cache
from app.services.turns.default import turn_service
from app.tg.delivery.target import TgTarget
from app.tg.markdown import tg_markdown
from app.tg.sessions import ChatSessionStore, topic_key
from app.tg.turns import TgTurns

CALLBACK_PREFIX = "ask:"
_KEY = "tg:ask:{turn_id}"
_QUESTION_TEXT = "❓ {title}"
_HINT = "Выбери ответ или напиши свой."
_GONE_TEXT = "Вопрос уже неактуален."


async def show_questions(
    bot: Bot, target: TgTarget, turn_id: int, asked: chat_pb2.QuestionEvent
) -> None:
    questions = [
        {"title": question.title, "options": list(question.options)} for question in asked.questions
    ]
    await cache.current().set(
        _KEY.format(turn_id=turn_id), orjson.dumps(questions), ex=settings.TURN_STREAM_TTL_S
    )
    for place, question in enumerate(questions):
        keyboard = InlineKeyboardBuilder()
        for choice, option in enumerate(question["options"]):
            keyboard.button(
                text=option[:64], callback_data=f"{CALLBACK_PREFIX}{turn_id}:{place}:{choice}"
            )
        keyboard.adjust(1)
        text = f"{_QUESTION_TEXT.format(title=question['title'])}\n\n{_HINT}"
        await bot.send_message(
            chat_id=target.chat_id,
            text=tg_markdown.escape(text),
            message_thread_id=target.thread_id,
            reply_markup=keyboard.as_markup() if question["options"] else None,
        )


class TgQuestions:
    def __init__(self, sessions: ChatSessionStore, turns: TgTurns) -> None:
        self._sessions = sessions
        self._turns = turns

    async def on_callback(self, query: CallbackQuery) -> None:
        if not isinstance(query.message, Message) or query.data is None:
            await query.answer()
            return
        answer = await self._answer_of(query.message, query)
        if answer is None:
            await query.answer(_GONE_TEXT)
            return
        await query.answer()
        await self._turns.say(query.message, query.from_user, answer)

    async def _answer_of(self, message: Message, query: CallbackQuery) -> str | None:
        assert query.data is not None
        try:
            turn_id, place, choice = (
                int(part) for part in query.data.removeprefix(CALLBACK_PREFIX).split(":")
            )
        except ValueError:
            return None
        _, thread_id = topic_key(message)
        session = await self._sessions.get_or_open(
            tg_user_id=query.from_user.id,
            tg_chat_id=message.chat.id,
            tg_message_thread_id=thread_id,
            display_name=query.from_user.full_name,
        )
        async with SessionLocal() as db:
            turn = await turn_service.get_by_id(db, turn_id)
        if turn is None or turn.chat_id != session.db_chat_id:
            return None
        raw = await cache.current().get(_KEY.format(turn_id=turn_id))
        if raw is None:
            return None
        questions = orjson.loads(raw)
        try:
            return str(questions[place]["options"][choice])
        except IndexError, KeyError, TypeError:
            return None

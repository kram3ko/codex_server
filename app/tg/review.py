"""/review in Telegram: Codex reviews the code of the chat's project.

`/review` alone offers the uncommitted changes or the branch against main;
`/review <sha>` reviews a commit, `/review <branch>` the branch against it,
and any longer text is a review with those instructions. The review's reply
ends with a button that asks Codex to fix what it found.
"""

import re

from aiogram import Bot
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.services.codex.review import ReviewKind, ReviewTarget
from app.tg.delivery.target import TgTarget
from app.tg.markdown import tg_markdown
from app.tg.turns import TgTurns

CALLBACK_PREFIX = "review:"
_UNCOMMITTED = "review:uncommitted"
_AGAINST_MAIN = "review:main"
_FIX = "review:fix"
_MAIN_BRANCH = "main"
_SHA = re.compile(r"[0-9a-fA-F]{7,40}")
_CHOOSE_TEXT = "🔎 Что проверить?"
_FIX_OFFER_TEXT = "🛠 Исправить найденное?"
_FIX_TEXT = "Исправь проблемы, найденные в ревью."


async def offer_fix(bot: Bot, target: TgTarget) -> None:
    keyboard = InlineKeyboardBuilder()
    keyboard.button(text="🛠 Исправить", callback_data=_FIX)
    await bot.send_message(
        chat_id=target.chat_id,
        text=tg_markdown.escape(_FIX_OFFER_TEXT),
        message_thread_id=target.thread_id,
        reply_markup=keyboard.as_markup(),
    )


class TgReview:
    def __init__(self, turns: TgTurns) -> None:
        self._turns = turns

    async def on_command(self, message: Message, args: str | None) -> None:
        if message.from_user is None:
            return
        wanted = (args or "").strip()
        if not wanted:
            keyboard = InlineKeyboardBuilder()
            keyboard.button(text="Незакоммиченное", callback_data=_UNCOMMITTED)
            keyboard.button(text=f"Ветка против {_MAIN_BRANCH}", callback_data=_AGAINST_MAIN)
            keyboard.adjust(1)
            markup = keyboard.as_markup()
            await message.answer(tg_markdown.escape(_CHOOSE_TEXT), reply_markup=markup)
            return
        await self._turns.review(message, message.from_user, _target_of(wanted))

    async def on_callback(self, query: CallbackQuery) -> None:
        await query.answer()
        if not isinstance(query.message, Message):
            return
        if query.data == _FIX:
            await self._turns.say(query.message, query.from_user, _FIX_TEXT)
            return
        if query.data == _UNCOMMITTED:
            target = ReviewTarget(kind=ReviewKind.UNCOMMITTED)
        elif query.data == _AGAINST_MAIN:
            target = ReviewTarget(kind=ReviewKind.BASE_BRANCH, branch=_MAIN_BRANCH)
        else:
            return
        await self._turns.review(query.message, query.from_user, target)


def _target_of(wanted: str) -> ReviewTarget:
    if _SHA.fullmatch(wanted):
        return ReviewTarget(kind=ReviewKind.COMMIT, sha=wanted)
    if " " not in wanted:
        return ReviewTarget(kind=ReviewKind.BASE_BRANCH, branch=wanted)
    return ReviewTarget(kind=ReviewKind.CUSTOM, instructions=wanted)

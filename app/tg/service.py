"""Telegram bot lifecycle. Webhook (prod) or polling fallback (local/dev).

Toggle через `TG_WEBHOOK_URL`: задано → webhook, інакше → polling
(`app/tg/polling.py`, видаляється коли публічний URL доступний).
"""

import asyncio
import contextlib
from typing import Any

import structlog
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllGroupChats,
    BotCommandScopeChat,
    MenuButtonWebApp,
    Message,
    WebAppInfo,
)
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from app.config import settings
from app.db.base import SessionLocal
from app.services.cache.default import cache
from app.services.chat_branching.default import chat_branching
from app.services.chats.default import chat_service
from app.services.codex_prefs.default import codex_prefs_service
from app.services.integrations.default import integration_changes, integration_service
from app.services.integrations.runtime import materialize
from app.services.integrations.schemas import IntegrationKind, TelegramOptions
from app.services.message_queue.default import message_queue
from app.services.projects.default import chat_projects, projects
from app.services.stt.default import stt_service
from app.services.turns.tasks import active_turns, queue_drain, turn_launcher
from app.tg.albums import AlbumCollector
from app.tg.branches import CALLBACK_PREFIX as BRANCH_CALLBACK_PREFIX
from app.tg.branches import TgBranches
from app.tg.codex_view import CALLBACK_PREFIX as CODEX_CALLBACK_PREFIX
from app.tg.codex_view import TgCodexView
from app.tg.dedupe import UpdateDeduper
from app.tg.delivery.follower import TurnFollower
from app.tg.delivery.watcher import TurnWatcher
from app.tg.handlers import TGHandlers
from app.tg.panel import panel_url
from app.tg.polling import PollingMode
from app.tg.projects import CALLBACK_PREFIX, TGProjectPicker
from app.tg.questions import CALLBACK_PREFIX as QUESTIONS_CALLBACK_PREFIX
from app.tg.questions import TgQuestions
from app.tg.queue_view import CALLBACK_PREFIX as QUEUE_CALLBACK_PREFIX
from app.tg.queue_view import TgQueueView
from app.tg.registration import register_webhook
from app.tg.registry import ChatRegistry, membership_changed
from app.tg.review import CALLBACK_PREFIX as REVIEW_CALLBACK_PREFIX
from app.tg.review import TgReview
from app.tg.sessions import ChatSessionStore
from app.tg.turns import TgTurns
from app.utils.loop_scoped import LoopScoped

WEB_APP_BUTTON = "Codex"
_COMMANDS = (
    ("stop", "Остановить ответ"),
    ("queue", "Очередь; с текстом — поставить в очередь"),
    ("model", "Модель и рассуждения"),
    ("limits", "Лимиты Codex"),
    ("review", "Ревью кода"),
    ("fork", "Ветка чата в новой теме"),
    ("revert", "Откатить последнее сообщение (или то, на которое ответил)"),
    ("new", "Новый thread"),
    ("reset", "Закрыть сессию"),
)
_ADMIN_COMMANDS = (("project", "Проект этого чата"),)
_RELISTEN_SECONDS = 5.0

log = structlog.get_logger(__name__)


class TGBotService:
    def __init__(self) -> None:
        self._bot: Bot | None = None
        self._dispatcher: Dispatcher | None = None
        self._polling: PollingMode | None = None
        self._mode: str = "off"
        self._sessions = ChatSessionStore()
        self._stt = stt_service
        self._turns = TgTurns(self._stt, turn_launcher, active_turns)
        self._handlers = self._build_handlers()
        self._projects = TGProjectPicker(self._sessions, projects, chat_projects, chat_service)
        self._queue_view = self._build_queue_view()
        self._codex_view = self._build_codex_view()
        self._questions = TgQuestions(self._sessions, self._turns)
        self._review = TgReview(self._turns)
        self._branches = TgBranches(self._sessions, chat_branching, chat_service)
        self._settings_task: asyncio.Task | None = None
        self._watcher: TurnWatcher | None = None
        self._watch_task: asyncio.Task[None] | None = None
        self._revision: str | None = None
        self._runtime_revision: str | None = None

    def _build_handlers(self) -> TGHandlers:
        albums = AlbumCollector(cache.current(), delay_s=settings.TG_ALBUM_DELAY_SECONDS)
        return TGHandlers(self._sessions, self._turns, active_turns, albums)

    def _build_codex_view(self) -> TgCodexView:
        return TgCodexView(self._sessions, codex_prefs_service)

    def _build_queue_view(self) -> TgQueueView:
        return TgQueueView(self._sessions, self._turns, message_queue, queue_drain)

    async def _on_review(self, message: Message, command: CommandObject) -> None:
        await self._review.on_command(message, command.args)

    async def _on_queue(self, message: Message, command: CommandObject) -> None:
        await self._queue_view.on_command(message, command.args)

    @property
    def bot(self) -> Bot | None:
        return self._bot

    @property
    def webhook_secret(self) -> str:
        return settings.TG_WEBHOOK_SECRET

    @property
    def mode(self) -> str:
        return self._mode

    async def start(self) -> None:
        await self._refresh_settings()
        self._settings_task = asyncio.create_task(
            self._follow_settings(), name="integration-settings"
        )

    async def _follow_settings(self) -> None:
        """Applies integrations again whenever any process saves them. After a
        lost connection they are re-read once, for a change made meanwhile."""
        while True:
            try:
                async with integration_changes.listen() as changes:
                    await self._apply_settings()
                    while True:
                        await changes.next(None)
                        await self._apply_settings()
            except RedisError, OSError:
                log.warning("integration_changes_lost")
                await asyncio.sleep(_RELISTEN_SECONDS)

    async def _apply_settings(self) -> None:
        try:
            await self._refresh_settings()
        except SQLAlchemyError, ValueError, OSError, TelegramAPIError:
            log.warning("integration_refresh_failed")

    async def _refresh_settings(self) -> None:
        from sqlalchemy import text

        async with SessionLocal() as db:
            # Serialize snapshots across workers so an older snapshot cannot replace a new one.
            await db.execute(text("SELECT pg_advisory_xact_lock(6241831)"))
            rows = await integration_service.list(db)
            runtime_revision = str(
                [(row.id, row.updated_at) for row in rows if row.kind != IntegrationKind.TELEGRAM]
            )
            if runtime_revision != self._runtime_revision:
                await asyncio.to_thread(
                    materialize, rows, integration_service.cipher, settings.SSH_VAULT_DIR
                )
                self._runtime_revision = runtime_revision
            row = next((row for row in rows if row.kind == IntegrationKind.TELEGRAM), None)
        revision = str((row.id, row.updated_at)) if row else "off"
        if revision == self._revision:
            return
        await self._stop_connection()
        self._sessions = ChatSessionStore()
        self._handlers = self._build_handlers()
        self._projects = TGProjectPicker(self._sessions, projects, chat_projects, chat_service)
        self._queue_view = self._build_queue_view()
        self._codex_view = self._build_codex_view()
        self._questions = TgQuestions(self._sessions, self._turns)
        self._review = TgReview(self._turns)
        self._branches = TgBranches(self._sessions, chat_branching, chat_service)
        token = webhook_secret = webhook_url = ""
        admin_ids: set[int] = set()
        enabled = row is not None and row.enabled
        if row is not None and enabled:
            options = TelegramOptions.model_validate(row.options.get("telegram", {}))
            token = await asyncio.to_thread(integration_service.cipher.unseal, row.secret)
            webhook_secret = await asyncio.to_thread(
                integration_service.cipher.unseal, row.options["webhook_secret"]
            )
            webhook_url = options.webhook_url
            admin_ids = set(options.admin_ids)
        # Every worker's bot service writes these shared settings from the same
        # row. They are swapped in one go, never blanked first: a blank would
        # show to a sibling worker that is in the middle of starting its bot.
        settings.TG_BOT_TOKEN = token
        settings.TG_WEBHOOK_SECRET = webhook_secret
        settings.TG_WEBHOOK_URL = webhook_url
        settings.TG_ADMIN_USER_IDS = admin_ids
        if enabled:
            from app.services.users.default import user_service

            async with SessionLocal() as db:
                promoted, demoted = await user_service.sync_admin_roles(
                    db, settings.TG_ADMIN_USER_IDS
                )
                await db.commit()
            if promoted or demoted:
                log.info("tg_admin_roles_synced", promoted=promoted, demoted=demoted)
            await self._start_configured()
            if self._bot is None:
                return
        self._revision = revision

    async def _start_configured(self) -> None:
        if not settings.TG_BOT_TOKEN or settings.TG_BOT_TOKEN.startswith("123456:"):
            log.info("tg_bot_skipped", reason="token_not_set")
            return

        bot = Bot(
            token=settings.TG_BOT_TOKEN,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True),
        )
        try:
            me = await bot.get_me()
        except TelegramAPIError:
            log.exception("tg_bot_auth_failed")
            await bot.session.close()
            return

        self._bot = bot
        self._dispatcher = self._build_dispatcher()
        log.info("tg_bot_connected", username=me.username, id=me.id)
        self._watcher = TurnWatcher(TurnFollower(bot))
        self._watch_task = asyncio.create_task(self._watcher.run(), name="tg-turn-watch")
        await self._register_bot_commands()
        await self._register_web_app_button()

        if settings.TG_WEBHOOK_URL and settings.TG_WEBHOOK_SECRET:
            await self._start_webhook()
        else:
            await self._start_polling()

    async def feed_update(self, update: dict[str, Any]) -> None:
        """An update the dispatcher cannot validate is logged and skipped
        there: answered with an error, Telegram would deliver it forever."""
        if self._mode != "webhook" or self._bot is None or self._dispatcher is None:
            log.warning("tg_update_dropped", reason="bot_not_in_webhook_mode", mode=self._mode)
            return
        await self._dispatcher.feed_raw_update(self._bot, update)

    async def stop(self) -> None:
        if self._settings_task is not None:
            self._settings_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._settings_task
            self._settings_task = None
        await self._stop_connection()

    async def _stop_connection(self) -> None:
        await self._stop_watching()
        if self._mode == "webhook" and self._bot is not None:
            with contextlib.suppress(Exception):
                await self._bot.delete_webhook(drop_pending_updates=False)
        if self._polling is not None:
            await self._polling.stop()
            self._polling = None
        if self._bot is not None:
            with contextlib.suppress(Exception):
                await self._bot.session.close()
            self._bot = None
        self._dispatcher = None
        self._mode = "off"

    async def _stop_watching(self) -> None:
        if self._watch_task is not None:
            self._watch_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._watch_task
            self._watch_task = None
        if self._watcher is not None:
            await self._watcher.stop()
            self._watcher = None

    async def _start_webhook(self) -> None:
        assert self._bot is not None and self._dispatcher is not None
        try:
            await register_webhook(
                self._bot,
                settings.TG_WEBHOOK_URL,
                settings.TG_WEBHOOK_SECRET,
                self._dispatcher.resolve_used_update_types(),
            )
        except TelegramAPIError:
            log.exception("tg_webhook_register_failed", url=settings.TG_WEBHOOK_URL)
            with contextlib.suppress(Exception):
                await self._bot.session.close()
            self._bot = None
            self._dispatcher = None
            return
        self._mode = "webhook"
        log.info(
            "tg_bot_started",
            mode="webhook",
            url=settings.TG_WEBHOOK_URL,
            admin_user_ids=settings.TG_ADMIN_USER_IDS,
            stt_enabled=self._stt.enabled,
        )

    async def _start_polling(self) -> None:
        assert self._bot is not None and self._dispatcher is not None
        # Drop any leftover webhook config so Telegram переключиться на polling.
        with contextlib.suppress(Exception):
            await self._bot.delete_webhook(drop_pending_updates=False)
        self._polling = PollingMode(self._bot, self._dispatcher)
        await self._polling.start()
        self._mode = "polling"
        log.info(
            "tg_bot_started",
            mode=self._mode,
            owner=self._polling.is_owner,
            admin_user_ids=settings.TG_ADMIN_USER_IDS,
            stt_enabled=self._stt.enabled,
        )

    async def _register_bot_commands(self) -> None:
        """The same menu in private chats and groups; admins also see their own.

        The menu only suggests: a command typed by hand works the same, and
        the server checks the sender's rights whatever the menu showed.
        """
        assert self._bot is not None
        base_commands = [BotCommand(command=name, description=text) for name, text in _COMMANDS]
        admin_commands = [
            *base_commands,
            *(BotCommand(command=name, description=text) for name, text in _ADMIN_COMMANDS),
        ]
        try:
            await self._bot.set_my_commands(base_commands)
            await self._bot.set_my_commands(base_commands, scope=BotCommandScopeAllGroupChats())
            for admin_id in settings.TG_ADMIN_USER_IDS:
                await self._bot.set_my_commands(
                    admin_commands, scope=BotCommandScopeChat(chat_id=admin_id)
                )
        except TelegramAPIError as exc:
            log.warning("tg_commands_register_failed", error=str(exc))

    async def _register_web_app_button(self) -> None:
        assert self._bot is not None
        url = panel_url()
        if url is None:
            return
        try:
            await self._bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(text=WEB_APP_BUTTON, web_app=WebAppInfo(url=url))
            )
        except TelegramAPIError as exc:
            log.warning("tg_web_app_button_failed", error=str(exc))

    def _build_dispatcher(self) -> Dispatcher:
        dispatcher = Dispatcher()
        dispatcher.update.outer_middleware(
            UpdateDeduper(cache.current(), ttl_s=settings.TG_UPDATE_DEDUPE_TTL_S)
        )
        dispatcher.message.outer_middleware(ChatRegistry())
        dispatcher.my_chat_member.outer_middleware(ChatRegistry())
        dispatcher.my_chat_member.register(membership_changed)
        incoming_filter = F.photo | F.document | F.text | F.voice | F.audio | F.video_note
        dispatcher.message.register(self._handlers.on_start, CommandStart())
        dispatcher.message.register(self._handlers.on_new, Command("new"))
        dispatcher.message.register(self._handlers.on_reset, Command("reset"))
        dispatcher.message.register(self._handlers.on_stop, Command("stop"))
        dispatcher.message.register(self._on_queue, Command("queue"))
        dispatcher.message.register(self._handlers.on_limits, Command("limits"))
        dispatcher.message.register(self._codex_view.on_command, Command("model"))
        dispatcher.message.register(self._on_review, Command("review"))
        dispatcher.message.register(self._branches.on_fork, Command("fork"))
        dispatcher.message.register(self._branches.on_revert, Command("revert"))
        dispatcher.message.register(self._projects.on_command, Command("project"))
        dispatcher.message.register(self._handlers.on_incoming, incoming_filter)
        dispatcher.callback_query.register(
            self._projects.on_callback, F.data.startswith(CALLBACK_PREFIX)
        )
        dispatcher.callback_query.register(
            self._queue_view.on_callback, F.data.startswith(QUEUE_CALLBACK_PREFIX)
        )
        dispatcher.callback_query.register(
            self._codex_view.on_callback, F.data.startswith(CODEX_CALLBACK_PREFIX)
        )
        dispatcher.callback_query.register(
            self._questions.on_callback, F.data.startswith(QUESTIONS_CALLBACK_PREFIX)
        )
        dispatcher.callback_query.register(
            self._review.on_callback, F.data.startswith(REVIEW_CALLBACK_PREFIX)
        )
        dispatcher.callback_query.register(
            self._branches.on_callback, F.data.startswith(BRANCH_CALLBACK_PREFIX)
        )
        dispatcher.callback_query.register(self._handlers.on_callback, F.data)
        return dispatcher


tg_bot_service = LoopScoped(TGBotService)

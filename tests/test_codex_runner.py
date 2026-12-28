"""`open_codex_turn` quarantine + thread_id передача у CodexClient.

Перевіряємо що stored thread_id з chats.codex_thread_id передається у клієнт
як initial_thread_id, але **тільки якщо** Redis не помітив його як broken.
"""

from typing import ClassVar
from unittest.mock import AsyncMock, create_autospec

import pytest

from app.services.codex import runner
from app.services.codex_prefs.schemas import TurnOptions
from app.services.runtime_settings.schemas import Compaction, RuntimeSettings
from app.services.runtime_settings.service import RuntimeSettingsService
from app.utils.loop_scoped import LoopScoped

PROJECT = "CashFlow"
RELATED = "checker-frontend"


class _RecordingCache:
    def __init__(self, quarantined: set[str]) -> None:
        self._quarantined = quarantined

    async def get(self, key: str) -> bytes | None:
        for thread_id in self._quarantined:
            if key.endswith(thread_id):
                return b"broken"
        return None


class _RecordingClient:
    last_kwargs: dict | None = None
    thread_id = "stored-tid"
    calls: ClassVar[list[tuple[str, dict]]] = []

    def __init__(self, **kwargs) -> None:
        type(self).last_kwargs = kwargs

    async def connect(self) -> None: ...
    async def close(self) -> None: ...

    async def ensure_thread(self) -> str:
        return self.thread_id

    async def call(self, method: str, params: dict) -> dict:
        type(self).calls.append((str(method), params))
        return {}

    @property
    def current_thread_id(self) -> str | None:
        return None


@pytest.fixture
def patch_runner(monkeypatch: pytest.MonkeyPatch):
    _RecordingClient.last_kwargs = None
    _RecordingClient.thread_id = "stored-tid"
    _RecordingClient.calls = []

    async def _fake_load(chat_id: int) -> runner.ChatPlace:
        return runner.ChatPlace(thread_id="stored-tid", project=PROJECT, related=(RELATED,))

    async def _fake_options(user_id: int, sidecar: object) -> TurnOptions:
        return TurnOptions()

    monkeypatch.setattr(runner, "_load_chat_place", _fake_load)
    monkeypatch.setattr(runner, "_load_turn_options", _fake_options)
    monkeypatch.setattr(runner, "CodexClient", _RecordingClient)
    monkeypatch.setattr(runner.settings, "CODEX_THREAD_REUSE_ENABLED", True)
    monkeypatch.setattr(runner, "runtime_settings_service", _runtime_settings(RuntimeSettings()))


def _runtime_settings(value: RuntimeSettings) -> RuntimeSettingsService:
    service = create_autospec(RuntimeSettingsService, instance=True)
    service.get = AsyncMock(return_value=value)
    return service


@pytest.mark.asyncio
async def test_open_codex_turn_passes_stored_thread_id(
    monkeypatch: pytest.MonkeyPatch, patch_runner: None
) -> None:
    monkeypatch.setattr(runner, "cache", LoopScoped(lambda: _RecordingCache(quarantined=set())))

    async with runner.open_codex_turn(1, user_id=1, is_admin=True, seed_history=False):
        pass

    assert _RecordingClient.last_kwargs is not None
    assert _RecordingClient.last_kwargs["initial_thread_id"] == "stored-tid"


@pytest.mark.asyncio
async def test_open_codex_turn_skips_quarantined_thread(
    monkeypatch: pytest.MonkeyPatch, patch_runner: None
) -> None:
    monkeypatch.setattr(
        runner, "cache", LoopScoped(lambda: _RecordingCache(quarantined={"stored-tid"}))
    )

    async with runner.open_codex_turn(1, user_id=1, is_admin=True, seed_history=False):
        pass

    assert _RecordingClient.last_kwargs is not None
    assert _RecordingClient.last_kwargs["initial_thread_id"] is None


@pytest.mark.asyncio
async def test_open_codex_turn_skips_thread_when_reuse_disabled(
    monkeypatch: pytest.MonkeyPatch, patch_runner: None
) -> None:
    monkeypatch.setattr(runner.settings, "CODEX_THREAD_REUSE_ENABLED", False)
    monkeypatch.setattr(runner, "cache", LoopScoped(lambda: _RecordingCache(quarantined=set())))

    async with runner.open_codex_turn(1, user_id=1, is_admin=True, seed_history=False):
        pass

    assert _RecordingClient.last_kwargs is not None
    assert _RecordingClient.last_kwargs["initial_thread_id"] is None


@pytest.mark.asyncio
async def test_a_turn_carries_the_compaction_settings_to_codex(
    monkeypatch: pytest.MonkeyPatch, patch_runner: None
) -> None:
    monkeypatch.setattr(runner, "cache", LoopScoped(lambda: _RecordingCache(quarantined=set())))
    chosen = RuntimeSettings(compaction=Compaction(token_limit=120_000, after_reply_percent=80))
    monkeypatch.setattr(runner, "runtime_settings_service", _runtime_settings(chosen))

    async with runner.open_codex_turn(1, user_id=1, is_admin=True, seed_history=False):
        pass

    assert _RecordingClient.last_kwargs is not None
    config = _RecordingClient.last_kwargs["thread_config"]
    assert config["model_auto_compact_token_limit"] == 120_000
    assert config["model_post_turn_compact_threshold_percent"] == 80
    assert config["features.async_compaction"]["enabled"] is False
    assert any(key.startswith("mcp_servers.") for key in config)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("is_admin", "cwd"),
    [(True, f"/home/codex/projects/{PROJECT}"), (False, "/home/codex/workspace")],
)
async def test_an_admin_turn_works_in_the_chats_project_and_a_guest_turn_does_not(
    monkeypatch: pytest.MonkeyPatch, patch_runner: None, is_admin: bool, cwd: str
) -> None:
    monkeypatch.setattr(runner, "cache", LoopScoped(lambda: _RecordingCache(quarantined=set())))
    monkeypatch.setattr(runner, "make_ws_token", lambda sidecar: "token")

    async with runner.open_codex_turn(1, user_id=1, is_admin=is_admin, seed_history=False):
        pass

    assert _RecordingClient.last_kwargs is not None
    assert _RecordingClient.last_kwargs["cwd"] == cwd
    note = _RecordingClient.last_kwargs["developer_instructions"]
    if is_admin:
        assert f"/home/codex/projects/{RELATED}" in note
    else:
        assert note is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("opened", "told"), [("stored-tid", True), ("new-tid", False)])
async def test_changed_projects_reach_a_resumed_thread_before_the_turn(
    monkeypatch: pytest.MonkeyPatch, patch_runner: None, opened: str, told: bool
) -> None:
    monkeypatch.setattr(runner, "cache", LoopScoped(lambda: _RecordingCache(quarantined=set())))
    monkeypatch.setattr(runner, "make_ws_token", lambda sidecar: "token")
    marked: list[int] = []

    async def _fake_load(chat_id: int) -> runner.ChatPlace:
        return runner.ChatPlace(
            thread_id="stored-tid", project=PROJECT, related=(RELATED,), projects_changed=True
        )

    async def _mark(chat_id: int) -> None:
        marked.append(chat_id)

    async def _seed(client: object, chat_id: int) -> None: ...

    monkeypatch.setattr(runner, "_load_chat_place", _fake_load)
    monkeypatch.setattr(runner, "_mark_projects_told", _mark)
    monkeypatch.setattr(runner, "_seed_history", _seed)
    _RecordingClient.thread_id = opened

    async with runner.open_codex_turn(7, user_id=1, is_admin=True):
        pass

    injected = [
        params for method, params in _RecordingClient.calls if method == "thread/inject_items"
    ]
    if told:
        assert len(injected) == 1
        text = injected[0]["items"][0]["content"][0]["text"]
        assert f"/home/codex/projects/{PROJECT}" in text
        assert f"/home/codex/projects/{RELATED}" in text
    else:
        assert injected == []
    assert marked == [7]

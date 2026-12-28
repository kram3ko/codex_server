"""CodexTurnSession — turn/start params, paginated turn probe, model catalog."""

from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest

from app.services.codex.events import DoneEvent, NoticeEvent, NoticeKind
from app.services.codex.review import ReviewKind, ReviewTarget
from app.services.codex.shared import Method
from app.services.codex.thread import CodexThreadSession
from app.services.codex.transport import AppServerClient, AppServerError, Notification
from app.services.codex.turn import CodexTurnSession


class _ScriptedTransport(AppServerClient):
    def __init__(self, script: Callable[[str, dict[str, Any]], Any]) -> None:
        super().__init__(url="ws://test")
        self._script = script
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        self.calls.append((method, params or {}))
        return self._script(method, params or {})


def _session(transport: _ScriptedTransport, **kwargs: Any) -> CodexTurnSession:
    threads = CodexThreadSession(
        transport=transport,
        cwd="/tmp",
        approval_policy="never",
        sandbox="danger-full-access",
        initial_thread_id="t1",
        on_thread_change=None,
    )
    return CodexTurnSession(transport=transport, threads=threads, **kwargs)


def test_turn_params_include_model_and_effort() -> None:
    transport = _ScriptedTransport(lambda _m, _p: {})
    session = _session(transport, model="gpt-6-astra", reasoning_effort="high")
    params = session._build_turn_params("t1", [{"type": "text", "text": "hi"}])
    assert params["model"] == "gpt-6-astra"
    assert params["effort"] == "high"


def test_turn_params_omit_unset_overrides() -> None:
    transport = _ScriptedTransport(lambda _m, _p: {})
    session = _session(transport)
    params = session._build_turn_params("t1", [{"type": "text", "text": "hi"}])
    assert "model" not in params
    assert "effort" not in params


@pytest.mark.parametrize("include_items", [False, True])
async def test_probe_pages_through_turns_list(include_items: bool) -> None:
    pages = {
        None: {"data": [{"id": "new", "status": "inProgress"}], "nextCursor": "c1"},
        "c1": {
            "data": [
                {
                    "id": "old",
                    "status": "completed",
                    "items": [
                        {"type": "agentMessage", "text": "saved answer"},
                    ],
                }
            ],
            "nextCursor": None,
        },
    }

    def script(method: str, params: dict[str, Any]) -> Any:
        assert method == Method.THREAD_TURNS_LIST
        assert params["itemsView"] == ("full" if include_items else "notLoaded")
        return pages[params.get("cursor")]

    transport = _ScriptedTransport(script)
    session = _session(transport)
    if include_items:
        snapshot = await session.read_turn("t1", "old")
        assert snapshot is not None
        assert snapshot.id == "old"
        assert snapshot.items[0]["text"] == "saved answer"
    else:
        assert await session.probe_turn_status("t1", "old") == "completed"
    assert len(transport.calls) == 2


async def test_probe_returns_none_when_turn_missing() -> None:
    transport = _ScriptedTransport(lambda _m, _p: {"data": [], "nextCursor": None})
    session = _session(transport)
    assert await session.probe_turn_status("t1", "ghost") is None


@pytest.mark.parametrize("page", [{"data": None}, {"data": [], "nextCursor": "more"}])
async def test_incomplete_history_is_not_reported_as_missing(page) -> None:
    session = _session(_ScriptedTransport(lambda _m, _p: page))
    with pytest.raises(AppServerError):
        await session.read_turn("t1", "target")


async def test_list_models_follows_cursor() -> None:
    pages = {
        None: {"data": [{"id": "a"}], "nextCursor": "n"},
        "n": {"data": [{"id": "b"}], "nextCursor": None},
    }
    transport = _ScriptedTransport(lambda _m, p: pages[p.get("cursor")])
    session = _session(transport)
    assert [m["id"] for m in await session.list_models()] == ["a", "b"]


def _thread_session(transport: _ScriptedTransport, **kwargs: Any) -> CodexThreadSession:
    return CodexThreadSession(
        transport=transport,
        cwd="/tmp",
        approval_policy="never",
        sandbox="danger-full-access",
        on_thread_change=None,
        **kwargs,
    )


async def test_thread_start_and_resume_carry_thread_config() -> None:
    config = {"mcp_servers.codex_app": {"http_headers": {"X-Codex-Authz": "tok"}}}
    transport = _ScriptedTransport(lambda _m, _p: {"thread": {"id": "t-new"}})

    await _thread_session(transport, initial_thread_id=None, thread_config=config).ensure_thread()
    await _thread_session(transport, initial_thread_id="t1", thread_config=config).ensure_thread()

    methods = [m for m, _ in transport.calls]
    assert methods == [Method.THREAD_START, Method.THREAD_RESUME]
    assert all(p["config"] == config for _, p in transport.calls)


async def test_thread_params_omit_config_when_unset() -> None:
    transport = _ScriptedTransport(lambda _m, _p: {"thread": {"id": "t-new"}})
    await _thread_session(transport, initial_thread_id=None).ensure_thread()
    assert "config" not in transport.calls[0][1]


async def test_a_review_turn_starts_codex_review_instead_of_a_turn() -> None:
    def script(method: str, _params: dict[str, Any]) -> Any:
        if method != Method.REVIEW_START:
            return {"thread": {"id": "t1"}}
        raise AppServerError(-32603, "stop after the start request")

    transport = _ScriptedTransport(script)
    review = ReviewTarget(kind=ReviewKind.BASE_BRANCH, branch="main")

    events = [event async for event in _session(transport).run_turn("ignored", review=review)]

    assert transport.calls[-1] == (
        Method.REVIEW_START,
        {"threadId": "t1", "target": {"type": "baseBranch", "branch": "main"}},
    )
    assert all(method != Method.TURN_START for method, _ in transport.calls)
    assert len(events) == 1


class _NotifyingTransport(_ScriptedTransport):
    def __init__(self, notes: list[Notification]) -> None:
        super().__init__(lambda _m, _p: {"thread": {"id": "t1"}, "turn": {"id": "u1"}})
        self._notes = notes

    async def notifications(self) -> AsyncIterator[Notification]:
        for note in self._notes:
            yield note


async def test_only_warnings_about_the_chats_thread_reach_the_turn() -> None:
    transport = _NotifyingTransport(
        [
            Notification(method="warning", params={"message": "theirs", "threadId": "t2"}),
            Notification(method="warning", params={"message": "global"}),
            Notification(method="warning", params={"message": "mine", "threadId": "t1"}),
            Notification(
                method="turn/completed",
                params={"turn": {"status": "completed"}, "finalText": "done"},
                turn_id="u1",
            ),
        ]
    )

    events = [event async for event in _session(transport).run_turn("hi")]

    assert events == [
        NoticeEvent(kind=NoticeKind.WARNING, text="mine"),
        DoneEvent(final_text="done"),
    ]

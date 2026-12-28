"""The live transcription socket opens only for the panel's own pages."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api.voice import router

HOST = "testserver"


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


@pytest.mark.parametrize("origin", [None, "https://elsewhere.example"])
def test_a_page_from_another_site_is_turned_away(origin: str | None) -> None:
    headers = {"origin": origin} if origin else {}

    with (
        pytest.raises(WebSocketDisconnect) as closed,
        _client().websocket_connect("/api/voice/transcribe", headers=headers),
    ):
        pass

    assert closed.value.code == 1008


def test_a_page_without_a_session_is_turned_away() -> None:
    with (
        pytest.raises(WebSocketDisconnect) as closed,
        _client().websocket_connect("/api/voice/transcribe", headers={"origin": f"http://{HOST}"}),
    ):
        pass

    assert closed.value.code == 1008

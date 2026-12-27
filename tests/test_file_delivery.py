from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx2
import pytest
from fastapi import FastAPI

from app.api import files
from app.services.codex.events.translate import _mcp_attachments
from app.services.uploads import delivery


def test_only_successful_local_send_attaches_upload() -> None:
    item = {"server": "codex_app", "tool": "send_file"}
    for result in (
        {"structuredContent": {"upload_id": 7}},
        {"content": [{"type": "text", "text": '{"upload_id":7}'}]},
    ):
        assert _mcp_attachments(dict(item, result=result))[0].source == "upload:7"
        assert not _mcp_attachments(dict(item, server="other", result=result))
        assert not _mcp_attachments(dict(item, result=result, error="failed"))


async def test_transfer_is_single_use(monkeypatch: pytest.MonkeyPatch) -> None:
    ticket = delivery.Transfer(
        user_id=1, chat_id=2, turn_id=3, filename="a.pdf", mime="application/pdf", limit=5
    )
    redis = AsyncMock()
    redis.getdel.side_effect = [ticket.model_dump_json(), None]
    monkeypatch.setattr(delivery.cache, "current", lambda: redis)
    assert await delivery.take_transfer("secret") == ticket
    assert await delivery.take_transfer("secret") is None
    assert "secret" not in redis.getdel.call_args.args[0]


async def test_download_and_expiry(monkeypatch: pytest.MonkeyPatch) -> None:
    app = FastAPI()
    app.include_router(files.router)
    upload = SimpleNamespace(filename="a b.pdf", size=4)
    monkeypatch.setattr(files, "shared_file", AsyncMock(side_effect=[upload, upload, None]))
    monkeypatch.setattr(files, "available_key", AsyncMock(return_value="object"))

    async def stream(key: str):
        assert key == "object"
        yield b"%PDF"

    monkeypatch.setattr(files.storage_service, "stream", stream)
    url = "https://example.org/files/" + "a" * 43
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app)) as client:
        assert (await client.head(url)).headers["content-length"] == "4"
        response = await client.get(url)
        assert response.content == b"%PDF"
        assert "a%20b.pdf" in response.headers["content-disposition"]
        assert (await client.get(url)).status_code == 404

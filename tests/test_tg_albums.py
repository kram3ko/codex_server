import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, create_autospec
from uuid import uuid4

import pytest
from aiogram.types import Message

from app.services.turns.active import ActiveTurns
from app.tg import media
from app.tg.albums import AlbumCollector
from app.tg.handlers import TGHandlers
from app.tg.sessions import ChatSessionStore
from app.tg.turns import TgTurns


def message(number, *, group="album", chat=123, **fields):
    return Message.model_validate(
        {
            "message_id": number,
            "date": datetime.now(UTC),
            "chat": {"id": chat, "type": "private"},
            "from": {"id": 42, "is_bot": False, "first_name": "Test"},
            "media_group_id": group,
            "photo": [
                {"file_id": str(number), "file_unique_id": str(number), "width": 100, "height": 100}
            ],
            **fields,
        }
    )


@pytest.mark.integration
async def test_album_across_collectors_runs_once_in_message_order(redis_client):
    group = uuid4().hex
    first = AlbumCollector(redis_client, delay_s=0.05)
    second = AlbumCollector(redis_client, delay_s=0.05)
    results = await asyncio.gather(
        first.collect(message(3, group=group)),
        second.collect(message(1, group=group, caption="Evaluate")),
        first.collect(message(2, group=group)),
        second.collect(message(2, group=group)),
    )
    albums = [result for result in results if result is not None]
    assert len(albums) == 1
    assert [item.message_id for item in albums[0]] == [1, 2, 3]
    assert albums[0][0].caption == "Evaluate"


@pytest.mark.integration
async def test_chats_and_groups_are_isolated(redis_client):
    collector = AlbumCollector(redis_client, delay_s=0.01)
    results = await asyncio.gather(
        collector.collect(message(1, group="a", chat=1)),
        collector.collect(message(2, group="a", chat=2)),
        collector.collect(message(3, group="b", chat=1)),
    )
    assert [[item.message_id for item in result] for result in results] == [[1], [2], [3]]


@pytest.mark.integration
async def test_later_photo_extends_collection_window(redis_client):
    collector = AlbumCollector(redis_client, delay_s=0.1)
    group = uuid4().hex
    first = asyncio.create_task(collector.collect(message(1, group=group)))
    await asyncio.sleep(0.06)
    second = asyncio.create_task(collector.collect(message(2, group=group)))
    await asyncio.sleep(0.06)
    assert not first.done()
    results = await asyncio.gather(first, second)
    albums = [result for result in results if result is not None]
    assert len(albums) == 1
    assert [item.message_id for item in albums[0]] == [1, 2]


async def test_single_message_does_not_use_redis():
    redis = AsyncMock()
    incoming = message(1, group=None)
    assert await AlbumCollector(redis, delay_s=1).collect(incoming) == (incoming,)
    redis.execute_command.assert_not_called()


async def test_all_album_photos_and_caption_are_read(monkeypatch):
    ids = iter(range(1, 10))
    monkeypatch.setattr(media, "_download_to_buf", AsyncMock())
    monkeypatch.setattr(media, "_persist_buf", AsyncMock(side_effect=lambda *a, **k: next(ids)))
    album = (message(1), message(2, caption="Evaluate this hoodie"), message(3))

    read = await media.read_message(
        album[0], AsyncMock(), db_user_id=1, db_chat_id=2, album_messages=album
    )

    assert read.text == "Evaluate this hoodie"
    assert read.upload_ids == (1, 2, 3)


async def test_album_size_checked_before_any_download(monkeypatch):
    download = AsyncMock()
    monkeypatch.setattr(media, "_download_to_buf", download)
    album = (
        message(1),
        message(
            2,
            document={
                "file_id": "large",
                "file_unique_id": "large",
                "file_size": 101,
            },
        ),
    )
    with pytest.raises(media.UploadTooLarge):
        await media.read_message(
            album[0],
            AsyncMock(),
            db_user_id=1,
            db_chat_id=2,
            album_messages=album,
            max_upload_bytes=100,
        )
    download.assert_not_called()


async def test_handler_passes_whole_album_once():
    turns = create_autospec(TgTurns, instance=True)
    album = (message(1), message(2))
    albums = create_autospec(AlbumCollector, instance=True)
    albums.collect.side_effect = [album, None]
    handler = TGHandlers(
        create_autospec(ChatSessionStore, instance=True),
        turns,
        create_autospec(ActiveTurns, instance=True),
        albums,
    )
    await handler.on_incoming(album[0])
    await handler.on_incoming(album[1])
    turns.handle.assert_awaited_once_with(album[0], album_messages=album)

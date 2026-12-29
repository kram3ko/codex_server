"""`LiveSpeech`: a reply spoken by paragraph while it streams, then made one file."""

import asyncio
import os
from unittest.mock import AsyncMock, create_autospec

import pytest
from redis.asyncio import from_url

from app.services.tts.base import AudioEncoding, SpeechSynthesisError
from app.services.tts.live import LiveSpeech, SpeechStream

TURN_ID = 5


class _Voice:
    """Speaks each part as its own text, so the samples show what was said."""

    sample_rate = 24_000
    max_part_bytes = 1500
    enabled = True

    def __init__(self, fails_on: str | None = None) -> None:
        self.spoken: list[str] = []
        self._fails_on = fails_on

    async def speak_part(self, text: str, language_code: str) -> bytes:
        self.spoken.append(text)
        if text == self._fails_on:
            raise SpeechSynthesisError("refused")
        return text.encode()

    async def synthesize(
        self, text: str, encoding: AudioEncoding, language_code: str | None = None
    ) -> bytes:
        raise AssertionError("live speech speaks part by part")


async def _encode(samples: bytes, sample_rate: int, encoding: AudioEncoding) -> bytes:
    return b"mp3:" + samples


def _live(voice: _Voice) -> tuple[LiveSpeech, SpeechStream]:
    stream = create_autospec(SpeechStream, instance=True)
    return LiveSpeech(voice, _encode, stream, TURN_ID), stream


async def test_finished_paragraphs_are_spoken_while_the_reply_streams():
    voice = _Voice()
    live, stream = _live(voice)

    live.feed("First paragraph.\n\nSecond ")
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    assert voice.spoken == ["First paragraph."]
    assert stream.publish.await_args_list[0].args == (TURN_ID, b"mp3:First paragraph.")


async def test_a_code_block_is_never_cut_open():
    voice = _Voice()
    live, _ = _live(voice)

    live.feed("Run this:\n\n```\nmake\n\nmake test\n")
    await asyncio.sleep(0)

    assert voice.spoken == ["Run this:"]


@pytest.mark.parametrize(
    "fenced",
    [
        "~~~\nmake\n\nmake test\n~~~",
        "````\nshow ```\n\nstill code\n````",
    ],
)
async def test_any_code_fence_holds_until_it_closes(fenced):
    voice = _Voice()
    live, _ = _live(voice)

    live.feed(f"Run this:\n\n{fenced[: fenced.index(chr(10) + chr(10)) + 2]}")
    live.feed(fenced[fenced.index(chr(10) + chr(10)) + 2 :])
    live.feed("\n\nDone.\n\n")
    await asyncio.sleep(0)

    assert voice.spoken[0] == "Run this:"
    assert all("still code" not in said and "make test" not in said for said in voice.spoken)


async def test_the_rest_is_spoken_at_the_end_and_the_samples_make_the_file():
    voice = _Voice()
    live, stream = _live(voice)
    live.feed("One.\n\nTwo")

    samples = await live.finish("One.\n\nTwo and three.")

    assert samples == b"One.Two and three."
    assert [call.args[1] for call in stream.publish.await_args_list] == [
        b"mp3:One.",
        b"mp3:Two and three.",
    ]
    stream.end.assert_awaited_once_with(TURN_ID)


async def test_a_final_text_unlike_the_stream_is_spoken_anew():
    live, stream = _live(_Voice())
    live.feed("Draft.\n\n")

    assert await live.finish("Rewritten answer.") is None
    stream.end.assert_awaited_once_with(TURN_ID)


async def test_a_failed_part_is_skipped_live_and_the_file_is_made_anew():
    voice = _Voice(fails_on="Bad.")
    live, stream = _live(voice)
    live.feed("Good.\n\n")
    live.feed("Bad.\n\n")

    assert await live.finish("Good.\n\nBad.\n\nGood again.") is None
    assert [call.args[1] for call in stream.publish.await_args_list] == [
        b"mp3:Good.",
        b"mp3:Good again.",
    ]


async def test_a_turn_without_a_reply_ends_the_speech():
    live, stream = _live(_Voice())
    live.feed("Partial.\n\n")

    await live.abort()

    stream.end.assert_awaited_once_with(TURN_ID)


async def test_a_handed_over_reply_is_not_cut_by_the_turn_ending():
    live, stream = _live(_Voice())
    live.hand_over()

    await live.abort()

    stream.end.assert_not_called()


@pytest.mark.integration
async def test_the_listener_hears_every_part_in_order_until_the_end(redis_client):
    del redis_client  # skips without Redis and clears it; speech needs a binary client
    binary = from_url(os.environ["TEST_REDIS_URL"])
    stream = SpeechStream(lambda: binary)
    try:
        await stream.publish(TURN_ID, b"one")
        await stream.publish(TURN_ID, b"two")
        await stream.end(TURN_ID)

        heard = [audio async for audio in stream.listen(TURN_ID, AsyncMock(return_value=False))]
    finally:
        await binary.aclose()

    assert heard == [b"one", b"two"]

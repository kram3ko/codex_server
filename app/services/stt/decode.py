"""Turns any recording into raw PCM for a realtime recogniser.

Telegram voice notes are OGG/Opus, browsers record WebM/Opus or MP4/AAC; the
recogniser takes only raw samples, so ffmpeg decodes them on the way and the
samples go out while the rest is still being decoded.
"""

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable

from app.services.stt.base import PCM_SAMPLE_RATE

_CHUNK_BYTES = 8192
_FFMPEG = (
    "ffmpeg", "-nostdin", "-loglevel", "error", "-i", "pipe:0",
    "-f", "s16le", "-ac", "1", "-ar", str(PCM_SAMPLE_RATE), "pipe:1",
)  # fmt: skip

type Decode = Callable[[bytes], AsyncIterator[bytes]]


class AudioDecodeError(Exception):
    pass


async def pcm_chunks(data: bytes) -> AsyncIterator[bytes]:
    process = await asyncio.create_subprocess_exec(
        *_FFMPEG,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    if process.stdin is None or process.stdout is None or process.stderr is None:
        raise AudioDecodeError("ffmpeg started without its pipes")
    feeder = asyncio.create_task(_feed(process.stdin, data))
    try:
        while chunk := await process.stdout.read(_CHUNK_BYTES):
            yield chunk
        await feeder
        problem = (await process.stderr.read()).decode(errors="replace").strip()
        if await process.wait() != 0:
            raise AudioDecodeError(problem or f"ffmpeg exited with {process.returncode}")
    finally:
        feeder.cancel()
        if process.returncode is None:
            process.kill()
            await process.wait()


async def _feed(stdin: asyncio.StreamWriter, data: bytes) -> None:
    # ffmpeg may stop reading early on a broken file; its exit code tells why.
    with contextlib.suppress(BrokenPipeError, ConnectionResetError):
        stdin.write(data)
        await stdin.drain()
        stdin.close()

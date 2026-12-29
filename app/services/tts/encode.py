"""Raw speech samples encoded once into the file a reply is played from."""

import asyncio

from app.services.tts.base import AudioEncoding, SpeechSynthesisError

# Speech needs far less than libopus's default rate; this is what voice notes use.
_CODEC: dict[AudioEncoding, tuple[str, ...]] = {
    AudioEncoding.OGG_OPUS: ("-c:a", "libopus", "-b:a", "32k", "-application", "voip", "-f", "ogg"),
    AudioEncoding.MP3: ("-c:a", "libmp3lame", "-f", "mp3"),
}


async def encode_pcm(pcm: bytes, sample_rate: int, encoding: AudioEncoding) -> bytes:
    """`pcm` is mono signed 16-bit little-endian at `sample_rate`."""
    process = await asyncio.create_subprocess_exec(
        "ffmpeg", "-nostdin", "-loglevel", "error",
        "-f", "s16le", "-ac", "1", "-ar", str(sample_rate), "-i", "pipe:0",
        *_CODEC[encoding], "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    audio, problem = await process.communicate(pcm)
    if process.returncode != 0:
        detail = problem.decode(errors="replace").strip()
        raise SpeechSynthesisError(detail or f"ffmpeg exited with {process.returncode}")
    return audio

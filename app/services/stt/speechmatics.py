"""Speechmatics batch v2 STT backend, over its REST API."""

import asyncio
from enum import StrEnum
from typing import BinaryIO

import httpx2
import orjson
import structlog
from pydantic import BaseModel, ValidationError

from app.config import settings
from app.services.http.default import http_client
from app.services.stt.base import AudioTranscriptionError
from app.utils.loop_scoped import LoopScoped

log = structlog.get_logger(__name__)

_API_URL = "https://asr.api.speechmatics.com/v2"
_UPLOAD_TIMEOUT_SECONDS = 120.0
# The service works out the container itself; the part only has to be a file.
_AUDIO_CONTENT_TYPE = "application/octet-stream"
_TRANSCRIPT_FORMAT = "txt"
_MAX_FAILED_POLLS = 3
# A recording with nothing said in it is rejected with one of these; to us that
# is an empty transcript, not a failure.
_NO_SPEECH_MARKERS = ("no speech", "language identification")


class _JobStatus(StrEnum):
    CREATED = "created"
    RUNNING = "running"
    DONE = "done"
    REJECTED = "rejected"
    DELETED = "deleted"


_ACTIVE = frozenset({_JobStatus.CREATED, _JobStatus.RUNNING})


class _Submitted(BaseModel):
    id: str


class _JobError(BaseModel):
    message: str


class _Job(BaseModel):
    status: _JobStatus
    errors: list[_JobError] = []


class _JobReply(BaseModel):
    job: _Job


class _JobFailed(Exception):
    pass


class SpeechmaticsSTT:
    def __init__(self, http: LoopScoped[httpx2.AsyncClient] = http_client) -> None:
        self._http = http
        self._api_key = settings.SPEECHMATICS_API_KEY.strip()
        self._language = settings.SPEECHMATICS_LANGUAGE.strip() or "auto"
        self._operating_point = settings.SPEECHMATICS_OPERATING_POINT.strip() or "enhanced"

    @property
    def enabled(self) -> bool:
        return bool(self._api_key)

    async def transcribe(self, audio: BinaryIO, filename: str) -> str:
        """Returns transcript text; empty on silence/no-speech (not an error).

        The transcript is asked for as plain text: the JSON one carries speaker
        labels (UU for an unidentified speaker) even with diarization off.
        """
        if not self.enabled:
            return ""

        audio.seek(0)
        try:
            job_id = await self._submit(audio.read(), filename)
            async with asyncio.timeout(settings.STT_TIMEOUT_SECONDS):
                await self._wait(job_id)
            text = await self._transcript(job_id)
        except _JobFailed as exc:
            if _is_no_speech(str(exc)):
                log.info("speechmatics_no_speech", reason=str(exc)[:120])
                return ""
            raise AudioTranscriptionError(f"Speechmatics job failed: {exc}") from exc
        except (httpx2.HTTPError, ValidationError, TimeoutError) as exc:
            raise AudioTranscriptionError(f"Speechmatics transcription failed: {exc}") from exc

        clean = text.strip()
        log.info(
            "speechmatics_transcribed",
            length=len(clean),
            language=self._language,
            empty=not clean,
        )
        return clean

    @property
    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_key}"}

    async def _submit(self, data: bytes, filename: str) -> str:
        config = {
            "type": "transcription",
            "transcription_config": {
                "language": self._language,
                "model": self._operating_point,
            },
        }
        response = await self._http.current().post(
            f"{_API_URL}/jobs",
            headers=self._headers,
            data={"config": orjson.dumps(config).decode()},
            files={"data_file": (filename, data, _AUDIO_CONTENT_TYPE)},
            timeout=_UPLOAD_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        return _Submitted.model_validate_json(response.content).id

    async def _wait(self, job_id: str) -> None:
        """A status that could not be read is asked for again: the job runs on
        whether or not one poll got through."""
        failed_polls = 0
        while True:
            try:
                job = await self._job(job_id)
            except httpx2.TransportError:
                failed_polls += 1
                if failed_polls > _MAX_FAILED_POLLS:
                    raise
            else:
                failed_polls = 0
                if job.status is _JobStatus.DONE:
                    return
                if job.status not in _ACTIVE:
                    reasons = "; ".join(error.message for error in job.errors)
                    raise _JobFailed(reasons or f"job {job.status}")
            await asyncio.sleep(settings.STT_POLL_INTERVAL_SECONDS)

    async def _job(self, job_id: str) -> _Job:
        response = await self._http.current().get(
            f"{_API_URL}/jobs/{job_id}", headers=self._headers
        )
        response.raise_for_status()
        return _JobReply.model_validate_json(response.content).job

    async def _transcript(self, job_id: str) -> str:
        response = await self._http.current().get(
            f"{_API_URL}/jobs/{job_id}/transcript",
            headers=self._headers,
            params={"format": _TRANSCRIPT_FORMAT},
        )
        response.raise_for_status()
        return response.text


def _is_no_speech(msg: str) -> bool:
    low = msg.lower()
    return any(marker in low for marker in _NO_SPEECH_MARKERS)

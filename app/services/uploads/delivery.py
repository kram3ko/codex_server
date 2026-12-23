import hashlib
import mimetypes
import secrets
from pathlib import Path

from botocore.exceptions import ClientError
from pydantic import BaseModel, ConfigDict

from app.config import settings
from app.db.base import SessionLocal
from app.models import Upload, User
from app.services.cache.default import cache
from app.services.runtime_settings.default import runtime_settings_service
from app.services.runtime_settings.schemas import user_kind
from app.services.storage.default import storage_service
from app.services.turns.default import turn_service
from app.services.uploads.default import upload_service
from app.services.uploads.service import key_from_s3_path

_TRANSFER_TTL = 300
_FORMATS = frozenset(
    [
        ".pdf",
        ".docx",
        ".xlsx",
        ".pptx",
        ".odt",
        ".ods",
        ".csv",
        ".txt",
        ".md",
        ".json",
        ".zip",
        ".mp4",
        ".mov",
        ".webm",
        ".mp3",
        ".wav",
        ".ogg",
        ".m4a",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".gif",
    ]
)


class FileRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: int
    chat_id: int
    upload_id: int

    async def resolve(self) -> Upload | None:
        async with SessionLocal() as db:
            return await upload_service.chat_file(
                db, self.upload_id, user_id=self.user_id, chat_id=self.chat_id
            )


class Transfer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: int
    chat_id: int
    turn_id: int
    filename: str
    mime: str
    limit: int


def _key(purpose: str, token: str) -> str:
    return f"files:{purpose}:{hashlib.sha256(token.encode()).hexdigest()}"


async def begin_transfer(user_id: int, chat_id: int, filename: str) -> str:
    path = Path(filename)
    if (
        path.name != filename
        or len(filename.encode()) > 240
        or not filename.isprintable()
        or "\\" in filename
        or path.suffix.lower() not in _FORMATS
    ):
        raise ValueError("Expected a supported filename without directories")
    async with SessionLocal() as db:
        turn = await turn_service.get_active_for_chat(db, chat_id)
        user = await db.get(User, user_id)
        if not user or not turn or turn.user_id != user_id:
            raise ValueError("No active turn for this chat")
    limit = settings.FILE_TRANSFER_MAX_BYTES
    cap = (await runtime_settings_service.get()).max_upload_bytes(user_kind(user))
    ticket = Transfer(
        user_id=user_id,
        chat_id=chat_id,
        turn_id=turn.id,
        filename=filename,
        mime=mimetypes.guess_type(filename)[0] or "application/octet-stream",
        limit=min(limit, cap or limit),
    )
    token = secrets.token_urlsafe(32)
    await cache.current().set(_key("put", token), ticket.model_dump_json(), ex=_TRANSFER_TTL)
    return token


async def take_transfer(token: str) -> Transfer | None:
    raw = await cache.current().getdel(_key("put", token))
    return Transfer.model_validate_json(raw) if raw else None


async def available_key(upload: Upload) -> str | None:
    key = key_from_s3_path(upload.s3_path)
    if not key:
        return None
    try:
        return key if await storage_service.size(key) == upload.size else None
    except ClientError as exc:
        if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 404:
            return None
        raise


async def share(ref: FileRef) -> str:
    origin = settings.FILE_LINK_ORIGIN.rstrip("/")
    if not origin.startswith("https://"):
        raise ValueError("HTTPS file links are not configured")
    upload = await ref.resolve()
    if not upload or not await available_key(upload):
        raise ValueError("File unavailable in this chat")
    token = secrets.token_urlsafe(32)
    await cache.current().set(
        _key("get", token), ref.model_dump_json(), ex=settings.FILE_LINK_TTL_SECONDS
    )
    return f"{origin}/files/{token}"


async def shared_file(token: str) -> Upload | None:
    raw = await cache.current().get(_key("get", token))
    return await FileRef.model_validate_json(raw).resolve() if raw else None

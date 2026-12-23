"""Persist attachments + user-uploaded files into S3 + uploads table.

Two entry points:
- `persist_attachments` — sidecar tools (image_generation тощо) пишуть PNG'и
  у `~/.codex/generated_images/` і шлють шлях у `Attachment`. Ми копіюємо
  файл у S3 і записуємо `uploads` row.
- `persist_chunks` — web/TG client streams bytes (drag-drop, document) →
  buffer у tempfile → upload у S3 → `uploads` row.

Remote URLs (http/https) пропускаються — вони не наш hosting.
"""

import asyncio
import mimetypes
import tempfile
import uuid
from collections.abc import AsyncIterator, Iterable
from pathlib import Path
from typing import BinaryIO

import structlog
from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Upload
from app.services.codex.events import Attachment
from app.services.storage.default import storage_service
from app.utils.paths import resolve_trusted_local_path

log = structlog.get_logger(__name__)

_S3_PREFIX = "s3://"
_DEFAULT_PRESIGNED_TTL_S = 3600


class UploadService:
    async def persist_attachments(
        self,
        session: AsyncSession,
        *,
        chat_id: int,
        user_id: int,
        attachments: Iterable[Attachment],
    ) -> list[int]:
        """Upload each trusted-local attachment to S3, return new upload ids."""
        upload_ids: list[int] = []
        for path in self._unique_local_paths(attachments):
            try:
                upload = await self._persist_local_file(
                    session,
                    chat_id=chat_id,
                    user_id=user_id,
                    source=path,
                )
            except (OSError, SQLAlchemyError, BotoCoreError, ClientError) as exc:
                log.warning(
                    "uploads_persist_failed",
                    chat_id=chat_id,
                    path=str(path),
                    error=str(exc),
                )
                continue
            upload_ids.append(upload.id)
        return upload_ids

    async def persist_chunks(
        self,
        session: AsyncSession,
        *,
        user_id: int,
        chat_id: int | None,
        filename: str,
        mime: str,
        chunks: AsyncIterator[bytes],
    ) -> Upload:
        """Buffer bytes у tempfile до EOF, потім upload у S3 і записати row.

        `tmp.write` синхронний — для великих документів (10MB+) обертаємо
        у `to_thread`, інакше блокуємо event loop і всі інші turn'и простоюють.
        """
        with tempfile.NamedTemporaryFile(suffix=Path(filename).suffix) as tmp:
            async for chunk in chunks:
                if chunk:
                    await asyncio.to_thread(tmp.write, chunk)
            await asyncio.to_thread(tmp.flush)
            return await self._persist_local_file(
                session,
                chat_id=chat_id,
                user_id=user_id,
                source=Path(tmp.name),
                filename=filename,
                mime=mime,
            )

    async def chat_file(
        self, db: AsyncSession, upload_id: int, *, user_id: int, chat_id: int
    ) -> Upload | None:
        upload = await self.get(db, upload_id, user_id=user_id)
        return upload if upload and upload.chat_id == chat_id else None

    async def attachment_meta(
        self, db: AsyncSession, *, user_id: int, chat_id: int, attachments: Iterable[Attachment]
    ) -> dict[str, list[int]]:
        items = list(attachments)
        images = await self.persist_attachments(
            db, chat_id=chat_id, user_id=user_id, attachments=items
        )
        files: list[int] = []
        for item in items:
            if item.upload_id is None or item.upload_id in files:
                continue
            if await self.chat_file(db, item.upload_id, user_id=user_id, chat_id=chat_id):
                files.append(item.upload_id)
        return {k: v for k, v in (("upload_ids", images), ("file_upload_ids", files)) if v}

    async def get(
        self,
        session: AsyncSession,
        upload_id: int,
        *,
        user_id: int,
    ) -> Upload | None:
        stmt = select(Upload).where(Upload.id == upload_id, Upload.user_id == user_id)
        return await session.scalar(stmt)

    async def list(
        self,
        session: AsyncSession,
        *,
        user_id: int,
        chat_id: int | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Upload]:
        stmt = (
            select(Upload)
            .where(Upload.user_id == user_id)
            .order_by(Upload.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        if chat_id is not None:
            stmt = stmt.where(Upload.chat_id == chat_id)
        rows = await session.execute(stmt)
        return list(rows.scalars())

    async def delete(
        self,
        session: AsyncSession,
        upload_id: int,
        *,
        user_id: int,
    ) -> bool:
        upload = await self.get(session, upload_id, user_id=user_id)
        if upload is None:
            return False
        key = key_from_s3_path(upload.s3_path)
        if key is not None:
            try:
                await storage_service.delete(key)
            except (OSError, BotoCoreError, ClientError) as exc:
                log.warning("uploads_s3_delete_failed", key=key, error=str(exc))
        await session.delete(upload)
        return True

    async def presigned_for_upload(
        self,
        upload: Upload,
        *,
        ttl_s: int = _DEFAULT_PRESIGNED_TTL_S,
        public: bool = True,
    ) -> str:
        key = key_from_s3_path(upload.s3_path)
        if key is None:
            raise ValueError(f"upload {upload.id} has non-S3 path: {upload.s3_path!r}")
        return await storage_service.presigned_url(key, expires_s=ttl_s, public=public)

    async def download_to_stream(self, upload: Upload, dest: BinaryIO) -> None:
        key = key_from_s3_path(upload.s3_path)
        if key is None:
            raise ValueError(f"upload {upload.id} has non-S3 path: {upload.s3_path!r}")
        dest.write(await storage_service.download_bytes(key))

    @staticmethod
    async def _persist_local_file(
        session: AsyncSession,
        *,
        chat_id: int | None,
        user_id: int,
        source: Path,
        filename: str | None = None,
        mime: str | None = None,
    ) -> Upload:
        size = source.stat().st_size
        resolved_filename = filename or source.name
        resolved_mime = (
            mime or mimetypes.guess_type(resolved_filename)[0] or "application/octet-stream"
        )
        chat_segment = str(chat_id) if chat_id is not None else f"users/{user_id}"
        key = f"chats/{chat_segment}/uploads/{uuid.uuid4().hex}{Path(resolved_filename).suffix}"
        s3_path = await storage_service.upload_file(key, source, resolved_mime)

        upload = Upload(
            user_id=user_id,
            chat_id=chat_id,
            filename=resolved_filename,
            mime=resolved_mime,
            size=size,
            s3_path=s3_path,
        )
        session.add(upload)
        await session.flush()
        log.info(
            "uploads_persisted",
            user_id=user_id,
            chat_id=chat_id,
            upload_id=upload.id,
            key=key,
            size=size,
        )
        return upload

    @staticmethod
    def _unique_local_paths(attachments: Iterable[Attachment]) -> list[Path]:
        seen: set[Path] = set()
        out: list[Path] = []
        for attachment in attachments:
            if attachment.upload_id is not None:
                continue
            path = resolve_trusted_local_path(attachment.source)
            if path is None or path in seen:
                continue
            seen.add(path)
            out.append(path)
        return out


def key_from_s3_path(path: str) -> str | None:
    """`s3://bucket/some/key` → `some/key`. Non-S3 paths повертають None."""
    if not path.startswith(_S3_PREFIX):
        return None
    rest = path[len(_S3_PREFIX) :]
    parts = rest.split("/", 1)
    return parts[1] if len(parts) == 2 else None

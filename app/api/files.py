from collections.abc import AsyncIterator
from urllib.parse import quote

from fastapi import APIRouter, Header, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from app.db.base import SessionLocal
from app.services.storage.default import storage_service
from app.services.turns.default import turn_service
from app.services.uploads.default import upload_service
from app.services.uploads.delivery import available_key, shared_file, take_transfer

router = APIRouter(include_in_schema=False)


async def _bounded_body(request: Request, limit: int) -> AsyncIterator[bytes]:
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise HTTPException(413, "File too large")
        yield chunk
    if not size:
        raise HTTPException(400, "Empty file")


@router.put("/internal/file-transfer")
async def receive_file(
    request: Request, x_file_ticket: str = Header(max_length=64)
) -> dict[str, int]:
    ticket = await take_transfer(x_file_ticket)
    if not ticket:
        raise HTTPException(403, "Invalid or expired ticket")
    async with SessionLocal() as db:
        turn = await turn_service.get_active_for_chat(db, ticket.chat_id)
        if not turn or turn.id != ticket.turn_id or turn.user_id != ticket.user_id:
            raise HTTPException(403, "Turn no longer active")
        upload = await upload_service.persist_chunks(
            db,
            user_id=ticket.user_id,
            chat_id=ticket.chat_id,
            filename=ticket.filename,
            mime=ticket.mime,
            chunks=_bounded_body(request, ticket.limit),
        )
        await db.commit()
        return {"upload_id": upload.id}


@router.api_route("/files/{token}", methods=["GET", "HEAD"])
async def download_file(token: str, request: Request) -> Response:
    upload = await shared_file(token) if len(token) == 43 else None
    if not upload or not (key := await available_key(upload)):
        raise HTTPException(404, "File unavailable or link expired")
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(upload.filename, safe='')}",
        "Content-Length": str(upload.size),
        "Cache-Control": "private, no-store",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
    }
    if request.method == "HEAD":
        return Response(headers=headers, media_type="application/octet-stream")
    return StreamingResponse(
        storage_service.stream(key), headers=headers, media_type="application/octet-stream"
    )

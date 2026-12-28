"""Images the agent generated, shown in the chat while the turn still streams."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse

from app.api.session import signed_in_user
from app.models import User
from app.services.generated_images.default import generated_images
from app.services.generated_images.service import SIGNATURE_PARAM

router = APIRouter(include_in_schema=False)


@router.get("/api/generated/{name:path}")
async def generated_image(
    name: str,
    user: Annotated[User, Depends(signed_in_user)],
    signature: Annotated[str, Query(alias=SIGNATURE_PARAM)] = "",
) -> FileResponse:
    path = await generated_images.open(name, user.id, signature)
    if path is None:
        raise HTTPException(404, "Image not found")
    return FileResponse(
        path, headers={"Cache-Control": "private", "X-Content-Type-Options": "nosniff"}
    )

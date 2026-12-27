"""Images the agent generated, shown in the chat while the turn still streams."""

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from app.api.session import signed_in_user
from app.utils.paths import GENERATED_IMAGES_DIR

# The folder also collects browser logs and page snapshots; only pictures leave it.
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})

router = APIRouter(include_in_schema=False, dependencies=[Depends(signed_in_user)])


@router.get("/api/generated/{name:path}")
async def generated_image(name: str) -> FileResponse:
    root = GENERATED_IMAGES_DIR.resolve()
    path = Path(root, name).resolve()
    if (
        not path.is_relative_to(root)
        or path.suffix.lower() not in _IMAGE_SUFFIXES
        or not path.is_file()
    ):
        raise HTTPException(404, "Image not found")
    return FileResponse(
        path, headers={"Cache-Control": "private", "X-Content-Type-Options": "nosniff"}
    )

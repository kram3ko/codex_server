"""The generated-image route: a picture opens only through a link made for the signed-in user."""

from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI, HTTPException

from app.api import generated
from app.api.session import signed_in_user
from app.models import User
from app.services.generated_images.service import GeneratedImages

OWNER = 1
STRANGER = 2
SECRET = "s" * 32


@pytest.fixture
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "generated"
    (folder / "thread").mkdir(parents=True)
    (folder / "thread" / "cat.png").write_bytes(b"picture")
    (folder / "page.yml").write_text("snapshot")
    (tmp_path / "secret.png").write_bytes(b"outside")
    return folder


@pytest.fixture
def images(root: Path, monkeypatch: pytest.MonkeyPatch) -> GeneratedImages:
    service = GeneratedImages(root, lambda: SECRET)
    monkeypatch.setattr(generated, "generated_images", service)
    return service


def _client(user_id: int | None) -> httpx2.AsyncClient:
    async def session() -> User:
        if user_id is None:
            raise HTTPException(401, "Sign in required")
        return User(id=user_id, email="owner@example.test")

    app = FastAPI()
    app.include_router(generated.router)
    app.dependency_overrides[signed_in_user] = session
    return httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://test")


def _link(images: GeneratedImages, root: Path, name: str) -> str:
    link = images.link(f"{root}/{name}", OWNER)
    assert link is not None
    return link


async def test_the_user_the_picture_was_shown_to_gets_it(
    images: GeneratedImages, root: Path
) -> None:
    response = await _client(OWNER).get(_link(images, root, "thread/cat.png"))

    assert response.status_code == 200
    assert response.content == b"picture"
    assert response.headers["content-type"] == "image/png"


async def test_another_user_with_the_same_link_gets_nothing(
    images: GeneratedImages, root: Path
) -> None:
    response = await _client(STRANGER).get(_link(images, root, "thread/cat.png"))

    assert response.status_code == 404


@pytest.mark.usefixtures("images")
async def test_a_path_without_its_signature_is_not_served() -> None:
    response = await _client(OWNER).get("/api/generated/thread/cat.png")

    assert response.status_code == 404


async def test_without_a_session_the_picture_is_not_served(
    images: GeneratedImages, root: Path
) -> None:
    response = await _client(None).get(_link(images, root, "thread/cat.png"))

    assert response.status_code == 401


@pytest.mark.parametrize("name", ["page.yml", "../secret.png", "thread"])
async def test_only_pictures_inside_the_folder_are_served(
    images: GeneratedImages, root: Path, name: str
) -> None:
    response = await _client(OWNER).get(_link(images, root, name))

    assert response.status_code == 404


def test_paths_outside_the_folder_get_no_link(images: GeneratedImages) -> None:
    assert images.link("/home/codex/workspace/cat.png", OWNER) is None

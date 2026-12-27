from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI, HTTPException

from app.api import generated
from app.api.session import signed_in_user
from app.models import User


@pytest.fixture
def images(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "generated"
    (root / "thread").mkdir(parents=True)
    (root / "thread" / "cat.png").write_bytes(b"picture")
    (root / "page.yml").write_text("snapshot")
    (tmp_path / "secret.png").write_bytes(b"outside")
    monkeypatch.setattr(generated, "GENERATED_IMAGES_DIR", root)
    return root


def _client(signed_in: bool) -> httpx2.AsyncClient:
    async def session() -> User:
        if not signed_in:
            raise HTTPException(401, "Sign in required")
        return User(email="owner@example.test")

    app = FastAPI()
    app.include_router(generated.router)
    app.dependency_overrides[signed_in_user] = session
    return httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://test")


@pytest.mark.usefixtures("images")
async def test_a_signed_in_user_gets_the_picture() -> None:
    response = await _client(signed_in=True).get("/api/generated/thread/cat.png")

    assert response.status_code == 200
    assert response.content == b"picture"
    assert response.headers["content-type"] == "image/png"


@pytest.mark.usefixtures("images")
async def test_without_a_session_the_picture_is_not_served() -> None:
    response = await _client(signed_in=False).get("/api/generated/thread/cat.png")

    assert response.status_code == 401


@pytest.mark.usefixtures("images")
@pytest.mark.parametrize("name", ["page.yml", "../secret.png", "%2e%2e/secret.png", "thread"])
async def test_only_pictures_inside_the_folder_are_served(name: str) -> None:
    response = await _client(signed_in=True).get(f"/api/generated/{name}")

    assert response.status_code == 404

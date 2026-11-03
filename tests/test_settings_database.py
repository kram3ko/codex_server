"""integrations — sealed secrets round-trip and unique name on a real Postgres."""

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import select

from app.models import Integration
from app.services.integrations.crypto import SecretCipher
from app.services.integrations.schemas import IntegrationInput, IntegrationKind
from app.services.integrations.service import IntegrationService

pytestmark = pytest.mark.integration


@pytest.fixture
async def database(database_sessions):
    async with database_sessions() as db:
        yield db


async def test_settings_create_edit_and_duplicate(database, tmp_path):
    key = tmp_path / "master.key"
    key.write_bytes(Fernet.generate_key())
    service = IntegrationService(SecretCipher(str(key)))
    data = IntegrationInput(
        name="example",
        kind=IntegrationKind.GITHUB,
        host="github.com",
        secret=SecretStr("example-token"),
    )
    row = await service.save(database, data, None)
    sealed = row.secret
    assert sealed != "example-token"
    assert service.cipher.unseal(sealed) == "example-token"
    edited = await service.save(
        database, data.model_copy(update={"secret": None, "username": "updated"}), row.id
    )
    assert edited.secret == sealed
    assert edited.username == "updated"
    with pytest.raises(ValueError, match="name"):
        await service.save(database, data, None)
    assert len(list(await database.scalars(select(Integration)))) == 1

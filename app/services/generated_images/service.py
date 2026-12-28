"""Signed links to the agent's generated images and the check that serves them.

The folder is shared by every chat, so a link carries a signature bound to
the user it was shown to; another account cannot open it even with the path.
"""

import asyncio
import hashlib
import hmac
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

URL_PREFIX = "/api/generated/"
SIGNATURE_PARAM = "sig"
# Keeps this key apart from every other use of the secret it comes from.
_KEY_LABEL = b"generated-images"
# The folder also collects browser logs and page snapshots; only pictures leave it.
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})


class GeneratedImages:
    def __init__(self, root: Path, secret: Callable[[], str]) -> None:
        self._root = root
        self._secret = secret

    def link(self, path: str, user_id: int) -> str | None:
        """The web link for a file in the folder; None for any other path."""
        prefix = f"{self._root}/"
        if not path.startswith(prefix):
            return None
        name = path[len(prefix) :]
        return f"{URL_PREFIX}{quote(name)}?{SIGNATURE_PARAM}={self._sign(name, user_id)}"

    async def open(self, name: str, user_id: int, signature: str) -> Path | None:
        """The file behind a link, when the link was made for this user."""
        if not hmac.compare_digest(signature, self._sign(name, user_id)):
            return None
        return await asyncio.to_thread(self._image_file, name)

    def _image_file(self, name: str) -> Path | None:
        root = self._root.resolve()
        path = Path(root, name).resolve()
        if (
            not path.is_relative_to(root)
            or path.suffix.lower() not in _IMAGE_SUFFIXES
            or not path.is_file()
        ):
            return None
        return path

    def _sign(self, name: str, user_id: int) -> str:
        key = hmac.new(self._secret().encode(), _KEY_LABEL, hashlib.sha256).digest()
        return hmac.new(key, f"{user_id}:{name}".encode(), hashlib.sha256).hexdigest()

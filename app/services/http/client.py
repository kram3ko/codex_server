"""The outbound HTTP client, built one way for every caller."""

import ssl
from collections.abc import Mapping
from functools import cache

import certifi
import httpx2

CONNECT_TIMEOUT_SECONDS = 5.0
REQUEST_TIMEOUT_SECONDS = 10.0


@cache
def _trusted() -> ssl.SSLContext:
    # certifi's bundle, named outright: left to itself the client trusts the
    # system store, and then what is trusted depends on what the image ships.
    return ssl.create_default_context(cafile=certifi.where())


def build_http_client(
    base_url: str = "",
    headers: Mapping[str, str] | None = None,
    timeout_seconds: float = REQUEST_TIMEOUT_SECONDS,
) -> httpx2.AsyncClient:
    """A host that does not take a connection is not waited for as long as a slow answer."""
    return httpx2.AsyncClient(
        base_url=base_url,
        headers=headers,
        timeout=httpx2.Timeout(timeout_seconds, connect=CONNECT_TIMEOUT_SECONDS),
        follow_redirects=False,
        verify=_trusted(),
    )

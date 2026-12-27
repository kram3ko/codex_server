"""The shared outbound client, one per event loop: it keeps the connection pool
and the finished TLS handshakes, and a connection belongs to the loop that opened it."""

from app.services.http.client import build_http_client
from app.utils.loop_scoped import LoopScoped

http_client = LoopScoped(build_http_client)

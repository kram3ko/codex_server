"""FastMCP server + ASGI app. Side-effect import тул ДО build — інакше
FastMCP не побачить @tools.tool на момент створення routes."""

from starlette.types import Receive, Scope, Send

from app.mcp.core import build_mcp_http_app
from app.mcp.tools import *
from app.utils.loop_scoped import LoopScoped

# Every HTTP worker runs the lifespan on a loop of its own, and neither the
# server nor its session manager can be started on two — so each loop gets its own.
mcp_http_app = LoopScoped(build_mcp_http_app)


async def mcp_endpoint(scope: Scope, receive: Receive, send: Send) -> None:
    await mcp_http_app.current()(scope, receive, send)


__all__ = ["mcp_endpoint", "mcp_http_app"]

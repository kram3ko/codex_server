import asyncio
import json

import websockets

from app.services.codex.transport import AppServerClient


async def test_close_ends_the_connection_to_the_app_server() -> None:
    closed = asyncio.Event()

    async def app_server(connection: websockets.ServerConnection) -> None:
        try:
            async for raw in connection:
                request = json.loads(raw)
                await connection.send(
                    json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": {}})
                )
        finally:
            closed.set()

    async with websockets.serve(app_server, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        client = AppServerClient(url=f"ws://127.0.0.1:{port}")
        await client.connect()
        await client.request("initialize")

        await client.close()

        async with asyncio.timeout(2):
            await closed.wait()

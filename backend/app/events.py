"""Live sync. Open clients hold a WebSocket; after any change we tell them "something changed".

The message carries no data. Clients react by re-fetching what they are showing through the normal
API, so a missed or late message can never make the screen wrong. Polling covers clients whose
socket is down.
"""
import asyncio
import json

from fastapi import WebSocket


class LiveSync:
    def __init__(self) -> None:
        self.clients: dict[WebSocket, int] = {}       # socket -> user id

    def add(self, socket: WebSocket, user_id: int) -> None:
        self.clients[socket] = user_id

    def remove(self, socket: WebSocket) -> None:
        self.clients.pop(socket, None)

    async def broadcast(self, reason: str) -> None:
        message = json.dumps({"type": "changed", "reason": reason})

        async def send(socket: WebSocket) -> None:
            try:
                await asyncio.wait_for(socket.send_text(message), timeout=3)
            except Exception:
                self.remove(socket)                    # dead socket: forget it, the client will reconnect

        await asyncio.gather(*(send(s) for s in list(self.clients)))


live = LiveSync()

"""Byte streams the hub holds to services on this machine, over the worker's one socket.

A browser that cannot reach this machine reaches the hub; the hub carries the connection here. A tunnel is one TCP
connection to a loopback port, driven by four requests, so HTTP and WebSockets pass whole and nothing here reads them:

  ``tunnel_open  {tunnel_id, port}``  connected, or the reason it is not
  ``tunnel_write {tunnel_id, data}``  taken once the service took it
  ``tunnel_read  {tunnel_id}``        ``{data}`` as soon as there is some (base64); empty when nothing came for a
                                      while, so the hub asks again; ``{data: "", closed: true}`` at the end
  ``tunnel_close {tunnel_id}``

The hub pulls: a slow browser is felt here as a read that is not asked for, and nothing piles up on the way.
"""

from __future__ import annotations

import asyncio
import base64
import time
from dataclasses import dataclass, field
from typing import Any

#: The most one answer carries.
READ_BYTES = 256 * 1024
#: How long a read waits for the service to say something. Well inside the hub's own wait for an answer (60 s).
READ_WAIT_SECONDS = 25.0
#: A tunnel nobody used for this long was left by a hub process that died.
ABANDONED_SECONDS = 300.0


@dataclass
class _Tunnel:
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter
    used_at: float = field(default_factory=time.monotonic)


class Tunnels:
    def __init__(self) -> None:
        self._open: dict[str, _Tunnel] = {}

    def handlers(self) -> dict[str, Any]:
        return {
            "tunnel_open": self.open,
            "tunnel_write": self.write,
            "tunnel_read": self.read,
            "tunnel_close": self.close,
        }

    async def open(self, body: dict[str, Any]) -> None:
        for tunnel_id, tunnel in list(self._open.items()):
            if time.monotonic() - tunnel.used_at > ABANDONED_SECONDS:
                self._drop(tunnel_id)
        stream = await asyncio.open_connection("127.0.0.1", int(body["port"]), limit=READ_BYTES)
        self._open[str(body["tunnel_id"])] = _Tunnel(*stream)

    async def write(self, body: dict[str, Any]) -> None:
        tunnel = self._named(body)
        tunnel.writer.write(base64.b64decode(body["data"]))
        await tunnel.writer.drain()

    async def read(self, body: dict[str, Any]) -> dict[str, Any]:
        tunnel = self._named(body)
        try:
            data = await asyncio.wait_for(tunnel.reader.read(READ_BYTES), READ_WAIT_SECONDS)
        except asyncio.TimeoutError:
            return {"data": ""}
        if not data:
            self._drop(str(body["tunnel_id"]))
            return {"data": "", "closed": True}
        return {"data": base64.b64encode(data).decode("ascii")}

    async def close(self, body: dict[str, Any]) -> None:
        self._drop(str(body["tunnel_id"]))

    def close_all(self) -> None:
        for tunnel_id in list(self._open):
            self._drop(tunnel_id)

    def _named(self, body: dict[str, Any]) -> _Tunnel:
        tunnel = self._open.get(str(body["tunnel_id"]))
        if tunnel is None:
            raise ConnectionError("the tunnel is closed")
        tunnel.used_at = time.monotonic()
        return tunnel

    def _drop(self, tunnel_id: str) -> None:
        tunnel = self._open.pop(tunnel_id, None)
        if tunnel is not None:
            tunnel.writer.close()

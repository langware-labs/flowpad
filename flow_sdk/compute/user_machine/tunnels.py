"""Byte streams the hub holds to the Flowpad it was given on this machine, over the worker's one socket.

A browser that cannot reach this machine reaches the hub; the hub carries the connection here. A tunnel is one TCP
connection to that service, driven by four requests, so HTTP and WebSockets pass whole and nothing here reads them:

  ``tunnel_open  {tunnel_id, port}``  connected, or the reason it is not (any other port is refused)
  ``tunnel_write {tunnel_id, data}``  taken once the service took it
  ``tunnel_read  {tunnel_id}``        ``{data}`` as soon as there is some (base64); empty when nothing came for a
                                      while, so the hub asks again; ``{data: "", closed: true}`` at the end
  ``tunnel_close {tunnel_id}``

The hub pulls: a slow browser is felt here as a read that is not asked for, and nothing piles up on the way.
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
from typing import Any

#: The most one answer carries.
READ_BYTES = 256 * 1024
#: How long a read waits for the service to say something. Well inside the hub's own wait for an answer (60 s).
READ_WAIT_SECONDS = 25.0
#: The most that are open at once: several hub processes at the most each of them opens here (128). A hub process that
#: died leaves its own behind, and one that is only quiet (a paused download) looks the same, so the one unused for
#: longest makes room and none is dropped for its age.
MAX_OPEN = 512


@dataclass
class _Tunnel:
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter


class Tunnels:
    """*port*: of the one service the hub may be connected to, the Flowpad it was given here; None: it was given none."""

    def __init__(self, port: int | None) -> None:
        self._port = port
        self._open: dict[str, _Tunnel] = {}  # the one unused for longest first
        self._opening: set[str] = set()

    def handlers(self) -> dict[str, Any]:
        return {
            "tunnel_open": self.open,
            "tunnel_write": self.write,
            "tunnel_read": self.read,
            "tunnel_close": self.close,
        }

    async def open(self, body: dict[str, Any]) -> None:
        if self._port is None or int(body["port"]) != self._port:
            raise PermissionError("this machine connects the hub to its own Flowpad and to nothing else")
        tunnel_id = str(body["tunnel_id"])
        self._opening.add(tunnel_id)
        try:
            tunnel = _Tunnel(*await asyncio.open_connection("127.0.0.1", self._port, limit=READ_BYTES))
            if tunnel_id not in self._opening:  # closed meanwhile: the hub stopped waiting for it
                tunnel.writer.transport.abort()
                return
        finally:
            self._opening.discard(tunnel_id)
        while len(self._open) >= MAX_OPEN:
            self._drop(next(iter(self._open)))
        self._open[tunnel_id] = tunnel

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
        tunnel_id = str(body["tunnel_id"])
        tunnel = self._open.pop(tunnel_id, None)
        if tunnel is None:
            raise ConnectionError("the tunnel is closed")
        self._open[tunnel_id] = tunnel  # the last one used
        return tunnel

    def _drop(self, tunnel_id: str) -> None:
        self._opening.discard(tunnel_id)
        tunnel = self._open.pop(tunnel_id, None)
        if tunnel is not None:
            tunnel.writer.transport.abort()  # ``close`` waits for a service that may never read what is left

"""``AccountCalendarDouble`` — the half of an ``EventDouble`` two calendar services share: a fake API behind a
loopback socket, whose events are the service's own dicts. A driver's ``Double`` adds what an event looks like there."""

from __future__ import annotations

import uuid
from typing import Any, ClassVar

from pydantic import SecretStr

from flow_sdk.sources.credentials import AuthShape, ResolvedSecrets
from flow_sdk.sources.testing.http import local_http_server


class AccountCalendarDouble:
    """``api`` is the fake: called with ``(path, headers)``, it has ``events``, ``page`` and ``break_at``
    (``(status, first event)``: the one listing that fails, and from where). ``config`` is what a source pointing at
    it is created with; ``secrets`` is the connection to plant."""

    provider: ClassVar[str]
    organizer: ClassVar[str]

    def __init__(self, api: Any, token: str):
        self.api = api
        self.config: dict = {}
        self.fields: dict = {}
        self.secrets = {"token": token}
        self._server: Any = None

    def __enter__(self) -> "AccountCalendarDouble":
        self._server = local_http_server(self.api)
        self.api.url = self._server.__enter__()
        self.config = {"base_url": self.api.url}
        return self

    def __exit__(self, *exc: Any) -> None:
        server, self._server = self._server, None
        if server is not None:
            server.__exit__(*exc)

    async def credentials(self, _row: Any) -> ResolvedSecrets:
        return ResolvedSecrets(shape=AuthShape.CONNECTOR, token=SecretStr(self.secrets["token"]))

    @staticmethod
    def new_id() -> str:
        return f"ev{uuid.uuid4().hex[:10]}"

    def keep(self, made: dict) -> dict:
        self.api.events.append(made)
        return {"external_id": made["id"]}

    def held(self, external_id: str) -> dict:
        return next(e for e in self.api.events if e["id"] == external_id)

    @property
    def page(self) -> int:
        return self.api.page

    @page.setter
    def page(self, size: int) -> None:
        self.api.page = size

    def fail_on_page(self, status: int, page: int) -> None:
        self.api.break_at = (status, page * self.page)


__all__ = ["AccountCalendarDouble"]

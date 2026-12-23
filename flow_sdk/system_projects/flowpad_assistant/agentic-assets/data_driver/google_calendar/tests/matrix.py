"""The ``google_calendar`` source's case in the data source matrix, and the ``Double`` it is built on: a Google
Calendar API over a loopback socket, seeded with meetings around now."""
from __future__ import annotations

from contextlib import contextmanager

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.ingest.testing import local_http_server

from .test_google_calendar_source import TOKEN, FakeCalendar, secrets, seed


class Double:
    """google_calendar as a test double: ``google`` is the calendar a test changes; ``config`` is what a source
    pointing at it is created with; ``secrets`` is the connection to plant."""

    provider = "google_calendar"

    def __init__(self, count: int = 4):
        self.google = FakeCalendar(seed(count))
        self.config: dict = {}
        self.secrets = {"token": TOKEN}
        self._server = None

    def __enter__(self) -> "Double":
        self._server = local_http_server(self.google)
        self.config = {"base_url": self._server.__enter__()}
        return self

    def __exit__(self, *exc):
        server, self._server = self._server, None
        if server is not None:
            server.__exit__(*exc)

    async def credentials(self, _row):
        return secrets()


@contextmanager
def case(monkeypatch, tmp_path):
    with Double() as double:
        monkeypatch.setattr(DataDriver.loaded("google_calendar"), "credentials_for", double.credentials)
        yield {"config": double.config, "min_items": 4, "double": double}

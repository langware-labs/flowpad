"""The ``outlook`` source's case in the data source matrix: a stateful Graph mailbox over a loopback
socket, read and sent to with a doubled Microsoft connection token."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.sources.testing.http import local_http_server

from .test_outlook_source import ME, _FakeGraph, _token, outlook


@contextmanager
def case(monkeypatch, tmp_path):
    monkeypatch.setattr(DataDriver.loaded("outlook"), "credentials_for", _token("graph-test-token"))
    graph = _FakeGraph()
    now = datetime.now(timezone.utc)
    for n, message in enumerate(graph.inbox):  # minutes old: inside the source's first window
        message["receivedDateTime"] = (now - timedelta(minutes=10 - n)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with local_http_server(graph) as base:
        monkeypatch.setattr(outlook, "GRAPH_API_BASE", base)
        yield {
            "config": {"address": ME},
            "min_items": 3,
            "send": {"to": "ada@x.test", "text": "matrix send", "subject": "Matrix"},
            "double": graph,
        }

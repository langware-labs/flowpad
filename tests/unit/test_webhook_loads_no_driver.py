"""Asking the webhook door about a driver must never be what runs a project's code.

# do not increase timeout without approval
"""

import json

import httpx
import pytest

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.server.webhook_listener import listener_app

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval

SOURCE = """
from pathlib import Path
from flow_sdk.sources.families import RecordSource

(Path(__file__).parent / "RAN").touch()


class Wiki(RecordSource):
    provider = "wiki-unasked"
"""


async def test_a_webhook_request_does_not_load_a_project_driver(tmp_path):
    folder = tmp_path / "agentic-assets" / "data_driver" / "wiki-unasked"
    folder.mkdir(parents=True)
    manifest = {"schema": 1, "name": "wiki-unasked", "title": "Wiki", "kind": "datasource.wiki_unasked", "ns": "acme"}
    (folder / "data_driver.json").write_text(json.dumps(manifest))
    (folder / "source.py").write_text(SOURCE)
    await DataDriver(name="wiki-unasked", asset_ref=str(folder / "data_driver.json")).save(notify=False)
    assert DataDriver.loaded("wiki-unasked") is None

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=listener_app()), base_url="http://hooks") as anyone:
        answer = await anyone.get("/api/v1/data_source/webhook/wiki-unasked")

    assert answer.status_code == 404
    assert not (folder / "RAN").exists(), "a request imported the project's source.py"

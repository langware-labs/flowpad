"""The backend serves ``/assets`` from the build that its ``index.html`` belongs to, a file in one piece."""
from pathlib import Path

import pytest

from flow_sdk.server import app as server_app
from flow_sdk.server.routes import ui as ui_routes

pytestmark = pytest.mark.timeout(5)  # do not increase timeout without approval


def test_a_checkouts_built_ui_serves_its_own_assets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dist = tmp_path / "ui" / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html></html>", encoding="utf-8")
    server_dir = tmp_path / "flow_sdk" / "server"
    (server_dir / "routes").mkdir(parents=True)
    monkeypatch.setattr(server_app, "__file__", str(server_dir / "app.py"))
    monkeypatch.setattr(ui_routes, "__file__", str(server_dir / "routes" / "ui.py"))

    index = next(path for path in ui_routes._get_index_candidates() if path.exists())

    assert index == dist / "index.html"
    assert server_app._get_assets_path() == index.parent / "assets"


async def test_a_large_built_file_is_sent_in_one_piece(tmp_path: Path) -> None:
    content = bytes(range(256)) * 20_000  # 5 MB, the size of the document editor's file
    (tmp_path / "docx-runtime.js").write_bytes(content)
    sent: list[dict] = []

    async def receive() -> dict:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict) -> None:
        sent.append(message)

    scope = {"type": "http", "method": "GET", "path": "/docx-runtime.js", "root_path": "", "headers": []}
    await server_app._BuiltAssets(directory=str(tmp_path))(scope, receive, send)

    assert sent[0]["status"] == 200
    assert [message["body"] for message in sent[1:]] == [content]

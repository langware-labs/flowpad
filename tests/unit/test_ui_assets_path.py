"""The backend serves ``/assets`` from the build that its ``index.html`` belongs to."""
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

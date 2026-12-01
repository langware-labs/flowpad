"""The browser setup page: it names a browser and marks its profile with the browser's id, and
``whoami`` reads that mark back so an agent knows which browser a tab is really in."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from flow_sdk import browsers
from flow_sdk.server.routes.browser_profiles import router

WORK = "chrome:Profile 2"


@pytest.fixture
def client(monkeypatch):
    names = {WORK: ""}
    monkeypatch.setattr(browsers, "get_browser", lambda b, *a: SimpleNamespace(id=b, name=names[b]) if b in names else None)

    def rename(browser, name):
        if not name.strip():
            raise ValueError("a browser needs a name")
        names[browser] = name.strip()

    monkeypatch.setattr(browsers, "rename_browser", rename)
    monkeypatch.setattr("flow_sdk.core.browser_drivers.name_of", lambda b: names.get(b, ""))
    app = FastAPI()
    app.include_router(router)
    return TestClient(app, base_url="http://127.0.0.1:6001")


def test_setup_marks_the_browser_and_whoami_reads_it_back(client):
    assert client.get("/api/v1/browser-setup/whoami").json()["data"] == {"browser_id": None, "name": None}, \
        "a browser never set up here is nobody: it must not inherit another's id"

    page = client.get("/api/v1/browser-setup", params={"browser": WORK})
    assert page.status_code == 200 and "Set up this browser" in page.text
    assert client.cookies.get("flowpad-browser-6001").strip('"') == WORK  # quoted: the id has a space
    cookie = page.headers["set-cookie"]
    for attr in ("Max-Age=34560000", "Path=/", "HttpOnly", "SameSite=lax"):
        assert attr in cookie, attr

    assert client.post("/api/v1/browser-setup/name", json={"browser": WORK, "name": " "}).status_code == 400
    assert client.post("/api/v1/browser-setup/name", json={"browser": WORK, "name": "Work"}).status_code == 200
    assert client.get("/api/v1/browser-setup/whoami").json()["data"] == {"browser_id": WORK, "name": "Work"}

    other = TestClient(client.app, base_url="http://127.0.0.1:6002")
    other.cookies.update({"flowpad-browser-6001": WORK})
    assert other.get("/api/v1/browser-setup/whoami").json()["data"]["browser_id"] is None, \
        "another instance on another port does not read this one's mark"


def test_an_unknown_browser_gets_no_mark(client):
    for value in ("chrome:Nope", "extension", ""):
        page = client.get("/api/v1/browser-setup", params={"browser": value})
        assert page.status_code == 404 and "set-cookie" not in page.headers, value
    assert client.post("/api/v1/browser-setup/name", json={"browser": "extension", "name": "x"}).status_code == 400


def test_verify_prints_the_expected_browser_and_the_whoami_page(monkeypatch):
    import json

    from typer.testing import CliRunner

    from flow_sdk.cli.commands import browser_cmd

    monkeypatch.setattr(browser_cmd, "discover_port", lambda: 6001)
    monkeypatch.setattr(browser_cmd, "_status", lambda process: {"effective_browser": WORK})
    result = CliRunner().invoke(browser_cmd.browser_app, ["verify"])
    assert result.exit_code == 0, result.output
    out = json.loads(result.output.strip().splitlines()[-1])
    assert out["expected"] == WORK
    assert out["whoami_url"].startswith("http://127.0.0.1:6001/auth/gate?next=http%3A%2F%2F127.0.0.1%3A6001%2Fapi%2Fv1%2Fbrowser-setup%2Fwhoami")


def test_setup_opens_the_page_inside_that_profile(monkeypatch):
    from flow_sdk.core import browser_drivers as bd
    from flow_sdk.core import browser_profiles as bp

    opened = []
    monkeypatch.setattr(bp, "open_in_profile", opened.append)
    bd.open_browser(WORK, "http://127.0.0.1:6001/x")
    assert [(r.browser, r.profile, r.url) for r in opened] == [("chrome", "Profile 2", "http://127.0.0.1:6001/x")]

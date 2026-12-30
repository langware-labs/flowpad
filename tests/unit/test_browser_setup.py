"""The browser setup page: it names a browser and marks its profile with the browser's id, and
``whoami`` reads that mark back so an agent knows which browser a tab is really in."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from flow_sdk import browsers
from flow_sdk.server.routes.browser_profiles import router

WORK = "chrome:Profile 2"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(browsers, "get_browser", lambda b, *a: SimpleNamespace(id=b, name="Work") if b == WORK else None)
    monkeypatch.setattr("flow_sdk.server.routes.browser_profiles.name_of", lambda b: "Work" if b == WORK else "")
    app = FastAPI()
    app.include_router(router)
    return TestClient(app, base_url="http://127.0.0.1:6001")


def test_setup_marks_the_browser_and_whoami_reads_it_back(client):
    assert client.get("/api/v1/browser-setup/whoami").json()["data"] == {"browser_id": None, "name": None}, \
        "a browser never set up here is nobody: it must not inherit another's id"

    page = client.get("/api/v1/browser-setup", params={"browser": WORK})
    assert page.status_code == 200 and "/sdk/flowpad-sdk.js" in page.text, "the page is the plain SDK page"
    assert client.cookies.get("flowpad-browser-6001").strip('"') == WORK  # quoted: the id has a space
    for attr in ("Max-Age=34560000", "Path=/", "HttpOnly", "SameSite=lax"):
        assert attr in page.headers["set-cookie"], attr
    mine = client.get("/api/v1/browser-setup/whoami")
    assert mine.json()["data"] == {"browser_id": WORK, "name": "Work"}
    assert mine.headers["vary"] == "Cookie", "or two browsers asking at once share one answer (SharedReadMiddleware)"

    other = TestClient(client.app, base_url="http://127.0.0.1:6002")
    other.cookies.update({"flowpad-browser-6001": WORK})
    assert other.get("/api/v1/browser-setup/whoami").json()["data"]["browser_id"] is None, \
        "another instance on another port does not read this one's mark"


def test_a_session_asking_whoami_has_its_browser_checked_and_recorded(client, monkeypatch):
    """The page compares the tab's browser with the session's and records it: a match is the proof
    that makes its row connected; another profile, or one never set up, is reported on that row."""
    from flow_sdk.builtin.agentic_process import browser_choice as bc
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
    from flow_sdk.core import browser_drivers as bd

    saves, reported = [], []

    class Session(SimpleNamespace):
        async def save(self):
            saves.append(dict(self.context_data))

    session = Session(context_data={"browser": WORK})

    async def by_id(cls, process_id):
        return session if process_id == "s-1" else None

    async def launch(process):
        return bc.BrowserLaunch(browser=WORK, kind="extension")

    monkeypatch.setattr(AgenticProcess, "get_by_id", classmethod(by_id))
    monkeypatch.setattr(bc, "resolve_for", launch)
    monkeypatch.setattr(bd, "report_error", lambda browser, message, checked=False: reported.append((browser, message)))
    ask = lambda c, process="s-1": c.get("/api/v1/browser-setup/whoami", params={"process": process}).json()["data"]  # noqa: E731

    never = ask(client)
    assert (never["browser_id"], never["expected"], never["match"]) == (None, WORK, False)
    assert reported == [(WORK, "WRONG_PROFILE: the session's tab is in a browser that was never set up here")] and not saves

    client.cookies.update({"flowpad-browser-6001": "chrome:Default"})
    assert ask(client)["match"] is False and "chrome:Default" in reported[-1][1], "another profile than the session's"

    client.cookies.update({"flowpad-browser-6001": WORK})
    assert ask(client, "agentic_process-s-1")["match"] is True
    assert reported[2:] == [(WORK, "")], "proven: the failure reported before is over"
    assert saves[-1]["browser_verified"]["browser"] == WORK and saves[-1]["browser_verified"]["at"]

    client.cookies.update({"flowpad-browser-6001": "chrome:Default"})
    assert ask(client)["match"] is False and "browser_verified" not in saves[-1], "a later mismatch takes the proof back"
    assert ask(client, "no-such")  == {"browser_id": "chrome:Default", "name": "", "expected": "", "match": False}


def test_an_unknown_browser_gets_no_mark(client):
    for value in ("chrome:Nope", "extension", ""):
        page = client.get("/api/v1/browser-setup", params={"browser": value})
        assert page.status_code == 404 and "set-cookie" not in page.headers, value


def test_the_setup_link_names_the_browser_through_the_project(monkeypatch):
    from urllib.parse import parse_qs, urlsplit

    from flow_sdk.core import browser_drivers as bd

    from flow_sdk.server import page_state

    monkeypatch.setattr(bd, "name_of", lambda b: "Work")
    gate = urlsplit(bd.setup_url(WORK, "p-1"))
    page = urlsplit(parse_qs(gate.query)["next"][0])
    assert page.path == "/api/v1/browser-setup"
    asked = parse_qs(page.query)
    key = asked.pop(page_state.QUERY, [""])[0]
    assert asked == {"browser": [WORK], "project": ["p-1"], "name": ["Work"]}

    # The page saves from script, with the key its link carries: the server must answer that call.
    # (A browser window's link once carried none, and Save answered 403.)
    from flow_sdk.server.middleware.state_key_middleware import StateKeyMiddleware

    monkeypatch.delenv("FLOWPAD_COOKIE_GATE", raising=False)
    app = FastAPI()
    app.post("/api/v1/save")(lambda: {"saved": True})
    app.add_middleware(StateKeyMiddleware)
    save = TestClient(app, base_url="http://127.0.0.1:6001").post(
        "/api/v1/save", headers={"Sec-Fetch-Mode": "cors", page_state.HEADER: key})
    assert (save.status_code, save.headers.get("x-flowpad-gate", "")) == (200, ""), "the setup page's save is refused"


def test_verify_prints_the_expected_browser_and_the_whoami_page(monkeypatch):
    import json

    from typer.testing import CliRunner

    from flow_sdk.cli.commands import browser_cmd

    monkeypatch.setattr(browser_cmd, "_target", lambda process: (6001, "p-1", "s-1"))
    monkeypatch.setattr(browser_cmd, "_status", lambda process, target=None: {"session": {"browser": WORK}})
    result = CliRunner().invoke(browser_cmd.browser_app, ["verify"])
    assert result.exit_code == 0, result.output
    out = json.loads(result.output.strip().splitlines()[-1])
    assert out["expected"] == WORK
    assert out["whoami_url"] == "http://127.0.0.1:6001/api/v1/browser-setup/whoami?process=s-1", \
        "the page is asked for this session, so it can record what it finds; no gate token in a link an agent opens"


def test_setup_opens_the_page_inside_that_profile(monkeypatch):
    from flow_sdk.core import browser_drivers as bd
    from flow_sdk.core import browser_profiles as bp

    opened = []
    monkeypatch.setattr(bp, "open_profile", lambda *args: opened.append(args))
    bd.open_browser(WORK, "http://127.0.0.1:6001/x")
    assert opened == [("chrome", "Profile 2", "http://127.0.0.1:6001/x")]


@pytest.mark.parametrize(
    ("browser", "url", "shown"),
    [
        (WORK, "https://site.test/sign-in", ["https://site.test/sign-in"]),
        (WORK, "", []),  # the person's own: where its tab is now is not known, so nothing is claimed
        ("canary:chrome_debug-default", "", ["https://held.test/"]),  # Flowpad's own: the session's tab
    ],
)
async def test_front_shows_the_page_it_is_given_and_never_claims_one_it_does_not_know(monkeypatch, browser, url, shown):
    """An agent handed the user a sign-in page with `flow browser front`: Chrome came up on another page and the
    command answered "opened"."""
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
    from flow_sdk.builtin.browser_tab import BrowserTab
    from flow_sdk.builtin.project import Project

    session = SimpleNamespace(session_browser=AsyncMock(return_value=browser), browser_tab="t-1")
    monkeypatch.setattr(AgenticProcess, "get_by_id", AsyncMock(return_value=session))
    monkeypatch.setattr(BrowserTab, "get_by_id", AsyncMock(return_value=SimpleNamespace(url="https://held.test/", target="T")))
    opened = []
    monkeypatch.setattr(browsers, "open_browser", lambda _browser, page, front, tab: opened.append(page))
    answer = await Project(name="p").browser_open_action(process_id="s-1", url=url)
    assert opened == shown
    assert (answer.status == "SUCCESS") == bool(shown), answer

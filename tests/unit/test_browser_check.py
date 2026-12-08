"""Setup's round trip (``core/browser_check.py``): Flowpad opens its whoami page through the
browser's transport and reads back which browser answered. Entered through the setup page's own
routes; the debugging port is a small HTTP server in the test that opens the page the way a
browser does — by asking whoami, with the cookie of the profile it runs."""

import http.server
import json
import threading
from types import SimpleNamespace
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from flow_sdk.core import browser_check
from flow_sdk.server.routes.browser_profiles import router

DEBUG = "canary:chrome_debug-default"
WORK = "chrome:Profile 2"


@pytest.fixture
def machine(monkeypatch):
    """This machine's preferences in memory, the routes, and the window's debugging port."""
    prefs: dict = {"preferences.browser.names": {WORK: "Work"}}
    monkeypatch.setattr("flow_sdk.preferences.read_instance_prefs", lambda keys: {k: prefs.get(k, d) for k, d in keys.items()})
    monkeypatch.setattr("flow_sdk.preferences.write_instance_pref", lambda key, value: prefs.__setitem__(key, value) or True)
    monkeypatch.setattr("flow_sdk.cli.auth.cloud_urls._desktop_base_url", lambda: "http://127.0.0.1:6001")
    monkeypatch.setattr("flow_sdk.instance_settings.cookie_gate.get_cookie_gate", lambda: None)
    browser_check._checks.clear()
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app, base_url="http://127.0.0.1:6001")
    in_window = {"cookie": DEBUG}  # the profile the window runs

    class Port(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_PUT(self):  # /json/new?<url>: the window loads the page, which asks whoami
            page = unquote(urlsplit(self.path).query)
            whoami = parse_qs(urlsplit(page).query).get("next", [page])[0]
            tab = TestClient(app, base_url="http://127.0.0.1:6001")
            if in_window["cookie"]:
                tab.cookies.set("flowpad-browser-6001", in_window["cookie"])
            tab.get(urlsplit(whoami).path + "?" + urlsplit(whoami).query)
            self._json({"id": "T1"})

        def do_GET(self):  # /json/close/<id>
            self.closed = self.path
            self._json({})

        def _json(self, body):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr("flow_sdk.core.agent_browser.ensure_running", lambda driver: SimpleNamespace(port=server.server_port))
    # The window above is the browser's: up, whatever is installed on the machine running the test.
    monkeypatch.setattr("flow_sdk.core.browser_drivers.window_state", lambda name: "running")
    yield SimpleNamespace(client=client, prefs=prefs, window=in_window)
    server.shutdown()


def extension(monkeypatch, installed):
    """Profile 2 of Chrome, with or without the extension."""
    from flow_sdk.core.browser_profiles import BrowserProfile, ExtensionProfile, ExtensionScan

    scan = ExtensionScan(profiles=[ExtensionProfile(browser="Chrome", browser_id="chrome",
                                                    profile=BrowserProfile(id="Profile 2", name="Profile 2"), installed=installed)])
    monkeypatch.setattr("flow_sdk.core.browser_profiles.scan_extension", lambda wanted: scan)
    monkeypatch.setattr("flow_sdk.builtin.agentic_process.browser_choice.machine_scan", lambda: scan)
    monkeypatch.setattr("flow_sdk.builtin.agentic_process.browser_choice.extension_id", lambda: "ext")


def run(client, browser):
    """Start the check the way the setup page does, and wait for its answer."""
    assert client.post("/api/v1/browser-setup/check", json={"browser": browser}).status_code == 200
    for _ in range(100):
        now = client.get("/api/v1/browser-setup/check", params={"browser": browser}).json()["data"]
        if "running" not in (now["connect"], now["verify"]):
            return now
        threading.Event().wait(0.02)
    raise AssertionError(f"the check never ended: {now}")


def test_a_window_answering_from_its_own_profile_is_verified_and_selected(machine):
    done = run(machine.client, DEBUG)
    assert (done["connect"], done["verify"], done["found"]) == ("ok", "ok", DEBUG)
    assert DEBUG in machine.prefs["preferences.browser.verified"], "the proof stays on this machine"
    assert machine.prefs["preferences.browser.selected"] == DEBUG, "the first verified browser is selected when none was"
    row = machine.client.get("/api/v1/browser-setup/check", params={"browser": DEBUG}).json()["data"]
    assert row["state"] == "connected"


def test_a_page_that_opens_elsewhere_is_reported_and_verify_again_clears_it(machine):
    machine.window["cookie"] = ""  # a profile never set up here
    done = run(machine.client, DEBUG)
    assert (done["verify"], done["found"]) == ("wrong_profile", "")
    assert "never set up here" in done["error"]
    assert machine.prefs["preferences.browser.errors"][DEBUG]["message"].startswith("WRONG_PROFILE")
    assert "preferences.browser.selected" not in machine.prefs

    machine.window["cookie"] = DEBUG
    assert run(machine.client, DEBUG)["verify"] == "ok"
    assert DEBUG not in machine.prefs["preferences.browser.errors"], "a verified browser's old failure is over"


def test_an_extension_browser_without_the_extension_asks_for_it(machine, monkeypatch):
    extension(monkeypatch, installed=False)
    asked = []
    monkeypatch.setattr(browser_check, "_open_through_extension", lambda *a: asked.append(a))
    done = run(machine.client, WORK)
    assert (done["connect"], done["verify"], asked) == ("missing", "pending", [])
    assert done["install_url"], "the page links to where the extension comes from"


def test_the_extension_turns_own_check_answers_it(machine, monkeypatch):
    """The turn's session checks which browser its tab is in before anything else; when it finds
    another profile and stops there, that answer is the check's."""
    extension(monkeypatch, installed=True)
    process = "1e0f233b-3ba4-4cfc-8cf7-72f29c946032"

    async def turn(request):
        yield {"kind": "process", "id": f"agentic_process.id.{process}"}
        tab = TestClient(machine.client.app, base_url="http://127.0.0.1:6001")
        tab.cookies.set("flowpad-browser-6001", "chrome:Profile 3")
        tab.get("/api/v1/browser-setup/whoami", params={"process": process})
        yield {"kind": "done", "ok": True}

    monkeypatch.setattr("flow_sdk.core.headless_turn.headless_turn", turn)
    done = run(machine.client, WORK)
    assert (done["connect"], done["verify"], done["found"]) == ("ok", "wrong_profile", "chrome:Profile 3")


def test_the_extension_turn_runs_with_that_browser(machine, monkeypatch):
    """With the extension in the profile, one headless turn of a small model is given that
    browser; a turn after which the page never answered is 'no answer'."""
    extension(monkeypatch, installed=True)
    asked = []

    async def turn(request):
        asked.append(request)
        yield {"kind": "done", "ok": True}

    monkeypatch.setattr("flow_sdk.core.headless_turn.headless_turn", turn)
    done = run(machine.client, WORK)
    assert [(r.worker, r.model, r.browser) for r in asked] == [("claude_code_cli", "haiku", WORK)]
    assert "/api/v1/browser-setup/whoami?check=" in asked[0].prompt
    assert (done["connect"], done["verify"]) == ("no_answer", "pending")

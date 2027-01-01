"""Setup's round trip (``core/browser_check.py``): one turn of the chosen worker opens Flowpad's
whoami page in the browser, and the page says which browser answered. Entered through the setup
page's own routes; the worker's turn is a function in the test that opens the page the way a
browser does — by asking whoami, with the cookie of the profile it runs."""

import re
import threading
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from flow_sdk.core import browser_check
from flow_sdk.server.routes.browser_profiles import router

DEBUG = "canary:chrome_debug-default"
WORK = "chrome:Profile 2"
INTERNAL = "chrome:agent-default"
CLAUDE, CODEX = "claude_code", "codex"


@pytest.fixture
def machine(monkeypatch):
    """This machine's preferences in memory, the routes, two workers, and the worker's turn: it
    opens the page it is told to in the profile ``turn["cookie"]`` (None: it opens nothing)."""
    prefs: dict = {"preferences.browser.names": {WORK: "Work"}}
    monkeypatch.setattr("flow_sdk.preferences.read_instance_prefs", lambda keys: {k: prefs.get(k, d) for k, d in keys.items()})
    monkeypatch.setattr("flow_sdk.preferences.write_instance_pref", lambda key, value: prefs.__setitem__(key, value) or True)
    monkeypatch.setattr("flow_sdk.cli.auth.cloud_urls._desktop_base_url", lambda: "http://127.0.0.1:6001")
    monkeypatch.setattr("flow_sdk.instance_settings.cookie_gate.get_cookie_gate", lambda: None)
    monkeypatch.setattr(browser_check, "workers", lambda browser: [{"id": CLAUDE, "title": "Claude"}, {"id": CODEX, "title": "Codex"}])
    browser_check._checks.clear()
    browser_check._choices.clear()
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app, base_url="http://127.0.0.1:6001")
    turn = {"cookie": DEBUG, "asked": []}

    async def headless_turn(request):
        turn["asked"].append(request)
        if turn["cookie"] is not None:
            tab = TestClient(app, base_url="http://127.0.0.1:6001")
            if turn["cookie"]:
                tab.cookies.set("flowpad-browser-6001", turn["cookie"])
            tab.get(re.search(r"/api/v1/browser-setup/whoami\?check=\S+", request.prompt).group())
        yield {"kind": "done", "ok": True}

    monkeypatch.setattr("flow_sdk.core.headless_turn.headless_turn", headless_turn)
    monkeypatch.setattr("flow_sdk.core.agent_browser.ensure_running", lambda browser: SimpleNamespace(port=0))
    # The window is the browser's: up, whatever is installed on the machine running the test.
    monkeypatch.setattr("flow_sdk.core.browser_drivers.window_state", lambda own: "running")
    return SimpleNamespace(client=client, prefs=prefs, turn=turn)


def extension(monkeypatch, installed):
    """Profile 2 of Chrome, with or without the extension."""
    from flow_sdk.core.browser_profiles import BrowserProfile, ExtensionProfile, ExtensionScan

    scan = ExtensionScan(profiles=[ExtensionProfile(browser="Chrome", browser_id="chrome",
                                                    profile=BrowserProfile(id="Profile 2", name="Profile 2"), installed=installed)])
    monkeypatch.setattr("flow_sdk.core.browser_profiles.scan_extension", lambda wanted: scan)
    monkeypatch.setattr("flow_sdk.builtin.agentic_process.browser_choice.machine_scan", lambda: scan)
    monkeypatch.setattr("flow_sdk.builtin.agentic_process.browser_choice.extension_id", lambda: "ext")


def run(client, browser, worker=""):
    """Start the check the way the setup page does, and wait for its answer."""
    assert client.post("/api/v1/browser-setup/check", json={"browser": browser, "worker": worker}).status_code == 200
    for _ in range(100):
        now = client.get("/api/v1/browser-setup/check", params={"browser": browser, "worker": worker}).json()["data"]
        if "running" not in (now["connect"], now["verify"]):
            return now
        threading.Event().wait(0.02)
    raise AssertionError(f"the check never ended: {now}")


def row(browser):
    from flow_sdk.builtin.agentic_process import browser_choice

    return next(one for one in browser_choice.machine_view() if one.id == browser)


def test_a_window_answering_from_its_own_profile_is_verified_and_selected(machine):
    done = run(machine.client, DEBUG)
    assert (done["connect"], done["verify"], done["found"], done["worker"]) == ("ok", "ok", DEBUG, CLAUDE)
    assert DEBUG in machine.prefs["preferences.browser.verified"], "the proof stays on this machine"
    assert machine.prefs["preferences.browser.selected"] == DEBUG, "the first verified browser is selected when none was"
    assert done["state"] == "connected"
    assert [one["id"] for one in done["workers"]] == [CLAUDE, CODEX], "the page offers the workers that can be asked"
    # One turn of that worker, on its small model, given that browser.
    assert [(r.worker, r.model, r.browser) for r in machine.turn["asked"]] == [(CLAUDE, "sm", DEBUG)]


@pytest.mark.parametrize(("browser", "cookie"), [(DEBUG, DEBUG), (INTERNAL, INTERNAL), (DEBUG, ""), (DEBUG, None)],
                         ids=["verified", "one that cannot be selected", "opened elsewhere", "never opened"])
def test_a_check_says_it_ended_only_once_its_result_is_saved(machine, monkeypatch, browser, cookie):
    """The page stops asking at the first answer that is not "running", so nothing may still be unsaved then."""
    told = {}  # by what is saved: what the page is told at that moment

    def save(key, value):
        told[key] = browser_check.status(browser, CLAUDE).verify
        machine.prefs[key] = value

    monkeypatch.setattr("flow_sdk.preferences.write_instance_pref", save)
    machine.turn["cookie"] = cookie
    machine.client.post("/api/v1/browser-setup/check", json={"browser": browser, "worker": CLAUDE})
    for thread in threading.enumerate():
        if thread.name == f"browser-check:{browser}":
            thread.join()
    assert told and set(told.values()) == {"running"}, told
    assert browser_check.status(browser, CLAUDE).verify != "running", "a check always ends"


def test_a_check_ends_even_when_its_result_cannot_be_saved(machine):
    machine.prefs["preferences.browser.checks"] = {DEBUG: "damaged"}
    assert run(machine.client, DEBUG)["verify"] == "ok"


def test_a_page_that_opens_elsewhere_is_reported_and_verify_again_clears_it(machine):
    machine.turn["cookie"] = ""  # a profile never set up here
    done = run(machine.client, DEBUG)
    assert (done["verify"], done["found"]) == ("wrong_profile", "")
    assert "never set up here" in done["error"]
    assert machine.prefs["preferences.browser.errors"][DEBUG]["message"].startswith("WRONG_PROFILE")
    assert "preferences.browser.selected" not in machine.prefs

    machine.turn["cookie"] = DEBUG
    assert run(machine.client, DEBUG)["verify"] == "ok"
    assert DEBUG not in machine.prefs["preferences.browser.errors"], "a verified browser's old failure is over"


def test_a_worker_that_does_not_reach_the_browser_shows_on_its_row_beside_the_one_that_does(machine):
    assert run(machine.client, DEBUG, CLAUDE)["verify"] == "ok"
    machine.turn["cookie"] = None  # this worker's turn ends and no page ever opened
    done = run(machine.client, DEBUG, CODEX)
    assert (done["connect"], done["verify"]) == ("ok", "failed")
    assert machine.client.get("/api/v1/browser-setup/check", params={"browser": DEBUG, "worker": CLAUDE}).json()["data"]["verify"] == "ok"
    shown = row(DEBUG)
    assert {(one.title, one.ok) for one in shown.checks} == {("Claude", True), ("Codex", False)}
    assert (shown.state, shown.error) == ("failing", "Codex: Codex did not open the test page in this browser.")


def test_a_worker_that_cannot_use_the_browser_is_not_asked(machine):
    done = run(machine.client, DEBUG, "opencode")
    assert (done["connect"], machine.turn["asked"]) == ("no_answer", [])
    assert "cannot use this browser" in done["error"]
    assert row(DEBUG).checks == [], "nothing was checked, so nothing is kept"


def test_an_extension_browser_without_the_extension_asks_for_it(machine, monkeypatch):
    extension(monkeypatch, installed=False)
    done = run(machine.client, WORK)
    assert (done["connect"], done["verify"], machine.turn["asked"]) == ("missing", "pending", [])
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


def test_an_extension_that_never_answers_is_no_answer(machine, monkeypatch):
    extension(monkeypatch, installed=True)
    machine.turn["cookie"] = None
    done = run(machine.client, WORK)
    assert (done["connect"], done["verify"]) == ("no_answer", "pending")
    assert row(WORK).state == "failing"

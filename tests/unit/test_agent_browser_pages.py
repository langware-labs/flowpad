"""Showing a site in Flowpad's own browser shows the page already open there, never a second one.

A second page on a site that allows one (WhatsApp Web) ends the first. Runs a real headless browser on
a scratch profile: no window, so nothing takes the person's focus.
"""

import json
import socket
import subprocess
import time
import urllib.request

import pytest

from flow_sdk.core import agent_browser


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def window(tmp_path):
    exe = agent_browser.find_browser()
    if not exe:
        pytest.skip("no Chrome or Edge installed")
    port = _free_port()
    proc = subprocess.Popen(
        [exe, "--headless=new", f"--remote-debugging-port={port}", f"--user-data-dir={tmp_path}", "--no-first-run",
         "--use-mock-keychain", "data:text/html,<title>other</title>"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            if agent_browser.cdp_up(port):
                break
            time.sleep(0.05)
        yield port
    finally:
        proc.kill()
        proc.wait()


@pytest.fixture
def site():
    """A page that loads: an address that refuses would turn into the browser's error page, with no host."""
    import http.server
    import threading

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def _open(port: int, url: str) -> str:
    target = agent_browser.open_page(port, url)
    assert target
    return target


#: Answers once the page has loaded.
_LOADED = 'new Promise(r => document.readyState === "complete" ? r() : addEventListener("load", () => r()))'


def _ask(ws, method: str, session: str = "", **params) -> dict:
    ws.send(json.dumps({"id": 1, "method": method, "params": params, **({"sessionId": session} if session else {})}))
    return next(m for m in map(json.loads, iter(ws.recv, None)) if m.get("id") == 1 or "Crashed" in m.get("method", ""))


@pytest.mark.long  # ~1s: starts a real browser
def test_the_page_already_on_a_site_is_shown_not_opened_again(window, site):
    port = window
    on_site = _open(port, f"{site}/chat")
    _open(port, "data:text/html,<title>last</title>")  # another page is the shown one now
    pages = len(agent_browser._pages(port))

    target = agent_browser.page_on(port, f"{site}/")
    assert target == on_site
    assert agent_browser.activate_page(port, target)
    assert len(agent_browser._pages(port)) == pages
    # The shown page is first in the window's list.
    assert agent_browser._pages(port)[0]["id"] == on_site


@pytest.mark.long  # ~1s: starts a real browser
def test_no_page_on_the_site_finds_none(window):
    assert agent_browser.page_on(window, "https://web.whatsapp.com/") == ""


# --- BrowserTab: a channel's own tab (flow_sdk/core/browser_tabs.py) ---------------------------------


@pytest.fixture
def managed(window, monkeypatch):
    """The managed driver's window is the scratch one: never the person's agent browser."""
    monkeypatch.setattr(agent_browser, "ensure_running", lambda *a, **k: agent_browser.AgentBrowserStatus(up=True, port=window))
    monkeypatch.setattr(agent_browser, "status", lambda *a, **k: agent_browser.AgentBrowserStatus(up=True, port=window))
    return window


def _hosts(port: int) -> list[str]:
    from flow_sdk.core.browser_tabs import host_of

    return [host_of(str(p.get("url") or "")) for p in agent_browser._pages(port)]


@pytest.mark.long  # ~1s: starts a real browser
async def test_a_channel_keeps_one_tab_reused_run_after_run(managed, site):
    from flow_sdk.core import browser_tabs

    port, url = managed, f"{site}/chat"
    host = browser_tabs.host_of(url)
    dead = _open(port, url)  # a tab left on the site by an earlier run
    _open(port, url)  # and another

    tab = await browser_tabs.acquire("canary:chrome_debug-default", "data_source-11111111-1111-4111-8111-111111111111", url)
    assert tab.state == "ready" and tab.target
    assert _hosts(port).count(host) == 1  # the extra one is closed

    again = await browser_tabs.acquire("canary:chrome_debug-default", "data_source-11111111-1111-4111-8111-111111111111", url)
    assert (again.id, again.target) == (tab.id, tab.target)

    # the tab dies (closed by the site or the person): the next run opens one
    browser_tabs._close(port, tab.target)
    reopened = await browser_tabs.acquire("canary:chrome_debug-default", "data_source-11111111-1111-4111-8111-111111111111", url)
    assert reopened.id == tab.id and reopened.target not in ("", tab.target, dead)

    await browser_tabs.terminate(reopened)
    assert host not in _hosts(port)


@pytest.mark.long  # ~1s: starts a real browser
def test_a_run_with_its_own_tab_sees_only_that_tab(window):
    """Through ``one_tab_cdp`` the browser lists one page: the run's. Playwright MCP then has nothing to select."""
    from websockets.sync.client import connect

    from flow_sdk.core.one_tab_cdp import OneTab

    mine = _open(window, "data:text/html,<title>mine</title>")
    with urllib.request.urlopen(f"http://127.0.0.1:{window}/json/version", timeout=2) as resp:
        upstream = json.loads(resp.read())["webSocketDebuggerUrl"]
    with connect(f"ws://127.0.0.1:{OneTab(upstream, mine).start()}/") as ws:
        ws.send(json.dumps({"id": 1, "method": "Target.getTargets"}))
        pages = next(m for m in map(json.loads, iter(ws.recv, None)) if m.get("id") == 1)["result"]["targetInfos"]
    assert [p["targetId"] for p in pages if p["type"] == "page"] == [mine]


@pytest.mark.long  # ~1s: starts a real browser
@pytest.mark.parametrize("quiet", [True, False])
def test_a_quiet_run_s_page_sees_nobody_at_it(window, quiet):
    """The page asks as it loads and then listens, the way a messenger decides whether an open chat is being read. A
    click reaches it all the same. The control is what a run that is not quiet gets."""
    from websockets.sync.client import connect

    mine = _open(window, "data:text/html,<script>had = [document.hasFocus()];"
                 "for (const t of ['mousemove', 'keydown', 'click']) addEventListener(t, () => had.push(t), {once: true})</script>")
    with connect(f"ws://127.0.0.1:{window}/devtools/page/{mine}") as ws:
        while _ask(ws, "Runtime.evaluate", expression="typeof had")["result"]["result"].get("value") != "object":
            time.sleep(0.02)  # still the blank page every tab starts on
    with connect(agent_browser._endpoint(window, mine + (agent_browser.QUIET if quiet else ""))) as run:
        session = _ask(run, "Target.attachToTarget", targetId=mine, flatten=True)["result"]["sessionId"]
        _ask(run, "Emulation.setFocusEmulationEnabled", session, enabled=True)
        _ask(run, "Page.reload", session)
        _ask(run, "Runtime.evaluate", session, expression=_LOADED, awaitPromise=True)
        _ask(run, "Input.dispatchMouseEvent", session, type="mouseMoved", x=20, y=20)
        _ask(run, "Input.dispatchKeyEvent", session, type="keyDown", key="Escape")
        for press in ("mousePressed", "mouseReleased"):
            _ask(run, "Input.dispatchMouseEvent", session, type=press, x=20, y=20, button="left", clickCount=1)
        had = _ask(run, "Runtime.evaluate", session, expression="had", returnByValue=True)["result"]["result"]["value"]
    assert had == ([False, "click"] if quiet else [True, "mousemove", "keydown", "click"])


@pytest.mark.long  # ~1s: starts a real browser
def test_a_tab_that_only_just_opened_is_made_quiet(window):
    """The browser reloads at once, ahead of what a page still opening has yet to hear: it came back with somebody at it."""
    from websockets.sync.client import connect

    from flow_sdk.core.one_tab_cdp import OneTab

    with urllib.request.urlopen(f"http://127.0.0.1:{window}/json/version", timeout=2) as resp:
        upstream = json.loads(resp.read())["webSocketDebuggerUrl"]
    for _ in range(3):
        mine = _open(window, "data:text/html,<title>mine</title>")
        assert OneTab(upstream, mine, quiet=True).start()
        with connect(f"ws://127.0.0.1:{window}/devtools/page/{mine}") as ws:
            assert _ask(ws, "Runtime.evaluate", expression="document.hasFocus()")["result"]["result"]["value"] is False


@pytest.mark.long  # ~1s: starts a real browser
def test_a_run_gets_its_page_back_in_a_tab_that_lost_it(window):
    """A tab whose page crashed (or that Chrome unloaded, which looks the same) is still listed. Attached to as it is,
    it shows Playwright no page; asked for a page then, the window kept an empty tab nobody sees."""
    from websockets.sync.client import connect

    mine = _open(window, "data:text/html,<title>mine</title>")
    page = f"ws://127.0.0.1:{window}/devtools/page/{mine}"
    with connect(page) as ws:
        _ask(ws, "Runtime.evaluate", expression=_LOADED, awaitPromise=True)
        _ask(ws, "Inspector.enable")
        assert _ask(ws, "Page.crash")["method"] == "Inspector.targetCrashed"
    tabs = len(agent_browser._pages(window))

    with connect(agent_browser._endpoint(window, mine)) as run:
        assert "error" in _ask(run, "Target.createTarget", url="about:blank")
    with connect(page) as ws:
        assert _ask(ws, "Runtime.evaluate", expression="location.protocol")["result"]["result"]["value"] == "data:"
    assert len(agent_browser._pages(window)) == tabs


@pytest.mark.long  # ~1s: starts a real browser
async def test_a_session_gets_a_tab_switches_it_drops_it_and_closes_its_own_on_delete(managed, site, monkeypatch):
    """The session API end to end on a real browser: create_tab → use_tab → switch → none → delete."""
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
    from flow_sdk.core import agent_browser as ab, browser_tabs
    from flow_sdk.schema.data_spec.browser_driver_spec import BrowserSpec

    port = managed
    browser = BrowserSpec(app="canary", profile="chrome_debug-default", name="Chrome debug", owner="flowpad", driver="chrome_debug")
    channel_tab = await browser_tabs.acquire(browser.id, "data_source-22222222-2222-4222-8222-222222222222", f"{site}/chat")
    process = AgenticProcess(name="tab test")
    await process.save()
    monkeypatch.setattr(AgenticProcess, "session_browser", lambda self, **_: _value(browser.id))

    first = await browser.create_tab(f"{site}/one")
    assert first.owner == "" and first.target in {p["id"] for p in ab._pages(port)}
    held = await process.use_tab(first)
    assert (process.browser_tab, held.owner) == (first.id, f"agentic_process-{process.id}")
    assert browser_tabs.tab_file(process).read_text() == first.target

    second = await process.use_tab(new=f"{site}/two")  # a switch: the first tab stays open
    assert browser_tabs.tab_file(process).read_text() == second.target
    assert {first.target, second.target} <= {p["id"] for p in ab._pages(port)}

    with pytest.raises(ValueError):  # a channel's tab is never taken
        await process.use_tab(channel_tab)

    await process.use_tab(None)
    assert process.browser_tab is None and browser_tabs.tab_file(process).read_text() == ""

    await process.delete()
    open_now = {p["id"] for p in ab._pages(port)}
    assert first.target not in open_now and second.target not in open_now  # the session's own tabs are closed
    assert channel_tab.target in open_now  # the channel's is not


async def _value(v):
    return v


@pytest.mark.long  # ~1s: starts a real browser
async def test_two_sessions_taking_one_free_tab_at_once_one_gets_it(managed, site):
    import asyncio

    from flow_sdk.core import browser_tabs

    tab = await browser_tabs.create("canary:chrome_debug-default", f"{site}/free")
    owners = ["agentic_process-33333333-3333-4333-8333-333333333333", "agentic_process-44444444-4444-4444-8444-444444444444"]
    got = await asyncio.gather(*(browser_tabs.claim(tab.id, o) for o in owners), return_exceptions=True)
    assert sorted(type(g).__name__ for g in got) == ["BrowserTab", "ValueError"]


@pytest.mark.long  # ~1s: starts a real browser
async def test_a_session_and_its_tab_never_disagree(managed, site, monkeypatch):
    """A tab given at creation is taken; one in another browser, closed, or for a session with no browser is
    refused; a tab released or closed by hand leaves the session with none; an HTTP delete closes its tabs."""
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
    from flow_sdk.builtin.browser_tab import BrowserTab
    from flow_sdk.core import browser_tabs

    here, elsewhere, port = "canary:chrome_debug-default", "chrome:agent-default", managed
    monkeypatch.setattr(AgenticProcess, "session_browser", lambda self, **_: _value((self.context_data or {}).get("browser", "")))

    def held(p):
        return p.browser_tab, browser_tabs.tab_file(p).read_text()

    given = await browser_tabs.create(here, f"{site}/given")
    process = AgenticProcess(name="given", browser_tab=given.id)
    await process.save()
    assert held(process) == (given.id, given.target)
    assert (await BrowserTab.get_by_id(given.id)).owner == f"agentic_process-{process.id}"
    assert process.context_data["browser"] == here  # it had no browser of its own: it works in the tab's

    other = await browser_tabs.create(elsewhere, f"{site}/other")
    with pytest.raises(ValueError, match="not in this session's browser"):
        await process.use_tab(other)
    with pytest.raises(ValueError, match="no browser"):
        await AgenticProcess(name="none").use_tab(new=f"{site}/none")
    with pytest.raises(ValueError, match="not open"):
        await browser_tabs.row_for(here, "NO-SUCH-TAB")
    assert held(process) == (given.id, given.target)  # a refusal changes nothing

    await given.release()
    process = await AgenticProcess.get_by_id(process.id)
    assert held(process) == (None, "")

    by_hand = await process.use_tab(new=f"{site}/hand")
    assert browser_tabs._close(port, by_hand.target)
    await process._browser_tabs_action()
    assert held(await AgenticProcess.get_by_id(process.id)) == (None, "")
    assert await BrowserTab.get_by_id(by_hand.id) is None

    last = await process.use_tab(new=f"{site}/last")
    await AgenticProcess.delete_by_id(process.id)
    assert last.target not in {p["id"] for p in agent_browser._pages(port)}


@pytest.mark.long  # ~1s: starts a real browser
async def test_a_refresh_follows_the_page_and_opens_a_closed_tab_again(managed, site, monkeypatch):
    from websockets.sync.client import connect

    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
    from flow_sdk.builtin.browser_tab import BrowserTab
    from flow_sdk.core import browser_tabs

    here = "canary:chrome_debug-default"
    monkeypatch.setattr(AgenticProcess, "session_browser", lambda self, **_: _value(here))
    process = AgenticProcess(name="refresh")
    await process.save()
    await process.refresh_tab()  # it holds no tab: nothing to do

    tab = await process.use_tab(new=f"{site}/sign-in")
    moved = f"{site.replace('127.0.0.1', 'localhost')}/"
    with connect(f"ws://127.0.0.1:{managed}/devtools/page/{tab.target}") as ws:
        _ask(ws, "Page.navigate", url=moved)
        _ask(ws, "Runtime.evaluate", expression=_LOADED, awaitPromise=True)

    async def refreshed():
        await process._refresh_tab_action()
        row = await BrowserTab.get_by_id(tab.id)
        assert row.target == browser_tabs.tab_file(process).read_text()
        return row

    row = await refreshed()
    assert (row.target, row.url, row.site, row.name) == (tab.target, moved, browser_tabs.host_of(moved), "Directory listing for /")

    assert browser_tabs._close(managed, tab.target)
    row = await refreshed()  # the same tab for the session, on the page it was last on
    assert row.target != tab.target
    assert (await refreshed()).url == moved  # maybe still loading: its address is kept
    for _ in range(100):  # its address is listed once it loads
        if at := next(p["url"] for p in browser_tabs.tabs_of(here) if p["target"] == row.target):
            break
        time.sleep(0.05)
    assert at == moved


@pytest.mark.long  # ~1s: starts a real browser
async def test_a_session_with_a_tab_moves_only_when_it_is_ordered_and_its_page_goes_along(managed, site, monkeypatch):
    """The computer's selection does not move a session that has a tab. An order for it does: the page opens in the
    new browser, the old tab stays open. Removed, it has no browser; a browser it cannot use changes nothing."""
    from flow_sdk.builtin.agentic_process import browser_choice as bc
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
    from flow_sdk.builtin.browser_tab import BrowserTab
    from flow_sdk.builtin.project import Project
    from flow_sdk.core import browser_drivers, browser_tabs
    from flow_sdk.schema.data_spec.browser_driver_spec import BrowserSpec

    here, other = "canary:chrome_debug-default", "chrome:Profile 2"
    opened = []
    monkeypatch.setattr(browser_drivers, "open_browser", lambda *a: opened.append(a))
    machine = [BrowserSpec(app="canary", profile="chrome_debug-default", name="Chrome debug", driver="chrome_debug"),
               BrowserSpec(app="chrome", profile="Profile 2", name="Work", driver="extension")]
    selected = [here]
    monkeypatch.setattr(bc, "machine_view", lambda **_: machine)
    monkeypatch.setattr(bc, "selected_browser", lambda: selected[0])
    monkeypatch.setattr(bc, "known_browser", lambda name, **_: name)

    process = AgenticProcess(name="tab", worker_type="claude_code_cli")
    await process.save()

    async def order(browser):
        return await Project(name="p").select_browser_action(process.id, browser)

    async def now():
        saved = await AgenticProcess.get_by_id(process.id)
        row = await BrowserTab.get_by_id(saved.browser_tab) if saved.browser_tab else None
        return await saved.session_browser(), row and (row.browser, row.url), browser_tabs.tab_file(saved).read_text()

    page = f"{site}/tab"
    tab = await process.use_tab(new=page)
    selected[0] = other
    assert await now() == (here, (here, page), tab.target)

    assert "`chrome:Gone` is not a browser on this computer" in (await order("chrome:Gone")).message
    assert await now() == (here, (here, page), tab.target)

    await order(other)  # the person's own browser: its window opens the page, no target is known
    assert await now() == (other, (other, page), "") and opened == [(other, page)]
    assert tab.target in {p["id"] for p in agent_browser._pages(managed)}

    await order(here)  # back: its page is still open there, so no second one
    assert await now() == (here, (here, page), tab.target)
    assert _hosts(managed).count(browser_tabs.host_of(site)) == 1

    await order(other)
    assert browser_tabs._close(managed, tab.target)
    await order(here)  # closed meanwhile: opened again
    browser, held, target = await now()
    assert (browser, held) == (here, (here, page)) and target in {p["id"] for p in agent_browser._pages(managed)}

    await order("")  # back to the selected one: the page goes there, and the session stays with it
    selected[0] = here
    assert (await now())[:2] == (other, (other, page))

    await order(bc.NO_BROWSER)
    assert await now() == ("", None, "")
    process = await AgenticProcess.get_by_id(process.id)
    with pytest.raises(ValueError, match="no browser"):
        await process.use_tab(new=page)
    with pytest.raises(ValueError, match="not in this session's browser"):
        await process.use_tab(tab)

    await order(here)
    process = await AgenticProcess.get_by_id(process.id)
    by_hand = await process.use_tab(new=f"{site}/hand")
    assert browser_tabs._close(managed, by_hand.target)
    opened.clear()
    await order(other)  # closed in the browser itself: nothing to open again
    assert await now() == (other, None, "") and not opened
    assert await BrowserTab.get_by_id(by_hand.id) is None


@pytest.mark.long  # ~1s: starts a real browser
async def test_two_runs_of_one_channel_at_once_share_its_one_tab(managed, site):
    import asyncio

    from flow_sdk.builtin.browser_tab import BrowserTab
    from flow_sdk.core import browser_tabs

    owner = "data_source-55555555-5555-4555-8555-555555555555"
    got = await asyncio.gather(*(browser_tabs.acquire("canary:chrome_debug-default", owner, f"{site}/chat") for _ in range(3)))
    assert len({t.target for t in got}) == len(await BrowserTab.owned_by(owner)) == 1
    assert _hosts(managed).count(browser_tabs.host_of(site)) == 1


def test_a_launch_of_the_window_always_names_its_profile(tmp_path):
    # A launch that names no profile makes a browser holding two show "Who's using Chrome?".
    exe = "/Applications/Some Browser.app/Contents/MacOS/Some Browser"
    assert agent_browser._profile_args(tmp_path)[1] == "--profile-directory=Default"  # a folder not started yet

    (tmp_path / "Local State").write_text('{"profile": {"last_used": "Profile 1"}}')
    for os_name in ("mac", "linux", "windows"):
        assert "--profile-directory=Profile 1" in agent_browser._front_launch(exe, str(tmp_path), "", os_name)


@pytest.mark.long  # ~1s: starts a real browser
def test_a_window_that_does_not_answer_is_not_started_again(window, tmp_path):
    """Its profile is open but it is not on the port asked: a second start would only add a blank tab to it
    (a headless window shows none, so the refusal is what is checked)."""
    from flow_sdk.core import browser_drivers
    from flow_sdk.core.own_browsers import OwnBrowser

    own = OwnBrowser(driver=browser_drivers.INTERNAL, name="t", app="", folder=tmp_path, profile=tmp_path, port=_free_port())

    with pytest.raises(agent_browser.AgentBrowserError, match="BROWSER_NOT_ANSWERING"):
        agent_browser._start(own)

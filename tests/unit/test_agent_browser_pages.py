"""Showing a site in Flowpad's own browser shows the page already open there, never a second one.

A second page on a site that allows one (WhatsApp Web) ends the first. Runs a real headless browser on
a scratch profile: no window, so nothing takes the person's focus.
"""

import socket
import subprocess
import time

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
    import json
    import urllib.request

    from websockets.sync.client import connect

    from flow_sdk.core.one_tab_cdp import OneTab

    mine = _open(window, "data:text/html,<title>mine</title>")
    with urllib.request.urlopen(f"http://127.0.0.1:{window}/json/version", timeout=2) as resp:
        upstream = json.loads(resp.read())["webSocketDebuggerUrl"]
    with connect(f"ws://127.0.0.1:{OneTab(upstream, mine).start()}/") as ws:
        ws.send(json.dumps({"id": 1, "method": "Target.getTargets"}))
        pages = next(m for m in map(json.loads, iter(ws.recv, None)) if m.get("id") == 1)["result"]["targetInfos"]
    assert [p["targetId"] for p in pages if p["type"] == "page"] == [mine]

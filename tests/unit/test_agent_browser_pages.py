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


def _open(port: int, url: str) -> str:
    target = agent_browser.open_page(port, url)
    assert target
    return target


@pytest.mark.long  # ~1s: starts a real browser
def test_the_page_already_on_a_site_is_shown_not_opened_again(window):
    port = window
    on_site = _open(port, "http://127.0.0.1:9/chat")
    _open(port, "data:text/html,<title>last</title>")  # another page is the shown one now
    pages = len(agent_browser._pages(port))

    target = agent_browser.page_on(port, "http://127.0.0.1:9/")
    assert target == on_site
    assert agent_browser.activate_page(port, target)
    assert len(agent_browser._pages(port)) == pages
    # The shown page is first in the window's list.
    assert agent_browser._pages(port)[0]["id"] == on_site


@pytest.mark.long  # ~1s: starts a real browser
def test_no_page_on_the_site_finds_none(window):
    assert agent_browser.page_on(window, "https://web.whatsapp.com/") == ""

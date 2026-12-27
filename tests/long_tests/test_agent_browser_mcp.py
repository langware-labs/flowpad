"""The agent browser's MCP server, launched the way a session's MCP client launches it.

A session whose browser is ``agent`` gets one stdio MCP server, ``mcp_spec()``. The worker CLI
spawns that command, writes ``initialize`` to its stdin, and reads the process exiting as the
connection closing (Claude Code: ``agent_browser (CONNECTION_CLOSED)``, no browser tools).

No stand-ins: the real command, a real Chrome/Edge window, real Playwright MCP fetched by npx.
Browser bound and may download a package, so it lives in the long tier.

    DEEP_TESTING=1 uv run pytest tests/long_tests/test_agent_browser_mcp.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid

import psutil
import pytest

from flow_sdk import browsers
from flow_sdk.core import agent_browser, browser_drivers, own_browsers
from tests.test_settings import test_service_config

pytestmark = pytest.mark.skipif(
    not test_service_config.deep_testing, reason="Skipping long tests when DEEP_TESTING is disabled"
)

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}},
}


def _kill_tree(pid: int | None) -> None:
    try:
        proc = psutil.Process(pid)
    except (psutil.Error, TypeError, ValueError):
        return
    for p in [*proc.children(recursive=True), proc]:
        try:
            p.kill()
        except psutil.Error:
            pass


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.agent_browser_mcp.rules: FAILING? read this tag's rules before
#       editing
# flowpad:endcapsule tag
def test_mcp_server_answers_initialize_and_stays_up(tmp_path):
    if agent_browser.find_browser() is None:
        pytest.skip("neither Chrome nor Edge is installed")
    if shutil.which("npx") is None:
        pytest.skip("npx (Node.js) is not installed")
    spec = agent_browser.mcp_spec()
    instance = f"test-{uuid.uuid4().hex[:8]}"
    env = {**os.environ, "FLOW_HOME": str(tmp_path), "FLOW_INSTANCE": instance}
    stderr = tmp_path / "server.err"
    with stderr.open("wb") as err:
        server = subprocess.Popen(
            [spec.command, *spec.args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, env=env
        )
    try:
        server.stdin.write((json.dumps(INITIALIZE) + "\n").encode())
        server.stdin.flush()
        reply = server.stdout.readline()
        if not reply:
            server.wait()
        log = stderr.read_text(errors="replace")[-600:]
        assert server.poll() is None, f"the server the client launched exited (rc={server.returncode}): {log}"
        # The proxy answers ``initialize`` itself, under the server's own name; Playwright starts on the first tool call.
        assert json.loads(reply)["result"]["serverInfo"]["name"] == "agent_browser", log
    finally:
        _kill_tree(server.pid)
        state = tmp_path / "instances" / instance / "browser" / "state.json"
        if state.exists():
            _kill_tree(json.loads(state.read_text()).get("pid"))


def test_two_browsers_run_side_by_side_and_a_session_works_only_in_its_own(tmp_path, monkeypatch):
    if agent_browser.find_browser() is None:
        pytest.skip("neither Chrome nor Edge is installed")
    if shutil.which("npx") is None:
        pytest.skip("npx (Node.js) is not installed")
    monkeypatch.setenv("FLOW_HOME", str(tmp_path))
    monkeypatch.setenv("FLOW_INSTANCE", f"test-{uuid.uuid4().hex[:8]}")
    browser_drivers.write_config("chrome_debug", {"port": ""})  # its usual port may be another Flowpad's
    first, second = own_browsers.main_browser("chrome_debug").id, browsers.create_browser("Burner").id
    pages = {first: "data:text/html,<title>first</title>", second: "data:text/html,<title>second</title>"}

    def tabs_seen_by_a_session_on(browser: str) -> str:
        spec = agent_browser.mcp_spec(browser)
        call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "browser_tabs", "arguments": {"action": "list"}}}
        server = subprocess.Popen([spec.command, *spec.args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        try:
            for message in (INITIALIZE, {"jsonrpc": "2.0", "method": "notifications/initialized"}, call):
                server.stdin.write(json.dumps(message) + "\n")
            server.stdin.flush()
            return next(line for line in server.stdout if json.loads(line).get("id") == 2)
        finally:
            _kill_tree(server.pid)

    try:
        for browser, url in pages.items():
            agent_browser.show_window(browser, url=url)
        up = [agent_browser.status(browser) for browser in pages]
        assert all(one.up for one in up) and up[0].port != up[1].port and up[0].pid != up[1].pid
        for browser, other in ((first, second), (second, first)):
            seen = tabs_seen_by_a_session_on(browser)
            assert pages[browser] in seen and pages[other] not in seen
        agent_browser.stop(first)
        assert not agent_browser.status(first).up and agent_browser.status(second).up
    finally:
        for browser in pages:
            agent_browser.stop(browser)

"""Every change to this computer's browsers is said once, from wherever it is made; reading says nothing."""

import asyncio
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from flow_sdk import browsers
from flow_sdk.builtin.agentic_process import browser_choice as bc
from flow_sdk.core import browser_drivers as bd
from flow_sdk.tags import event_bus, ws_forward

ROOT = Path(__file__).parents[2]


@pytest.fixture
def app(tmp_path, monkeypatch):
    """This process as the app: what it said about browsers so far, taken with ``said()``."""
    monkeypatch.setenv("FLOW_HOME", str(tmp_path))
    monkeypatch.setenv("FLOW_INSTANCE", "browsers")
    monkeypatch.setattr("flow_sdk.core.browser_profiles.app_binary", lambda app, os_name=None: f"/bin/{app}")
    monkeypatch.setattr(bc, "machine_scan", lambda: None)
    heard: list = []
    off = event_bus.on(bd.CHANGED_TAG, heard.append)

    def said() -> int:
        count = len(heard)
        heard.clear()
        return count

    yield said
    off()
    ws_forward.reset_for_tests()


async def test_each_change_is_said_once_and_no_change_is_not(app):
    ws_forward.start_tag_forwarding()

    async def after(change) -> int:
        await asyncio.to_thread(change)  # a browser's files are read off the loop: the event still comes from it
        await asyncio.sleep(0)
        return app()

    assert await after(lambda: browsers.create_browser("Burner")) == 1
    burner = browsers.list_browsers()[-1].id
    once = {
        "renamed": lambda: browsers.rename_browser(burner, "Phone"),
        "hidden": lambda: browsers.hide_browser(burner, True),
        "selected": lambda: bc.set_selected_browser(burner),
        "control off": lambda: bc.set_browser_control(False),
        "another port": lambda: bd.write_config("chrome_debug", {"port": "9333"}),
        "a check that passed": lambda: bd.record_check(burner, "claude", ok=True, at="2026-12-25T10:00:00Z"),
        "reset": lambda: browsers.reset_browser(burner),
    }
    for what, change in once.items():
        assert await after(change) == 1, what
        assert await after(change) == 0, f"{what}, again: nothing changed"
    assert await after(lambda: browsers.report_browser_error(burner, "signed out")) == 1
    assert await after(lambda: bc.set_selected_browser(burner)) == 1, "selecting it again ends its failure"
    for read in (browsers.list_browsers, bc.selected_browser, lambda: bc.known_browser(burner), lambda: bd.open_tabs(burner)):
        assert await after(read) == 0
    await browsers.delete_browser(burner)
    await asyncio.sleep(0)
    assert app() == 1, "with everything it kept: its selection, its name"


async def test_a_script_tells_the_app(app, tmp_path):
    from fastapi import FastAPI

    from flow_sdk.instance_settings import get_instance_settings
    from flow_sdk.server.routes.tags import router
    from tests.unit.hub_proxy._servers import ThreadedServer

    ws_forward.start_tag_forwarding()
    web = FastAPI()
    web.include_router(router)
    server = ThreadedServer(web).start()
    settings = get_instance_settings()
    settings.server_json_path.parent.mkdir(parents=True, exist_ok=True)
    settings.server_json_path.write_text(json.dumps({"port": server.port, "pid": os.getpid()}))
    script = ("import flow_sdk.core.browser_profiles as p; p.app_binary = lambda app, os_name=None: '/bin/' + app\n"
              "from flow_sdk import browsers; print(browsers.create_browser('Burner').id)")
    try:
        done = await asyncio.to_thread(subprocess.run, [sys.executable, "-c", script], capture_output=True, text=True, cwd=ROOT,
                                       env={**os.environ, "FLOWPAD_SKIP_DOTENV": "true"})
        assert done.returncode == 0, done.stderr
        assert done.stdout.strip() in {row.id for row in browsers.list_browsers()} and app() == 1
    finally:
        server.stop()


def test_the_typescript_client_listens_for_the_tag_python_says():
    client = (ROOT / "ts_sdk/src/models/BrowserSpec.ts").read_text()
    assert re.search(r"BROWSERS_CHANGED_TAG = '([^']+)'", client).group(1) == bd.CHANGED_TAG in ws_forward.FORWARDED_TAG_PATTERNS

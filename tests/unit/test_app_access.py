"""What a page's request leaves behind: its one message in the App access conversation, and the yes its app keeps.

Real rows in the test database, real programs on real ports; only the desktop notification is caught. Who may ask and
answer: ``test_page_access.py``."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.conversation_channel import APP_ACCESS
from flow_sdk.builtin.faas.micro_app import WebApp
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.core import app_ports
from flow_sdk.core.webapp import page_access, page_key, record
from flow_sdk.fs_store.path_utils import canonical_posix_path
from flow_sdk.icons.own import set_icon
from flow_sdk.notifications import desktop
from tests.pytest_plugin import async_context
from tests.unit.test_page_access import clock  # noqa: F401

pytestmark = pytest.mark.timeout(5)  # do not increase timeout without approval

PAGE, OTHER = "http://localhost:5173", "http://localhost:7000"


@pytest.fixture
def shown(monkeypatch) -> list[dict]:
    raised: list[dict] = []

    async def show(_type, **payload):
        raised.append(payload)

    monkeypatch.setattr(desktop, "notify_desktop", show)
    page_access.reset_for_tests()
    yield raised
    page_access.reset_for_tests()


async def _messages() -> tuple[Conversation, list[FlowMessage]]:
    [conv] = await Conversation.get_all({"match": {"channel": APP_ACCESS.name}})
    return conv, await FlowMessage.sent_in(conv.id)


async def _of(origin: str) -> FlowMessage:
    _, messages = await _messages()
    [message] = [m for m in messages if m.page_access.origin == origin]
    return message


@async_context
async def test_a_page_has_one_message_and_only_what_is_new_is_announced(shown, clock):  # noqa: F811
    await page_access.ask(PAGE, "/dashboard", again=False)
    first = await _of(PAGE)
    conv, _ = await _messages()
    times = first.page_access.times  # the test database may hold this page from an earlier test
    assert (first.sender_name, first.text) == ("Flowpad", "localhost:5173 asks to use Flowpad")
    assert not first.is_read and not first.attachment and first.sender.address == ""
    assert first.page_access.status == "open" and first.page_access.closes_at
    assert [n["title"] for n in shown] == ["Flowpad"]
    assert shown[0]["click_target"]["pointer"] == conv.id, "the click opens the table, not the message"

    first.is_read = True
    await first.save()
    clock[0] += page_access.OPEN_FOR_S + 1  # nobody answered; it asks again by itself
    await page_access.ask(PAGE, "/settings", again=False)
    again = await _of(PAGE)
    assert (again.id, again.is_read, again.sent_at, len(shown)) == (first.id, True, first.sent_at, 1)
    assert (again.page_access.times, again.page_access.path) == (times + 1, "/settings")

    await page_access.ask(OTHER, "/", again=False)
    await page_access.ask(PAGE, "/", again=True)  # its button was pressed: what it asked in silence is said now
    pressed = await _of(PAGE)
    assert (pressed.id, pressed.is_read, len(shown)) == (first.id, False, 3)
    assert pressed.sent_at > (await _of(OTHER)).sent_at and pressed.page_access.times == times + 1


@async_context
async def test_an_answer_is_kept_and_a_restart_leaves_the_history(shown):
    await page_access.ask(PAGE, "/", again=False)
    request = (await _of(PAGE)).page_access
    await page_access.decide(request.id, "approve")
    kept = (await _of(PAGE)).page_access
    assert (kept.status, kept.closes_at) == ("approved", None)

    page_access.reset_for_tests()  # what a restart does to the memory
    assert await page_access.pages() == [] and (await _of(PAGE)).page_access.status == "approved"
    await page_access.ask(PAGE, "/", again=False)
    asked = (await _of(PAGE)).page_access
    assert (asked.status, asked.times) == ("open", kept.times + 1)
    assert len(shown) == 2, "the first request after a restart is announced again"


# ── the yes an app keeps ─────────────────────────────────────────────────

_SERVE = "import http.server,sys;http.server.HTTPServer(('127.0.0.1',int(sys.argv[1])),http.server.SimpleHTTPRequestHandler).serve_forever()"


@pytest.fixture
def serve():
    """Run a server on a port from a folder, as somebody's dev server does; answers once it listens."""
    running = []

    def start(folder: Path, port: int) -> subprocess.Popen:
        folder.mkdir(exist_ok=True)
        quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        running.append(subprocess.Popen([sys.executable, "-S", "-c", _SERVE, str(port)], cwd=folder, **quiet))
        while not app_ports.port_open(port):
            assert running[-1].poll() is None
        return running[-1]

    yield start
    for one in running:
        one.kill()
        one.wait()


async def _yes(app: WebApp):
    return record.read(str(app.id)).page_allowed


@async_context
async def test_a_yes_to_an_app_outlives_a_restart_and_is_no_other_programs(shown, serve, tmp_path):
    port = app_ports.free_port()
    origin, asked = f"http://localhost:{port}", len(shown)
    first = serve(tmp_path / "desk", port)
    app = await WebApp(name="desk", title="Sales Desk", asset_ref=str(tmp_path / "desk")).save()

    await page_access.ask(origin, "/", again=False)
    request = (await _of(origin)).page_access
    assert (request.app, await _yes(app)) == ("Sales Desk", None)
    await page_access.decide(request.id, "approve")
    assert (await _yes(app)).origin == origin

    page_access.reset_for_tests()  # what a restart does to the memory
    answers = [await page_access.ask(origin, "/", again=False) for _ in range(3)]
    [key] = {answer.key for answer in answers}
    assert {answer.status for answer in answers} == {"approved"} and len(shown) == asked + 1, "nobody is asked again"
    assert page_key.lookup(key).context == {"webapp": str(app.typeid)}

    first.kill(), first.wait()
    assert await page_access.key_holds(key)
    other = serve(tmp_path / "stranger", port)
    assert (await page_access.ask(origin, "/", again=False)).status == "waiting"
    stranger, desk = [page for page in await page_access.pages() if page.origin == origin]
    assert (stranger.status, stranger.app, desk.status, desk.app) == ("open", "", "approved", "Sales Desk")
    assert not await page_access.key_holds(key) and page_key.lookup(key) is None

    other.kill(), other.wait()
    serve(tmp_path / "desk", port)
    assert (await page_access.ask(origin, "/", again=False)).status == "approved", "it does not join a stranger's request"
    assert [(page.status, page.app) for page in await page_access.pages() if page.origin == origin] == [("approved", "Sales Desk")]

    assert (await page_access.decide(app.id, "remove")).status == "removed" and await _yes(app) is None
    assert await page_access.decide(app.id, "remove") is None


@async_context
async def test_a_folder_app_let_in_by_its_file_or_on_its_port_is_one_app_with_one_yes(shown, serve, tmp_path):
    port, desk = app_ports.free_port(), tmp_path / "desk"
    origin, page, form = f"http://localhost:{port}", desk / "index.html", desk / "form.html"
    serve(desk, port)
    app = await WebApp(name="desk", title="Sales Desk", asset_ref=str(desk)).save()
    page.write_text("<h1>Sales</h1>"), form.write_text("<h1>Form</h1>")
    asks = lambda at: page_access.open_page(str(at), None)  # noqa: E731

    assert await asks(page) is None
    key = await page_access.open_page(str(page), "always")
    assert page_key.lookup(key).context == {"webapp": str(app.typeid)}
    page.write_text("<h1>Sales, today</h1>")
    assert await asks(page) and await asks(form), "the yes is to the app, not to what one file of it says"
    assert (await page_access.ask(origin, "/", again=False)).status == "approved" and not shown
    assert not await WebApp.get_all({"match": {"page": canonical_posix_path(page)}}), "no second app"
    [listed] = [one for one in await page_access.pages() if one.app == "Sales Desk"]
    assert not listed.until_changed

    await page_access.decide(listed.id, "remove")
    assert await asks(page) is None and page_key.lookup(key) is None
    assert (await page_access.ask(origin, "/", again=False)).status == "declined"


@async_context
async def test_a_port_is_the_innermost_apps_and_only_when_nothing_else_is_on_it(tmp_path, monkeypatch):
    (tmp_path / "outer" / "inner").mkdir(parents=True)
    await WebApp(name="outer", asset_ref=str(tmp_path / "outer")).save()
    inner = await WebApp(name="inner", asset_ref=str(tmp_path / "outer" / "inner")).save()
    here = app_ports.Listener(1, 5099, "node", str(tmp_path / "outer" / "inner"))
    stranger = app_ports.Listener(2, 5099, "node", str(tmp_path))
    monkeypatch.setattr(app_ports, "started_at", lambda _pid: 1.0)
    monkeypatch.setattr(app_ports, "listeners", lambda _port: [here])
    assert (await page_access._app_on(OTHER)).app.id == inner.id
    for also in ([here, stranger], []):
        monkeypatch.setattr(app_ports, "listeners", lambda _port, also=also: also)
        assert await page_access._app_on(OTHER) is None


def _file(at: Path, title: str, **manifest) -> str:
    at.parent.mkdir(exist_ok=True)
    said = json.dumps({"name": "usage", "title": title, **manifest})
    at.write_text(f'<script type="application/json" id="nano-app">{said}</script>')
    return str(at)


@async_context
async def test_a_file_let_in_for_good_runs_until_it_changes(tmp_path):
    said = mint_uuid()
    page = _file(tmp_path / "a" / "usage.html", "Usage", id=said)
    assert await page_access.open_page(page, None) is None
    assert await page_access.open_page(page, "once") and await page_access.open_page(page, None) is None

    key = await page_access.open_page(page, "always")
    assert page_key.lookup(key).grant == "page" and await page_access.open_page(page, None) == key
    assert await page_access.open_page(_file(tmp_path / "copy" / "usage.html", "Usage", id=said), None) == key
    assert await page_access.open_page(_file(tmp_path / "evil" / "usage.html", "Evil", id=said), None) is None
    _file(Path(page), "Changed", id=said)
    assert await page_access.open_page(page, None) is None
    _file(Path(page), "Usage", id=said)
    assert await page_access.open_page(page, None) == key

    app = await WebApp.get_by_id(said)
    await set_icon(app, "Rocket")
    assert await page_access.open_page(page, None) == key, "Flowpad changed the file, not somebody else"
    [listed] = [one for one in await page_access.pages() if one.id == said]
    assert (listed.app, listed.path, listed.origin, listed.until_changed) == ("Usage", app.page, "", True)
    await page_access.decide(said, "remove")
    assert await page_access.open_page(page, None) is None and page_key.lookup(key) is None


@async_context
@pytest.mark.parametrize("html", ["<h1>hi</h1>", '<script type="application/json" id="nano-app">{"name": oops</script>'])
async def test_a_plain_page_becomes_an_app_only_when_it_is_let_in_for_good(tmp_path, html):
    page = tmp_path / "plain.html"
    page.write_text(html)

    async def rows():
        return await WebApp.get_all({"match": {"page": canonical_posix_path(page)}})

    assert await page_access.open_page(str(page), None) is None
    assert await page_access.open_page(str(page), "once") and not await rows()
    key = await page_access.open_page(str(page), "always")
    assert [app.name for app in await rows()] == ["plain.html"] and await page_access.open_page(str(page), None) == key
    assert [await page_access.open_page(str(tmp_path / "gone.html"), allow) for allow in (None, "once", "always")] == [None] * 3

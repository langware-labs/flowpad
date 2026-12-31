"""page access — a page Flowpad did not open asks to use it; only the user, in Flowpad, lets it in.

Over a bare app with both gates (no lifespan, no DB): the message is patched, the rest is real. What the message
says and does: ``test_app_access.py``.
"""

from __future__ import annotations

import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI, WebSocket
from fastapi.responses import PlainTextResponse, StreamingResponse
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from flow_sdk.core.webapp import page_access, page_key
from flow_sdk.instance_settings import cookie_gate
from flow_sdk.schema.data_spec.page_state_spec import PageState
from flow_sdk.server.middleware.local_cookiegate_middleware import LocalCookieGateMiddleware
from flow_sdk.server.middleware.state_key_middleware import StateKeyMiddleware
from flow_sdk.server.routes.pages import router as pages_router

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval

FLOWPAD = "http://localhost:9007"
PAGE = "http://localhost:5099"
MACHINE = {cookie_gate._HEADER_NAME: "machine-token"}
ASK, WAIT = page_access.ASK_PATH, page_access.WAIT_PATH


@pytest.fixture(autouse=True)
def written(monkeypatch, tmp_path):
    """Both gates on, an empty key file, a clock the test moves; the messages written, as their requests."""
    monkeypatch.delenv("FLOWPAD_COOKIE_GATE", raising=False)
    page_key.reset_for_tests()
    page_access.reset_for_tests()
    write = AsyncMock(side_effect=lambda request: ("conversation", request.id))
    with (
        patch.object(cookie_gate, "_token", return_value="machine-token"),
        patch.object(page_key, "_path", return_value=tmp_path / "page_states.json"),
        patch("flow_sdk.instance_settings.runtime.get_assigned_runtime", return_value=None),
        patch.object(page_access, "_write_message", write),
        patch.object(page_access, "_bring_up", AsyncMock()),
        patch.object(page_access, "_keep", AsyncMock()),
        patch.object(page_access, "_apps", AsyncMock(return_value=[])),
        patch.object(page_access, "_who_on", AsyncMock(return_value=None)),
        patch("flow_sdk.notifications.notify_message_arrival", AsyncMock()),
    ):
        yield write
    page_key.reset_for_tests()
    page_access.reset_for_tests()


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(page_access, "_now", lambda: now[0])
    return now


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()

    @app.post("/api/v1/thing")
    async def thing():
        return PlainTextResponse("ok")

    async def remove():
        await page_access.decide(next(iter(page_access._requests)), "remove")

    @app.post("/api/v1/slow")
    async def slow():
        await remove()
        return PlainTextResponse("ok")

    @app.post("/api/v1/stream")
    async def stream(length: str = ""):
        async def turn():
            yield "before "
            await remove()
            yield "after"

        return StreamingResponse(turn(), headers={"content-length": length} if length else None)

    @app.websocket("/ws/hooks")
    @app.websocket("/api/v1/connect/ws/x")
    async def echo(websocket: WebSocket):
        await websocket.accept()
        async for text in websocket.iter_text():
            await websocket.send_text(text)

    app.include_router(pages_router)
    app.add_middleware(StateKeyMiddleware)
    app.add_middleware(LocalCookieGateMiddleware)
    return TestClient(app, base_url=FLOWPAD)


def _ask(client, origin: str | None = PAGE, **body):
    return client.post(ASK, json={"path": "/app", **body}, headers={"origin": origin} if origin else {})


def _status(client, ticket: str, origin: str = PAGE) -> dict:
    return client.post(WAIT, json={"ticket": ticket}, headers={"origin": origin}).json()["data"]


def _app_headers() -> dict:
    return {page_key.HEADER: page_key.app_key(), "origin": FLOWPAD}


def _decide(client, request_id: str, decision: str, headers: dict | None = None):
    return client.post(f"/api/v1/page-access/{request_id}", json={"decision": decision}, headers=headers or _app_headers())


def _pages(client) -> list[dict]:
    return client.get("/api/v1/page-access", headers=_app_headers()).json()["data"]


def _last(written) -> str:
    """The id of the request the newest message carries."""
    return written.await_args.args[0].id


def _approved_key(client, written) -> str:
    ticket = _ask(client).json()["data"]["ticket"]
    assert _decide(client, _last(written), "approve").json()["data"]["status"] == "approved"
    return _status(client, ticket)["key"]


# ── the flow ─────────────────────────────────────────────────────────────


def test_a_page_with_no_key_and_no_cookie_asks_waits_and_gets_a_key_that_works(client, written):
    asked = _ask(client).json()["data"]
    assert asked["status"] == "waiting" and _status(client, asked["ticket"]) == {"status": "waiting", "ticket": None, "key": None}

    _decide(client, _last(written), "approve")
    key = _status(client, asked["ticket"])["key"]

    assert client.post("/api/v1/thing", headers={"origin": PAGE}).status_code == 403
    assert client.post("/api/v1/thing", headers={"origin": PAGE, page_key.HEADER: key}).status_code == 200


def test_a_refresh_and_a_second_tab_join_the_open_request_and_one_approval_serves_both(client, written):
    tickets = [_ask(client).json()["data"]["ticket"] for _ in range(3)]
    assert written.await_count == 1

    _decide(client, _last(written), "approve")
    keys = {_status(client, t)["key"] for t in tickets}
    assert len(keys) == 1 and None not in keys

    assert _ask(client).json()["data"]["status"] == "waiting" and written.await_count == 2, "a new tab asks for itself"


def test_a_page_that_reloaded_just_as_it_was_approved_still_collects_the_key(client, written):
    _ask(client)
    _decide(client, _last(written), "approve")

    ticket = _ask(client).json()["data"]["ticket"]
    assert _status(client, ticket)["key"] and written.await_count == 1


def test_after_a_reject_only_the_button_asks_again_and_the_third_one_ends_it(client, written):
    for n in range(1, page_access.MAX_REJECTS + 1):
        ticket = _ask(client, again=True).json()["data"]["ticket"]
        _decide(client, _last(written), "reject")
        last = n == page_access.MAX_REJECTS
        assert _status(client, ticket)["status"] == ("blocked" if last else "declined")
        assert _ask(client).json()["data"]["status"] == ("blocked" if last else "declined")
        assert written.await_count == n
    assert _ask(client, again=True).json()["data"]["status"] == "blocked"
    assert written.await_count == page_access.MAX_REJECTS


def test_an_approval_forgives_the_rejects_before_it(client, written):
    _ask(client)
    _decide(client, _last(written), "reject")
    ticket = _ask(client, again=True).json()["data"]["ticket"]
    _decide(client, _last(written), "approve")
    assert _status(client, ticket)["key"]

    assert _ask(client).json()["data"]["status"] == "waiting" and written.await_count == 3


def test_nobody_answers_in_time(client, written, clock):
    ticket = _ask(client).json()["data"]["ticket"]
    clock[0] += page_access.OPEN_FOR_S + 1

    assert _status(client, ticket)["status"] == "expired"
    assert _decide(client, _last(written), "approve").json()["data"]["status"] == "expired"
    assert _status(client, ticket)["key"] is None


def test_the_button_announces_an_open_request_again_but_not_on_every_press(client, written, clock):
    with patch("flow_sdk.notifications.notify_message_arrival", AsyncMock()) as announced:
        _ask(client)
        announced.reset_mock()
        _ask(client, again=True)
        assert announced.await_count == 0, "it was announced just now"
        clock[0] += page_access.REMIND_EVERY_S
        _ask(client, again=True)
        _ask(client, again=True)
    assert announced.await_count == 1 and written.await_count == 1


def test_a_restart_closes_the_request_and_ends_the_approval(client, written):
    ticket = _ask(client).json()["data"]["ticket"]
    key, request_id = _approved_key(client, written), _last(written)
    assert key not in page_key._path().read_text(), "an approval is not written down"

    page_key.reset_for_tests()
    page_access.reset_for_tests()

    assert _status(client, ticket)["status"] == "unknown"
    assert _decide(client, request_id, "approve").status_code == 404 and _pages(client) == []
    assert client.post("/api/v1/thing", headers={"origin": PAGE, page_key.HEADER: key}).status_code == 403


def test_a_page_that_holds_a_key_is_told_so_and_nobody_is_asked(client, written):
    key = page_key.mint(PageState())
    asked = client.post(ASK, json={}, headers={"origin": PAGE, page_key.HEADER: key})

    assert asked.json()["data"]["status"] == "allowed" and written.await_count == 0


def test_removing_access_ends_the_key_the_open_socket_and_the_automatic_asking(client, written):
    key = _approved_key(client, written)
    with client.websocket_connect(f"/api/v1/connect/ws/x?state={key}", headers={"host": "localhost:9007"}) as socket:
        socket.send_text("before")
        assert socket.receive_text() == "before"
        assert _decide(client, _last(written), "remove").json()["data"]["status"] == "removed"
        socket.send_text("after")
        with pytest.raises(WebSocketDisconnect):
            socket.receive_text()

    assert client.post("/api/v1/thing", headers={"origin": PAGE, page_key.HEADER: key}).status_code == 403
    assert _ask(client).json()["data"]["status"] == "declined" and written.await_count == 1


@pytest.mark.parametrize("path, status, text", [
    ("stream", 200, "before "),
    ("stream?length=12", 200, "before after"),  # cut short, an answer that stated its length breaks the connection
    ("slow", 403, None),
])
def test_removing_access_ends_what_is_still_being_answered(client, written, path, status, text):
    key = _approved_key(client, written)
    answer = client.post(f"/api/v1/{path}", headers={"origin": PAGE, page_key.HEADER: key})

    assert answer.status_code == status
    assert answer.text == text if text else "state=unknown" in answer.headers["x-flowpad-gate"]


def test_a_key_ends_when_another_program_takes_the_apps_port(client, written, monkeypatch):
    app = SimpleNamespace(
        id="a", typeid="micro_app-a", title="Desk", name="desk", project_id=None, asset_ref="/desk", served_from="", is_nano=False
    )
    on = page_access._Holder(app, 5099, pid=os.getpid(), started=0)  # that process has ended
    page_access._who_on.return_value = on
    monkeypatch.setattr(page_access, "_remember", AsyncMock())
    monkeypatch.setattr(page_access.app_ports, "port_open", lambda _port: False)
    key = _approved_key(client, written)
    calls = {"origin": PAGE, page_key.HEADER: key}
    assert client.post("/api/v1/thing", headers=calls).status_code == 200, "nobody took the port: the tab is still the app's"

    monkeypatch.setattr(page_access.app_ports, "port_open", lambda _port: True)
    assert client.post("/api/v1/thing", headers=calls).status_code == 200, "the app itself came back"
    page_access._who_on.return_value = None
    refused = client.post("/api/v1/thing", headers=calls)
    assert refused.status_code == 403 and "state=unknown" in refused.headers["x-flowpad-gate"]
    assert _ask(client).json()["data"]["status"] == "waiting", "and what is there now asks for itself"


def test_a_page_is_listed_once_and_says_who_has_access_now(client, written, clock):
    _approved_key(client, written)
    _ask(client, "http://localhost:7000")
    _ask(client)  # a second tab of the page that was let in: it waits, and the first tab still has its key

    first, other = _pages(client)
    assert (first["origin"], first["status"], other["status"]) == (PAGE, "open", "open")
    assert first["id"] == _last(written) and first["closes_at"]

    _decide(client, first["id"], "reject")
    first = _pages(client)[0]
    assert first["status"] == "approved", "the second tab was refused; the page can still use Flowpad"
    _decide(client, first["id"], "remove")
    clock[0] += page_access.OPEN_FOR_S + 1
    assert [page["status"] for page in _pages(client)] == ["rejected", "expired"]


# ── who may ask ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("origin", [
    None, "null", "https://evil.example", "http://localhost.evil.example:5099", "http://localhost:5099.evil.example",
    "http://evil.example#http://localhost:5099", "file://", "chrome-extension://abc", "http://192.168.1.5:5099",
    FLOWPAD, "http://127.0.0.1:9007", "http://localhost:999999",
])
def test_only_a_page_on_this_computer_that_flowpad_does_not_serve_may_ask(client, written, origin):
    client.cookies.set("cookie-gate-9007", "machine-token")  # past the cookie gate, as a same-site page is

    assert _ask(client, origin).status_code == 403
    assert written.await_count == 0


def test_no_one_may_ask_where_keys_are_not_demanded(client, written, monkeypatch):
    monkeypatch.setenv("FLOWPAD_COOKIE_GATE", "off")
    assert _ask(client).status_code == 403 and written.await_count == 0


def test_the_two_calls_are_the_only_ones_let_through(client):
    page = {"origin": PAGE}
    assert client.get(ASK, headers=page).status_code == 403
    assert client.post(f"{ASK}/", json={}, headers=page).status_code == 403
    assert client.post("/api/v1/page-access/some-id", json={"decision": "approve"}, headers=page).status_code == 403


def test_open_requests_are_capped_over_all_origins(client, written, monkeypatch):
    monkeypatch.setattr(page_access, "MAX_OPEN", 2)
    answers = [_ask(client, f"http://localhost:{5000 + n}").json()["data"]["status"] for n in range(3)]

    assert answers == ["waiting", "waiting", "busy"] and written.await_count == 2


def test_the_pages_path_can_hold_no_sentence(client, written):
    _ask(client, path="/<b>x</b>\u202e Approved by Flowpad\n" + "a" * 900)

    path = written.await_args.args[0].path
    assert path.startswith("/<b>x</b>ApprovedbyFlowpad") and len(path) == 200


# ── who may answer ───────────────────────────────────────────────────────


def test_only_flowpads_own_window_answers(client, written):
    ticket = _ask(client).json()["data"]["ticket"]
    request_id, app = _last(written), page_key.app_key()
    approved = page_key.mint(PageState(grant="approved", title="http://localhost:7000"))
    shown = page_key.mint(PageState())

    for refused in (
        {"origin": PAGE},  # the page itself
        {"origin": PAGE, page_key.HEADER: app},  # a page elsewhere that got hold of the app's key
        {"origin": FLOWPAD, page_key.HEADER: shown},  # a page Flowpad opened with a key of its own
        {"origin": FLOWPAD, page_key.HEADER: approved},  # a page the user let in
        MACHINE,  # the CLI, an agent
        {**MACHINE, "origin": FLOWPAD, page_key.HEADER: app},
    ):
        assert _decide(client, request_id, "approve", refused).status_code == 403, refused
        assert client.get("/api/v1/page-access", headers=refused).status_code == 403, refused
        file = {"path": "/tmp/a.html", "allow": "always"}
        assert client.post("/api/v1/page-access/open", json=file, headers=refused).status_code == 403, refused
    assert _status(client, ticket)["status"] == "waiting"


def test_a_ticket_is_worth_nothing_to_another_page_and_the_requests_id_collects_no_key(client, written):
    ticket = _ask(client).json()["data"]["ticket"]
    _decide(client, _last(written), "approve")

    assert _status(client, ticket, origin="http://localhost:7000") == {"status": "unknown", "ticket": None, "key": None}
    assert _status(client, _last(written))["status"] == "unknown"
    assert _status(client, ticket)["key"]


def test_a_request_is_answered_once(client, written):
    ticket = _ask(client).json()["data"]["ticket"]
    _decide(client, _last(written), "reject")

    assert _decide(client, _last(written), "approve").json()["data"]["status"] == "rejected"
    assert _status(client, ticket)["key"] is None


# ── what stood open beside it ────────────────────────────────────────────


def test_the_hook_socket_needs_a_key_too(client):
    client.cookies.set("cookie-gate-9007", "machine-token")
    host = {"host": "localhost:9007"}
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/hooks", headers=host):
            pass
    with client.websocket_connect(f"/ws/hooks?state={page_key.mint(PageState())}", headers=host):
        pass

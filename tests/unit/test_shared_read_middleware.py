"""``SharedReadMiddleware`` -- pages that ask the same thing at the same moment get one answer, never an old one."""

import asyncio

import pytest
from httpx import ASGITransport, AsyncClient
from starlette.applications import Starlette
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

from flow_sdk.db.changes import change_count
from flow_sdk.server.middleware.shared_read_middleware import SharedReadMiddleware, _telling

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval


class Server:
    """Counts the reads that ran; each is held until ``go``, and answers with what was stored when it started."""

    def __init__(self) -> None:
        self.ran, self.stored, self.go = 0, "old", asyncio.Event()
        routes = [Route("/api/{kind}", self.read), Route("/api/save", self.save, methods=["POST"])]
        shared = SharedReadMiddleware(Starlette(routes=routes))

        async def gated(scope, receive, send):  # the key StateKeyMiddleware accepted, wherever the page sent it
            key = dict(scope["headers"]).get(b"referer")
            await shared({**scope, "state": {"page_state_key": key}}, receive, send)

        self.app = gated

    async def read(self, request):
        self.ran += 1
        stored, kind = self.stored, request.path_params["kind"]
        await self.go.wait()
        if kind == "stream":
            return StreamingResponse(iter([b"{}"]), media_type="application/json")
        headers = {"Vary": "Cookie"} if kind == "by-cookie" else None
        return JSONResponse({"stored": stored}, status_code=500 if kind == "broken" else 200, headers=headers)

    async def save(self, _request):
        self.stored = "new"
        return JSONResponse({})

    async def ask(self, path="/api/tabs", method="GET", **headers):
        page = {"X-Flow-Caller": f"/dock/{id(headers)}", "Cookie": f"browser={id(headers)}", **headers}
        async with AsyncClient(transport=ASGITransport(app=self.app), base_url="http://t") as c:
            return await c.request(method, path, headers={k: v for k, v in page.items() if v is not None})

    async def ask_together(self, *asks: dict):
        tasks = [asyncio.create_task(self.ask(**ask)) for ask in asks]
        await asyncio.sleep(0.05)  # all of them have arrived
        self.go.set()
        return await asyncio.gather(*tasks)


async def test_pages_asking_together_get_one_answer():
    server = Server()
    answers = await server.ask_together(*[{}] * 5)
    assert server.ran == 1
    assert [a.json() for a in answers] == [{"stored": "old"}] * 5
    await server.ask()
    assert server.ran == 2  # an answer is shared while it is being made, never kept


async def test_a_page_that_asks_after_a_change_is_not_answered_from_before_it():
    server = Server()
    before = asyncio.create_task(server.ask())
    await asyncio.sleep(0.02)
    await server.ask("/api/save", "POST")
    after = await server.ask_together({}, {})
    assert (await before).json() == {"stored": "old"}
    assert [a.json() for a in after] == [{"stored": "new"}] * 2
    assert server.ran == 2


@pytest.mark.parametrize(
    "asks",
    [
        [{"path": "/api/tabs?a=1"}, {"path": "/api/tabs?a=2"}],
        [{"X-Flowpad-State": "page-one"}, {"X-Flowpad-State": "page-two"}],
        [{"Referer": "http://t/a?state=one"}, {"Referer": "http://t/b?state=two"}],
        [{"X-Flow-Caller": None}, {"X-Flow-Caller": None}],  # a CLI or an agent
        [{"path": "/api/by-cookie"}] * 2,  # browser-setup/whoami
        [{"path": "/api/stream"}] * 2,
        [{"path": "/api/broken"}] * 2,
    ],
    ids=["other-query", "other-page-key", "key-in-referer", "not-a-page", "by-cookie", "stream", "failure"],
)
async def test_each_runs_its_own(asks):
    server = Server()
    answers = await server.ask_together(*asks)
    assert server.ran == 2
    assert all(a.content for a in answers)


async def test_a_page_that_leaves_does_not_take_the_answer_with_it():
    server = Server()
    first = asyncio.create_task(server.ask())
    await asyncio.sleep(0.02)
    second = asyncio.create_task(server.ask())
    await asyncio.sleep(0.02)
    first.cancel()
    server.go.set()
    assert (await second).json() == {"stored": "old"}


async def test_what_the_server_tells_a_page_counts_as_a_change_but_terminal_output_does_not():
    async def send(_message):
        pass

    told, start = _telling(send), change_count()
    await told({"type": "websocket.send", "text": '{"content": {"message_type": "pty_output_msg"}}'})
    assert change_count() == start
    await told({"type": "websocket.send", "text": '{"message_type": "data_op_msg"}'})
    assert change_count() == start + 1


async def test_a_database_write_counts_as_a_change_and_a_read_does_not(initialize_test_db):
    from sqlalchemy import text

    from flow_sdk.db import get_db_driver, session

    await get_db_driver().open()
    start = change_count()
    async with session(write=False) as s:
        await s.execute(text("SELECT count(*) FROM entities"))
    assert change_count() == start
    async with session() as s:
        await s.execute(text("UPDATE entities SET uname = uname WHERE id = 'none'"))
    assert change_count() > start

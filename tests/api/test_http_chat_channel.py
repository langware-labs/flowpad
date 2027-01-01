"""A deployment's ``chat`` endpoint is an HTTP message channel — over the real app, a mock worker.

``POST v1/chat/completions`` → the request is a message on the deployment's ``http_chat`` channel
(``server/routes/service_channel.py``) → the deployment's loop (:func:`serve`, run here as a task in
place of its process) answers it through the one turn engine → the reply the channel records is the
response. These pin what a client relies on: a completion, a conversation that continues in one
process, a conversation that is its caller's own, and a request nobody answers yet.
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import time

import pytest

from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.agent_serve import AgentServer, answered_sources, ensure_chat_channel, serve, stop_serving
from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.builtin.service_endpoint import ServiceEndpoint
from flow_sdk.builtin.source_item import SourceItem
from flow_sdk.server.service_proxy import CALLER_HEADER, GATE_HEADER, sign_caller
from tests.utils.mock_worker import MockDriver

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval

GATE = "gate-secret-for-chat-tests"


@pytest.fixture
def worker(monkeypatch, tmp_path):
    driver = MockDriver(tmp_path / "mock-transcripts")
    monkeypatch.setattr("flow_sdk.builtin.agentic_process.agentic_process.get_driver", lambda _t: driver)
    return driver


@pytest.fixture
async def deployed(worker, user, tmp_path):
    """An agent launched here: its project's running local deployment and its chat channel — its loop a task."""
    from tests.unit.agent._seed import seed_project

    project = await seed_project(tmp_path / "chat-project")
    agent = Agent(
        name=f"chat-agent-{time.monotonic_ns()}",
        worker_type="claude",
        system_prompt="Answer briefly.",
        project_id=str(project.id),
    )
    await agent.save()
    deployment = await agent.run_locally()
    chat = await ServiceEndpoint.find_existing(str(deployment.typeid), "chat")
    loop = asyncio.create_task(serve(agent, deployment, poll_every=0.05))
    yield agent, deployment, chat
    await stop_serving(loop)  # between cycles, as the process's own SIGTERM does — never a bare cancel
    await agent.delete()


def _url(endpoint, path: str) -> str:
    return f"/api/v1/graph/service_endpoint/{endpoint.id}/service/{path}"


def _ask(text: str, **extra) -> dict:
    return {"model": "agent", "messages": [{"role": "user", "content": text}], **extra}


async def test_launching_here_makes_a_running_deployment_with_a_chat_channel(deployed):
    agent, deployment, chat = deployed
    assert deployment.serving and deployment.is_local
    assert chat.name == "chat" and chat.protocol.spec_kind == "api.chat.openai" and chat.backend.type == "channel"
    channel = await DataSource.get_by_id(chat.backend.data_source_id)
    assert str(channel.owner) == str(agent.typeid) and channel.answer_place == deployment.id
    assert [s.id for s in await answered_sources(agent, deployment)] == [channel.id], "the loop answers its chat"
    again = await ensure_chat_channel(agent, deployment)
    assert again.id == chat.id and again.backend.data_source_id == channel.id, "idempotent"


async def test_a_completion_is_the_agents_reply_on_the_channel(deployed, bootstrapped_client, worker):
    _agent, _deployment, chat = deployed
    resp = await bootstrapped_client.post(_url(chat, "v1/chat/completions"), json=_ask("hello there"))

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["object"] == "chat.completion"
    assert body["choices"][0]["message"]["content"].startswith("Mock reply")
    assert resp.headers["X-Flowpad-Conversation"] == body["flowpad"]["conversation_id"]
    assert worker.received_messages == ["hello there"]
    rows = await SourceItem.get_all({"data_source_id": chat.backend.data_source_id})
    assert sorted(r.body.startswith("Mock reply") for r in rows) == [False, True], "the request and its reply, both on the channel"


async def test_a_conversation_continues_in_one_process(deployed, bootstrapped_client, worker):
    _agent, deployment, chat = deployed
    first = (await bootstrapped_client.post(_url(chat, "v1/chat/completions"), json=_ask("one"))).json()
    conversation = first["flowpad"]["conversation_id"]
    second = await bootstrapped_client.post(
        _url(chat, "v1/chat/completions"), json=_ask("two", metadata={"conversation_id": conversation})
    )
    assert second.status_code == 200 and second.json()["flowpad"]["conversation_id"] == conversation
    assert worker.received_messages == ["one", "two"]
    assert len(await AgenticProcess.local_rows({"match": {"deployment_id": deployment.id}})) == 1


async def test_a_conversation_belongs_to_its_caller(deployed, bootstrapped_client, monkeypatch):
    import flow_sdk.instance_settings.cookie_gate as gate

    _agent, deployment, chat = deployed
    monkeypatch.setattr(gate, "get_cookie_gate", lambda: GATE)
    # The hub's hop: through the armed door with the secret, naming the caller it vouches for.
    dana = {GATE_HEADER: GATE, CALLER_HEADER: sign_caller("user-dana", GATE, now=int(time.time()))}
    lee = {GATE_HEADER: GATE, CALLER_HEADER: sign_caller("user-lee", GATE, now=int(time.time()))}

    first = (await bootstrapped_client.post(_url(chat, "v1/chat/completions"), json=_ask("mine"), headers=dana)).json()
    same_id = {"conversation_id": first["flowpad"]["conversation_id"]}
    other = await bootstrapped_client.post(_url(chat, "v1/chat/completions"), json=_ask("also mine?", metadata=same_id), headers=lee)

    assert other.status_code == 200
    assert len(await AgenticProcess.local_rows({"match": {"deployment_id": deployment.id}})) == 2, "lee is not in dana's session"


async def test_a_streamed_completion_and_the_history_read_from_the_channel(deployed, bootstrapped_client):
    """What the app's chat panel (``AgentChat``) speaks: SSE chunks, then the conversation so far."""
    import json

    _agent, _deployment, chat = deployed
    resp = await bootstrapped_client.post(_url(chat, "v1/chat/completions"), json=_ask("stream it", stream=True))
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/event-stream")
    events = [line[len("data: "):] for line in resp.text.splitlines() if line.startswith("data: ")]
    assert events[-1] == "[DONE]"
    chunks = [json.loads(e) for e in events[:-1]]
    assert "".join(c["choices"][0]["delta"].get("content", "") for c in chunks).startswith("Mock reply")
    conversation = chunks[0]["flowpad"]["conversation_id"]

    history = (await bootstrapped_client.get(_url(chat, f"v1/conversations/{conversation}"))).json()
    assert [m["role"] for m in history["messages"]] == ["user", "assistant"]
    assert history["messages"][0]["content"] == "stream it"


async def test_the_model_list_names_the_endpoint(deployed, bootstrapped_client):
    _agent, _deployment, chat = deployed
    resp = await bootstrapped_client.get(_url(chat, "v1/models"))
    assert resp.status_code == 200 and resp.json()["data"][0]["id"] == f"endpoint-{chat.id}"


async def test_an_empty_message_is_refused(deployed, bootstrapped_client):
    _agent, _deployment, chat = deployed
    resp = await bootstrapped_client.post(
        _url(chat, "v1/chat/completions"), json={"model": "agent", "messages": [{"role": "user", "content": "  "}]}
    )
    assert resp.status_code == 400


async def test_a_chat_endpoint_has_no_direct_address(deployed, bootstrapped_client):
    _agent, _deployment, chat = deployed
    resp = await bootstrapped_client.get(f"/api/v1/graph/service_endpoint/{chat.id}/direct-url")
    assert resp.status_code == 409


async def test_with_no_loop_running_the_request_says_no_reply_yet(worker, user, bootstrapped_client, monkeypatch):
    """Nobody drains the channel: the caller hears so at the deadline; the message stays for the loop."""
    import flow_sdk.server.routes.service_channel as route

    monkeypatch.setattr(route, "REPLY_DEADLINE_SECONDS", 0.3)
    agent = Agent(name=f"idle-agent-{time.monotonic_ns()}", worker_type="claude")
    await agent.save()
    try:
        deployment = await agent.run_locally()
        chat = await ServiceEndpoint.find_existing(str(deployment.typeid), "chat")
        resp = await bootstrapped_client.post(_url(chat, "v1/chat/completions"), json=_ask("anyone?"))
        assert resp.status_code == 504 and resp.json()["error"]["type"] == "no_reply_yet"
        (waiting,) = await SourceItem.get_all({"data_source_id": chat.backend.data_source_id})
        assert waiting.body == "anyone?"
    finally:
        await agent.delete()


async def test_asking_about_a_message_whose_turn_failed_says_so_at_once(worker, user, bootstrapped_client, monkeypatch):
    """The loop never re-runs a failed turn, so a caller waiting on its reply would wait out a 504 on
    every ask. It hears ``turn_failed`` instead -- the cue to tell the person, who decides to resend."""
    import flow_sdk.server.routes.service_channel as route
    from flow_sdk.builtin.agent_serve import FAILED, TURNS, turn_key
    from flow_sdk.builtin.agentic_process import AgenticProcess

    monkeypatch.setattr(route, "REPLY_DEADLINE_SECONDS", 0.3)
    agent = Agent(name=f"failed-turn-{time.monotonic_ns()}", worker_type="claude")
    await agent.save()
    try:
        deployment = await agent.run_locally()
        chat = await ServiceEndpoint.find_existing(str(deployment.typeid), "chat")
        ask = {"text": "do the thing", "message_id": "wamid.BROKEN"}
        first = await bootstrapped_client.post(f"/api/v1/graph/agent/{agent.id}/ask", json=ask)
        assert first.status_code == 504, first.text
        conversation_id = first.json()["data"]["conversation_id"]
        (item,) = await SourceItem.get_all({"data_source_id": chat.backend.data_source_id})
        session = AgenticProcess(name="session", deployment_id=deployment.id,
                                 context_data={TURNS: {turn_key(item): {"status": FAILED, "text": ""}}})
        await session.save()

        again = await bootstrapped_client.post(
            f"/api/v1/graph/agent/{agent.id}/ask", json={**ask, "conversation_id": conversation_id}
        )

        assert again.status_code == 422, again.text
        assert again.json()["data"]["type"] == "turn_failed"
    finally:
        await agent.delete()


SHORT_DEADLINE_SECONDS = 0.3
OTHER_SESSIONS = 30


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.loop_entity_builds.rules: FAILING? read this tag's rules first;
#       find the turn's session in SQL
# flowpad:endcapsule tag
@pytest.mark.parametrize(
    "message_id",
    ["wamid.BROKEN-READS", "הודעה-1", 'say "hi"', "back\\slash"],
    ids=["plain", "non-ascii", "quote", "backslash"],
)
async def test_the_failed_turn_check_builds_only_the_sessions_holding_the_turn(
    worker, user, bootstrapped_client, monkeypatch, message_id
):
    """While a caller waits, the failed-turn check runs on every look (once a second). SQL finds the sessions
    whose turn records name the asked message's turn -- not every session the deployment ever had: on the
    Q box that was 787 sessions built per look, 94 s of loop stalls (FLOWPAD-2438).
    Counted, not timed: the sessions built do not grow with the deployment's other sessions.
    The turn is found whatever characters the caller's message id holds: the row stores it JSON-escaped."""
    import flow_sdk.server.routes.service_channel as route
    from flow_sdk.builtin.agent_serve import DONE, FAILED, TURNS, turn_key
    from flow_sdk.db import get_db_driver

    monkeypatch.setattr(route, "REPLY_DEADLINE_SECONDS", SHORT_DEADLINE_SECONDS)
    agent = Agent(name=f"failed-turn-reads-{time.monotonic_ns()}", worker_type="claude")
    await agent.save()
    try:
        deployment = await agent.run_locally()
        chat = await ServiceEndpoint.find_existing(str(deployment.typeid), "chat")
        ask = {"text": "do the thing", "message_id": message_id}
        first = await bootstrapped_client.post(f"/api/v1/graph/agent/{agent.id}/ask", json=ask)
        assert first.status_code == 504, first.text
        (item,) = await SourceItem.get_all({"data_source_id": chat.backend.data_source_id})
        await AgenticProcess(
            name="session",
            deployment_id=deployment.id,
            context_data={TURNS: {turn_key(item): {"status": FAILED, "text": ""}}},
        ).save()
        for i in range(OTHER_SESSIONS):
            await AgenticProcess(
                name=f"other-{i}",
                deployment_id=deployment.id,
                context_data={TURNS: {f"another-turn-{i}": {"status": DONE, "text": "answered"}}},
            ).save()

        driver = get_db_driver()
        original = driver._schema_to_entity
        built = collections.Counter()

        def counting(schema, *args, **kwargs):
            built[schema.type] += 1
            return original(schema, *args, **kwargs)

        monkeypatch.setattr(driver, "_schema_to_entity", counting)
        again = await bootstrapped_client.post(
            f"/api/v1/graph/agent/{agent.id}/ask",
            json={**ask, "conversation_id": first.json()["data"]["conversation_id"]},
        )

        assert again.status_code == 422, again.text
        assert again.json()["data"]["type"] == "turn_failed"
        assert built[AgenticProcess.get_type()] < OTHER_SESSIONS
    finally:
        await agent.delete()


async def test_the_supervisor_makes_the_chat_of_a_running_deployment(worker, user):
    """In the test tier the supervisor starts no process, but a running deployment still gets its chat."""
    agent = Agent(name=f"served-agent-{time.monotonic_ns()}", worker_type="claude")
    await agent.save()
    try:
        deployment = await agent.deploy("local")
        deployment.serving = True
        await deployment.save()
        await AgentServer(run_processes=False).reconcile()
        chat = await ServiceEndpoint.find_existing(str(deployment.typeid), "chat")
        assert chat is not None and chat.backend.type == "channel"
    finally:
        await agent.delete()


async def test_a_deployment_starts_when_another_placement_of_its_agent_holds_a_chat_channel(worker, user):
    """FLOWPAD-2258: the agent's other placement on this machine already holds ``<agent> chat``. That channel
    is not this deployment's to adopt, so it gets a chat channel of its own — and so starts."""
    from flow_sdk.builtin.agent_serve import deployment_chat_driver
    from flow_sdk.builtin.deployment import Deployment

    agent = Agent(name=f"two-places-{time.monotonic_ns()}", worker_type="claude")
    await agent.save()
    try:
        other = Deployment(name="other-place", parent_type_id=str(agent.typeid),
                           target={"provider": "e2b", "scope": "machine", "location": "other"})
        await other.save()
        driver = deployment_chat_driver()
        held = driver.create_source(driver.create_config(deployment_id=other.id), name=f"{agent.name} chat",
                                    owner=agent.typeid, answer_place=other.id)
        await held.save()

        deployment = await agent.deploy("local")
        deployment.serving = True
        await deployment.save()
        await AgentServer(run_processes=False).reconcile()

        chat = await ServiceEndpoint.find_existing(str(deployment.typeid), "chat")
        assert chat is not None and chat.backend.data_source_id != str(held.id)
        assert (await DataSource.get_by_id(held.id)).answer_place == str(other.id)
    finally:
        await agent.delete()


async def test_a_box_reports_an_agent_placements_chat(deployed, bootstrapped_client):
    """The hub names the project deployment whose main agent this is; the box answers with its chat."""
    agent, _deployment, chat = deployed

    resp = await bootstrapped_client.post(
        f"/api/v1/graph/project/{agent.project_id}/expose-endpoints", json={"deployment_typeid": chat.parent_type_id}
    )

    assert resp.status_code == 200, resp.text
    assert [e["id"] for e in resp.json()["data"]["endpoints"]] == [chat.id]


async def test_ask_is_one_message_and_its_answer_continuing_one_conversation(deployed, bootstrapped_client, worker):
    """``POST agent/<id>/ask`` — what a hub calls on the box it placed the agent on: the message lands on
    the agent's own chat channel and the loop's answer comes back in the ordinary envelope."""
    agent, _deployment, _chat = deployed
    first = await bootstrapped_client.post(f"/api/v1/graph/agent/{agent.id}/ask", json={"text": "hello there"})
    assert first.status_code == 200, first.text
    data = first.json()["data"]
    assert data["answer"].startswith("Mock reply") and data["conversation_id"]

    again = await bootstrapped_client.post(
        f"/api/v1/graph/agent/{agent.id}/ask", json={"text": "and again", "conversation_id": data["conversation_id"]}
    )
    assert again.status_code == 200, again.text
    assert again.json()["data"]["conversation_id"] == data["conversation_id"]
    assert worker.received_messages == ["hello there", "and again"]


async def test_asking_again_with_the_message_id_is_the_same_message_answered_once(deployed, bootstrapped_client, worker):
    """A hub re-asks after a 504 with its own message id: the channel holds ONE message, the agent runs one
    turn, and the re-ask gets that turn's answer -- not a second copy answered (or refused) again."""
    agent, _deployment, chat = deployed
    ask = {"text": "only once", "message_id": "wamid.ONE"}
    first = await bootstrapped_client.post(f"/api/v1/graph/agent/{agent.id}/ask", json=ask)
    assert first.status_code == 200, first.text
    conversation_id = first.json()["data"]["conversation_id"]

    again = await bootstrapped_client.post(
        f"/api/v1/graph/agent/{agent.id}/ask", json={**ask, "conversation_id": conversation_id}
    )

    assert again.status_code == 200, again.text
    assert again.json()["data"]["answer"] == first.json()["data"]["answer"]
    assert worker.received_messages == ["only once"]
    asked = [i for i in await SourceItem.get_all({"data_source_id": chat.backend.data_source_id}) if i.body == "only once"]
    assert len(asked) == 1


async def test_ask_refuses_no_text_and_a_disabled_agent(deployed, bootstrapped_client):
    agent, _deployment, _chat = deployed
    empty = await bootstrapped_client.post(f"/api/v1/graph/agent/{agent.id}/ask", json={"text": "  "})
    assert empty.status_code == 400
    agent.enabled = False
    await agent.save()
    off = await bootstrapped_client.post(f"/api/v1/graph/agent/{agent.id}/ask", json={"text": "hi"})
    assert off.status_code == 409 and "disabled" in off.text


async def _asgi_stream(path: str, body: dict, on_body):
    """POST *body* to the real app over raw ASGI — each body chunk handed to *on_body* as it is SENT,
    which an httpx ``ASGITransport`` cannot show (it buffers the whole response)."""
    import json

    from flow_sdk.server.app import app

    raw = json.dumps(body).encode()
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
             "headers": [(b"host", b"testserver"), (b"content-type", b"application/json"),
                         (b"content-length", str(len(raw)).encode())],
             "client": ("127.0.0.1", 1), "server": ("testserver", 80)}
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": raw, "more_body": False}
        await asyncio.Event().wait()  # the client never disconnects mid-turn

    async def send(message):
        if message["type"] == "http.response.body" and message.get("body"):
            on_body(message["body"].decode())

    await app(scope, receive, send)


async def test_a_streamed_completion_answers_before_the_reply_is_recorded(worker, user, bootstrapped_client):
    """A turn outlasts any idle-read timeout between caller and box (the desktop's hub proxy gives up
    after 30s of silence → ``offline``). So a stream opens at once — its first chunk is on the wire
    before the agent has replied — and the reply follows in the same stream once recorded."""
    import json

    agent = Agent(name=f"slow-agent-{time.monotonic_ns()}", worker_type="claude", system_prompt="Answer briefly.")
    await agent.save()
    deployment = await agent.run_locally()
    chat = await ServiceEndpoint.find_existing(str(deployment.typeid), "chat")
    chunks: list[tuple[float, str]] = []
    loop_started: list[float] = []

    async def answer_later():  # the deployment's loop gets to the message only after the caller is listening
        while not chunks:
            await asyncio.sleep(0.05)
        loop_started.append(time.monotonic())
        return asyncio.create_task(serve(agent, deployment, poll_every=0.05))

    later = asyncio.create_task(answer_later())
    try:
        with contextlib.suppress(TimeoutError):  # a silent stream never ends: nobody answers what never asked
            await asyncio.wait_for(_asgi_stream(_url(chat, "v1/chat/completions"), _ask("take your time", stream=True),
                                                lambda b: chunks.append((time.monotonic(), b))), timeout=15)
    finally:
        if later.done():
            await stop_serving(later.result())
        else:
            later.cancel()
        await agent.delete()

    assert loop_started, "the stream sent nothing until the reply was recorded"
    first_at, first = chunks[0]
    assert first_at <= loop_started[0] and '"role": "assistant"' in first
    text = "".join(b for _, b in chunks)
    events = [line[len("data: "):] for line in text.splitlines() if line.startswith("data: ")]
    assert events[-1] == "[DONE]"
    content = "".join(json.loads(e)["choices"][0]["delta"].get("content", "") for e in events[:-1])
    assert content.startswith("Mock reply")


async def test_a_finished_chat_turn_leaves_its_run_stopped_not_running(deployed, bootstrapped_client, worker):
    """A headless turn's run rests once it answers (``ready.done``), and the next message still continues
    the same process. It used to stay working forever on the deployment."""
    _agent, deployment, chat = deployed
    first = (await bootstrapped_client.post(_url(chat, "v1/chat/completions"), json=_ask("one"))).json()
    conversation = first["flowpad"]["conversation_id"]

    async def settled() -> list[str]:
        for _ in range(100):
            statuses = [p.status for p in await deployment.runs()]
            if statuses and not {ss.STARTING, ss.WORKING} & set(statuses):
                return statuses
            await asyncio.sleep(0.05)
        return statuses

    assert await settled() == [ss.READY_DONE]
    second = await bootstrapped_client.post(
        _url(chat, "v1/chat/completions"), json=_ask("two", metadata={"conversation_id": conversation})
    )
    assert second.status_code == 200 and second.json()["choices"][0]["message"]["content"].startswith("Mock reply")
    assert worker.received_messages == ["one", "two"]
    assert await settled() == [ss.READY_DONE], "one process, settled again after its second turn"

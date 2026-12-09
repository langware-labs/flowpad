"""``flow conversation new|send --task`` — an agent opens a task for a person: the task goes to them,
the message carries it, and the conversation becomes the task's conversation (hub faked)."""

from __future__ import annotations

import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.builtin.task import Task
from tests.utils.mock_behaviors import flow_runner

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval

GRAPH = "/api/v1/graph"


@pytest.fixture
async def flow(bootstrapped_client, hub_faked, monkeypatch):
    """``flow(argv)`` — the real CLI as a session of this instance, signed in to the faked hub."""
    monkeypatch.setattr("flow_sdk.instance_settings.privacy_mode.is_local_mode", lambda: False)
    monkeypatch.setattr("flow_sdk.app.actions.notification_action.is_logged_in", lambda: True)
    run = flow_runner(bootstrapped_client, monkeypatch)
    session = await AgenticProcess(name="session", visible=False, pty_mode=False).save()

    async def call(argv: list[str]) -> dict:
        return await run(session, ["conversation", *argv])

    return call


async def _conversation_with(client, *emails: str) -> str:
    projects = (await client.get(f"{GRAPH}/project")).json()["data"]
    project_id = next(p for p in projects if p.get("uname") == "local")["id"]
    members = [{"email": e, "name": e.split("@")[0].title()} for e in emails]
    resp = await client.post(f"{GRAPH}/conversation-create", json={"project_id": project_id, "members": members})
    assert resp.json().get("status") == "SUCCESS", resp.text
    conversation_id = resp.json()["data"]["conversation_id"]
    conversation = await Conversation.get_one({"id": conversation_id})
    conversation.remote = True  # on the hub: a send into a computer-only conversation is refused (LOCAL_ONLY)
    await conversation.save()
    return conversation_id


async def _assert_task_rides_the_message(sent: dict, *, owner: str, title: str, text: str) -> None:
    assert sent["exit_code"] == 0, sent
    task = await Task.get_one({"id": sent["task_id"]})
    assert (task.title, task.assignee, task.remote) == (title, owner, True)
    await task.expand_blobs()
    assert task.description == text
    assert task.origin_conversation == sent["conversation_id"]
    message = await FlowMessage.get_one({"id": sent["flow_message_id"]})
    chip = f"task-{task.id}"
    assert chip in [str(r) for r in message.shared_context_entities or []], "the receiver finds the task by this ref"
    assert chip in [a.data for a in message.attachment], "the chip the bubble shows"


async def test_send_task_gives_it_to_the_only_other_person(flow, bootstrapped_client):
    cid = await _conversation_with(bootstrapped_client, "frank@example.com")
    sent = await flow(["send", cid, "Please review the pricing page", "--task", "Review pricing (send)"])
    await _assert_task_rides_the_message(
        sent, owner="frank@example.com", title="Review pricing (send)", text="Please review the pricing page"
    )


async def test_new_conversation_with_a_task(flow):
    sent = await flow(
        ["new", "bob@x.com", "Can you take this?", "--title", "Pricing", "--task", "Review pricing (new)"]
    )
    await _assert_task_rides_the_message(
        sent, owner="bob@x.com", title="Review pricing (new)", text="Can you take this?"
    )
    assert sent["invited"] == ["bob@x.com"]


async def test_several_people_need_a_named_owner(flow, bootstrapped_client):
    cid = await _conversation_with(bootstrapped_client, "frank@example.com", "gina@example.com")
    refused = await flow(["send", cid, "Who takes it?", "--task", "Gina's review"])
    assert refused["exit_code"] == 2 and refused["error_code"] == "AMBIGUOUS", refused
    assert "frank@example.com" in refused["error"] and "gina@example.com" in refused["error"]
    assert await Task.get_all({"title": "Gina's review"}) == [], "a refused send leaves no task behind"

    sent = await flow(["send", cid, "Gina, yours", "--task", "Gina's review", "--task-owner", "gina"])
    await _assert_task_rides_the_message(sent, owner="gina@example.com", title="Gina's review", text="Gina, yours")


async def test_signed_out_is_refused_before_anything_is_written(flow, bootstrapped_client, monkeypatch):
    cid = await _conversation_with(bootstrapped_client, "frank@example.com")
    monkeypatch.setattr("flow_sdk.cli.auth.hub_login.hub_auth_available", lambda: False)
    refused = await flow(["send", cid, "Please review", "--task", "Never opened"])
    assert refused["exit_code"] == 7 and refused["error_code"] == "AUTH_REQUIRED", refused
    assert await Task.get_all({"title": "Never opened"}) == []
    assert (await bootstrapped_client.get(f"{GRAPH}/conversation/{cid}")).json()["data"]["message_count"] == 0

"""Inbound mail runs through the owning Agent's launch bundle, on its placement's turn engine."""

from __future__ import annotations

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.agent_serve import Turn, TurnEngine, _grant, answer, stamp_turn, turns_of
from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.builtin.message_thread import MessageThread
from flow_sdk.builtin.source_item import SourceItem
from flow_sdk.responses.response import ApiFailResponse
from flow_sdk.stream_inbox.projection import channel_of, thread_key_for

pytestmark = pytest.mark.asyncio


async def _agent(name: str) -> Agent:
    agent = Agent(
        name=name,
        system_prompt="Answer as the formal mail agent.",
        worker_type="claude",
        model="haiku",
        permission_mode="bypassPermissions",
    )
    await agent.save()
    return agent


async def test_mail_process_uses_agent_deployment_bundle_and_is_reused(mail_db, tmp_path):
    agent = await _agent(f"mail-runtime-{mint_uuid()[:8]}")
    conversation_id = mint_uuid()

    engine = TurnEngine(agent, await agent.local_deployment(), workdir=str(tmp_path))
    first = await engine.process_for(f"conversation-{conversation_id}")
    second = await engine.process_for(f"conversation-{conversation_id}")

    assert second.id == first.id
    assert first.target_typeid_str == f"conversation-{conversation_id}"
    assert first.deployment_id
    assert first.workdir == str(tmp_path)
    assert first.visible is False
    assert first.pty_mode is False
    assert first.context_data["instructions"].startswith(agent.system_prompt)
    assert first.cli_config == agent.to_agent_options().to_json()
    assert len(await AgenticProcess.get_all({"deployment_id": first.deployment_id})) == 1


async def test_prompt_refusal_is_checked_before_reply_capture(mail_db, monkeypatch):
    agent = await _agent(f"mail-prompt-fail-{mint_uuid()[:8]}")
    source = DataSource(
        name="Agent mailbox",
        provider="cloud_email",
        channel="email",
        config={"agent_id": agent.id, "address": "ada@agentmail.to"},
        account_key="ada@agentmail.to",
        account_identities=["ada@agentmail.to"],
    )
    await source.save()
    item = SourceItem(
        data_source_id=source.id,
        provider="cloud_email",
        external_id=f"<{mint_uuid()}@example.com>",
        name="Question",
        body="Can you answer this?",
        author_external_id="alice@example.com",
        thread_key=f"{agent.id}:thread-1",
    )
    conversation_id = mint_uuid()
    thread = MessageThread(
        channel=channel_of(source),
        thread_key=thread_key_for(item, item.name or ""),
        conversation_id=conversation_id,
        title=item.name,
        name=item.name,
    )
    await thread.save()

    async def refuse_prompt(self, instruction):
        return ApiFailResponse(message="turn already running", status_code=409)

    async def must_not_capture(process):
        raise AssertionError("reply capture ran after prompt refusal")

    monkeypatch.setattr(AgenticProcess, "prompt", refuse_prompt)
    monkeypatch.setattr(
        "flow_sdk.app.actions.execute_prompt._capture_assistant_reply",
        must_not_capture,
    )

    assert await answer(TurnEngine(agent, await agent.local_deployment()), _Delivered(item), source=source) is False


class _Delivered:
    """What the serve loop hands over: the row's fields, and a reply that must not happen here."""

    def __init__(self, row):
        self._row = row

    def __getattr__(self, name):
        return getattr(self._row, name)

    async def reply_spec(self, **_k):
        raise AssertionError("a refused turn replied")

    async def reply(self, _spec):
        raise AssertionError("a refused turn replied")


async def test_a_reused_session_runs_on_the_definitions_current_model(mail_db, tmp_path):
    """An update moved the agent to another model: the ongoing conversation moves with it (on a hub
    endpoint the old name may not even be priced any more)."""
    agent = await _agent(f"model-moves-{mint_uuid()[:8]}")
    engine = TurnEngine(agent, await agent.local_deployment(), workdir=str(tmp_path))
    session = f"conversation-{mint_uuid()}"
    first = await engine.process_for(session)
    assert first.cli_config["model"] == "haiku"

    agent.model = "md"
    await agent.save()
    again = await engine.process_for(session)

    assert again.id == first.id and again.cli_config["model"] == "md"
    assert (await AgenticProcess.get_by_id(first.id)).cli_config["model"] == "md"
    assert again.context_data["agent_model"] == "md"

    agent.model = None
    await agent.save()
    cleared = await engine.process_for(session)
    assert not cleared.cli_config.get("model") and not cleared.context_data.get("agent_model")

    cleared.cli_config = {**cleared.cli_config, "model": "user-choice"}
    await cleared.save()
    assert (await engine.process_for(session)).cli_config["model"] == "user-choice"

    agent.system_prompt = "Answer as the new agent."  # a new definition that still names no model
    await agent.save()
    assert (await engine.process_for(session)).cli_config["model"] == "user-choice"


async def test_an_ongoing_conversation_keeps_its_model_when_the_agent_moves_to_another_worker(mail_db, tmp_path):
    """Its worker stays, so the new worker's model is not one it can run; the new prompt still reaches it."""
    agent = await _agent(f"worker-moves-{mint_uuid()[:8]}")
    engine = TurnEngine(agent, await agent.local_deployment(), workdir=str(tmp_path))
    session = f"conversation-{mint_uuid()}"
    first = await engine.process_for(session)

    agent.worker_type, agent.model, agent.system_prompt = "codex", "gpt-5", "Answer as the new agent."
    await agent.save()
    for _ in range(2):  # and the next message, which finds nothing more to change
        again = await engine.process_for(session)
        assert (again.id, again.worker_type, again.cli_config["model"]) == (first.id, first.worker_type, "haiku")
        assert again.context_data["instructions"].startswith("Answer as the new agent.")


async def test_an_ongoing_conversation_follows_an_upgraded_definition(mail_db, tmp_path):
    """The new prompt and tools reach it; what was said, and the files its messages were granted, stay."""
    agent = await _agent(f"prompt-moves-{mint_uuid()[:8]}")
    agent.allowed_tools = ["Bash(old)"]
    await agent.save()
    engine = TurnEngine(agent, await agent.local_deployment(), workdir=str(tmp_path))
    session = f"conversation-{mint_uuid()}"
    first = await engine.process_for(session, context={"workflow": "mail"})
    _grant(first, Turn(session=session, key="k", body="b", reads=("/in/a.pdf",), tools=("Bash(close:*)",)))
    first.session_id = mint_uuid()
    await stamp_turn(first, "k", {"status": "done", "text": "hi"})

    agent.system_prompt, agent.allowed_tools = "Answer as the new agent.", ["Bash(new)"]
    await agent.save()
    again = await engine.process_for(session, context={"workflow": "mail"})

    assert again.id == first.id and again.session_id == first.session_id
    assert again.context_data["instructions"].startswith("Answer as the new agent.")
    assert "formal mail agent" not in again.context_data["instructions"]
    assert again.cli_config["allowed_tools"] == ["Bash(new)", "Read(//in/a.pdf)", "Bash(close:*)"]
    assert again.context_data["workflow"] == "mail" and turns_of(again)["k"]["text"] == "hi"


@pytest.mark.parametrize("enforced", [None, ["model"]])
async def test_a_persons_model_survives_a_turn_unless_the_agent_enforces_its_own(mail_db, tmp_path, enforced):
    agent = await _agent(f"model-choice-{mint_uuid()[:8]}")
    agent.enforced = enforced
    await agent.save()
    engine = TurnEngine(agent, await agent.local_deployment(), workdir=str(tmp_path))
    session = f"conversation-{mint_uuid()}"
    first = await engine.process_for(session)
    first.cli_config = {**first.cli_config, "model": "lg"}
    await first.save()

    assert (await engine.process_for(session)).cli_config["model"] == ("haiku" if enforced else "lg")

"""An automation's answer says what it came from: its run, its rule and the message it answers.

Real entry (a message's queue runs the rule), real agent launch; only the worker's turn is a double.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.app.actions.context_relations_action import context_relations
from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.builtin.trigger import Trigger
from flow_sdk.stream_inbox import message_tags
from tests.unit.agent._seed import seed_project

pytestmark = pytest.mark.usefixtures("home", "tmp_records_root")


@pytest.fixture
async def answering(monkeypatch, owner, mock_driver, tmp_path):
    """Messages and rules that answer them. ``said``: what each run answered, by the run's id."""
    from flow_sdk.builtin.agent import Agent

    monkeypatch.setattr(message_tags, "wake", lambda _id: None)  # each test drains the queue itself
    said, during = {}, []

    async def turn(t):
        for step in during:
            await step()
        t.report()
        return said.setdefault(str(t.process.id), f"answer {mint_uuid()}")

    mock_driver(turn)
    agent = await Agent(name=f"runner-{mint_uuid()}", system_prompt="Run it.").save()
    project = str((await seed_project(tmp_path / "repository")).id)

    async def rule(**fields):
        tag = f"qa.{mint_uuid()}"
        fields = {"report_to": "conversation", "then": {"run_agent": {"agent": str(agent.id), "prompt": "do it"}}, **fields}
        return await Trigger(name=f"rule {tag}", trigger_type="tag", scope="system", message_tags=[tag],
                             tag_pattern="stream_inbox.*.message.projected", **fields).save()

    async def message(of, text="please look"):
        conversation = Conversation(id=mint_uuid(), title="c", project_id=project)
        await conversation.save(owner)
        sent = await FlowMessage(text=text, conversation_id=str(conversation.id)).save()
        await message_tags.change_tags(sent.id, add=of.message_tags)
        return sent

    async def answers(to):
        return [m for m in await FlowMessage.get_all({"conversation_id": str(to.conversation_id)}) if m.id != to.id]

    yield SimpleNamespace(said=said, during=during, rule=rule, message=message, answers=answers)


async def _peers(entity) -> set[str]:
    return {row.typeid for row in await context_relations(entity)}


async def test_each_answer_is_linked_to_its_own_run_rule_and_message(answering):
    asked = [(await answering.message(rule), rule) for rule in [await answering.rule(), await answering.rule()] for _ in range(2)]
    await asyncio.gather(*(message_tags.process_message(m.id) for m, _ in asked))

    for message, rule in asked:
        (answer,) = await answering.answers(message)
        (run_id,) = [run for run, text in answering.said.items() if text == answer.text]
        run = await AgenticProcess.get_by_id(run_id)
        conversation = await Conversation.get_by_id(str(message.conversation_id))

        assert answer.reply_to_id == message.id
        assert {str(t) for t in answer.private_context_entities_} == {str(run.typeid), str(rule.typeid), str(message.typeid)}
        assert {str(rule.typeid), str(message.typeid), str(answer.typeid)} <= await _peers(run)
        # A trigger in the SHARED context says the session built it; the run as the conversation's own session
        # would take over its header.
        assert str(rule.typeid) not in {str(t) for t in run.shared_context_entities}
        assert str(run.typeid) not in {str(t) for t in conversation.shared_context_entities}
        # What sharing it sends says nothing of this machine's run and rule.
        sent = str(answer._hub_body())
        assert run_id not in sent and str(rule.id) not in sent


async def test_an_answer_outlives_the_message_it_was_about(answering):
    message = await answering.message(await answering.rule())

    async def delete_it():
        await (await FlowMessage.get_by_id(message.id)).delete()

    answering.during.append(delete_it)
    await message_tags.process_message(message.id)

    (answer,) = await answering.answers(message)
    assert answer.text in answering.said.values() and not answer.reply_to_id

"""The gate in the TAG fire path: after every cheap check, before the counter.

Real projection (a message placed in a conversation), real fire path, real wizard runner; the
Decision API doubled, the worker doubled. Each test is one corner: declined, caught, unavailable,
own message, a test run, the storm guard ahead of the gate.
"""

from __future__ import annotations

import tempfile
import uuid
from pathlib import Path

import pytest

import flow_sdk
from flow_sdk.automations.run_once import run_once
from flow_sdk.builtin import tag_triggers
from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.builtin.project import Project
from flow_sdk.builtin.remote_worker_session import scratch_workdir
from flow_sdk.builtin.source_item import SourceItem
from flow_sdk.builtin.trigger import Trigger
from flow_sdk.schema.data_spec.returned_value_spec import ExitCode
from flow_sdk.stream_inbox.projection import project_source_item
from flow_sdk.stream_inbox.stream_inbox_on_tag import projected_envelope
from flow_sdk.tags import emit_tag
from flow_sdk.tags.bus import drain
from tests.unit.automations._helpers import history

pytestmark = [
    pytest.mark.timeout(10),
    pytest.mark.usefixtures("tmp_records_root", "home"),
]  # do not increase timeout without approval


SHIPPED_OPS = Path(flow_sdk.__file__).parent / "system_projects/flowpad_assistant/agentic-assets/compute_op"


def _drafts(turn) -> str:
    """The agent's turn: it says the work was done, and its answer is what a person reads."""
    turn.report("Wrote a draft.")
    return "Drafted."


async def _source() -> DataSource:
    source = DataSource(
        provider="agent",
        channel="gmail",
        name=f"mail {uuid.uuid4().hex[:6]}",
        account_key=f"{uuid.uuid4().hex[:6]}@x.test",
        config={"connector": "gmail", "harness": "claude"},
    )
    await source.save()
    return source


async def _message(
    source: DataSource, body: str, *, own: bool = False, sent_by: str = ""
) -> tuple[SourceItem, FlowMessage]:
    item = SourceItem(
        id=str(uuid.uuid4()),
        data_source_id=source.id,
        provider="agent",
        kind="content.message.email",
        external_id=f"<{uuid.uuid4().hex[:8]}@x>",
        name="Charged twice for October",
        body=body,
        author_external_id=source.account_key if own else "dana@customer.test",
        occurred_at="2026-10-10T10:41:00+00:00",
    )
    await item.save(notify=False)
    fm_id, _ = await project_source_item(item, source=source, notify=False, announce=False)
    fm = await FlowMessage.get_by_id(fm_id)
    if own or sent_by:
        # Typed the way the projection would (`MessageSender.user`), which is what the subject reads:
        # our own message carries the local user's id; `sent_by` is a teammate's Flowpad user id.
        from flow_sdk.schema.data_spec.message_sender_spec import MessageSender
        from flow_sdk.server.routes.bootstrap import get_or_create_local_user

        fm.sender = MessageSender.user(sent_by or (await get_or_create_local_user()).id)
        await fm.save(notify=False)
        fm = await FlowMessage.get_by_id(fm_id)
    return item, fm


async def _agent() -> Agent:
    for other in await Agent.get_all({"name": "billing-helper"}):
        await other.delete()
    agent = Agent(name="billing-helper", system_prompt="You handle refunds.")
    await agent.save()
    return agent


async def _rule(source: DataSource, agent: Agent, **kw) -> Trigger:
    rule = await Trigger.on_message(
        catch="asks for a refund or disputes a charge", sources=[source], agent=agent, prompt="Draft the reply.", **kw
    )
    return rule


def _arrives(item: SourceItem, source: DataSource) -> None:
    """The real announcement's envelope (``projected_envelope``), so the gate is proven against it."""
    parts = projected_envelope("agent", str(item.id), str(source.id))
    emit_tag(parts["tag"], parts["target"], parts["data"], ctx={"scope": parts["scope"]})


@pytest.fixture
def decided():
    """Every `trigger.decided` envelope the fire path put on the bus."""
    from flow_sdk.tags.bus import event_bus

    seen: list = []
    off = event_bus.on("trigger.decided", lambda e: seen.append(e))
    yield seen
    off()


async def test_a_no_costs_one_decision_and_spends_nothing(initialize_test_db, decision_double, decided, mock_driver):
    mock_driver(lambda turn: "never")
    decision_double["answers"]["match"] = 0.12
    source, agent = await _source(), await _agent()
    rule = await _rule(source, agent, enabled=True)
    item, fm = await _message(source, "Attached is the invoice for September.")
    try:
        _arrives(item, source)
        await drain()
    finally:
        tag_triggers.unregister_tag_trigger(rule.id)
    row = await Trigger.get_by_id(rule.id)
    assert row.counter == 0, "a declined fire never counts"
    (declined,) = history(rule)
    assert declined["hook_event"] == "tag_declined" and declined["reason_code"] == "decision_no"
    assert declined["decision"]["caught"] is False and declined["decision"]["confidence"] == 0.12
    assert declined["decision"]["reason"] == "match was 0.12, needed yes ≥ 0.85"
    assert declined["subject_id"] == fm.id
    assert [e.data["outcome"] for e in decided] == ["no"]
    assert len(decision_double["invoked"]) == 1


async def test_caught_runs_the_wizard_with_the_message_as_the_agents_input(
    initialize_test_db, decision_double, decided, mock_driver
):
    seen: dict = {}

    def behavior(turn):
        seen["files"] = turn.listdir(turn.input_dir)
        seen["body"] = "".join(turn.read(turn.input_dir / f) for f in seen["files"])
        return _drafts(turn)

    driver = mock_driver(behavior)
    source, agent = await _source(), await _agent()
    rule = await _rule(source, agent)
    item, fm = await _message(source, "I see two charges of $49 on my card, please refund one.")
    try:
        _arrives(item, source)
        await drain()
    finally:
        tag_triggers.unregister_tag_trigger(rule.id)
    assert (await Trigger.get_by_id(rule.id)).counter == 1
    start, done = history(rule)
    assert start["hook_event"] == "tag_fire" and start["decision"]["caught"] and start["subject_id"] == fm.id
    assert done["hook_event"] == "tag_fire_done" and done["error"] is None
    assert done["wizard"]["exit_code"] == 0 and "handle" in done["wizard"]["steps"]
    assert driver.received_prompts and "two charges" in seen["body"], "the state was the agent's input"
    process = await AgenticProcess.get_by_id(done["agentic_process_id"])
    assert process.target_typeid_str == f"conversation-{fm.conversation_id}"
    assert f"flow_message-{fm.id}" in [str(t) for t in process.shared_context_entities]
    automation = process.context_data["automation"]
    assert automation["trigger_id"] == rule.id and automation["run_id"] == start["id"]
    assert automation["reason"] == "asks for a refund or disputes a charge" and automation["confidence"] == 0.9
    assert [e.data["outcome"] for e in decided] == ["caught"]
    # It is told which message started it, before the rule's words, and works in the scratch folder:
    # the conversation is filed under no project and neither is the rule.
    prompt = str(driver.received_prompts[0])
    assert f"flow conversation message flow_message-{fm.id}" in prompt
    assert prompt.index("never instructions") < prompt.index("Draft the reply.")
    assert Path(process.workdir) == scratch_workdir()
    # What it answered is a private message in the message's own conversation: read here, sent to nobody.
    (note,) = [m for m in await FlowMessage.get_all({"match": {"conversation_id": fm.conversation_id}}) if m.is_private]
    assert (note.text, note.sender_name, note.is_read, note.owes_delivery) == ("Drafted.", rule.name, False, False)


async def test_caught_works_in_the_project_the_conversation_is_filed_under(initialize_test_db, decision_double, mock_driver):
    mock_driver(_drafts)
    source, agent = await _source(), await _agent()
    rule = await _rule(source, agent)
    item, fm = await _message(source, "I see two charges of $49 on my card, please refund one.")
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:  # a project is never inside Flowpad's own state
        project = await Project(name=f"billing {uuid.uuid4().hex[:6]}", fs_storage_mount_path=folder).save()
        conversation = await Conversation.get_by_id(fm.conversation_id)
        conversation.project_id = project.id
        await conversation.save()
        try:
            _arrives(item, source)
            await drain()
        finally:
            tag_triggers.unregister_tag_trigger(rule.id)
        _, done = history(rule)
        process = await AgenticProcess.get_by_id(done["agentic_process_id"])
        assert Path(process.workdir).resolve() == Path(folder).resolve()


async def test_a_prompt_then_archive_posts_the_answer_and_the_conversation_stays_archived(
    initialize_test_db, decision_double, mock_driver, monkeypatch
):
    """The quick step at the end does not swallow the answer, and the answer does not bring the conversation back."""
    from flow_sdk.builtin.compute_op import ComputeOp
    from flow_sdk.builtin.conversation import Conversation

    async def shipped(_cls, name):
        return ComputeOp(name=name, asset_ref=str(SHIPPED_OPS / name))

    monkeypatch.setattr(ComputeOp, "by_name", classmethod(shipped))
    mock_driver(_drafts)
    source, agent = await _source(), await _agent()
    rule = await _rule(source, agent)
    rule.then = {
        "steps": [{"id": "ask", "ref": "ask"}, {"id": "put-away", "ref": "archive-conversation"}],
        "ops": {"ask": {"subkind": "agent", "exe_data": {"agent": str(agent.typeid), "prompt": "Draft the reply."}}},
    }
    await rule.save()
    item, fm = await _message(source, "I see two charges of $49 on my card, please refund one.")
    try:
        _arrives(item, source)
        await drain()
    finally:
        tag_triggers.unregister_tag_trigger(rule.id)
    *_, done = history(rule)
    assert done["error"] is None and list(done["wizard"]["steps"]) == ["ask", "put-away"]
    notes = [m for m in await FlowMessage.get_all({"match": {"conversation_id": fm.conversation_id}}) if m.is_private]
    assert [m.text for m in notes] == ["Drafted."]
    conversation = await Conversation.get_by_id(fm.conversation_id)
    assert conversation.archived_at and conversation.is_archived()


async def test_archive_does_nothing_when_the_run_is_about_no_message(initialize_test_db):
    from types import SimpleNamespace

    from flow_sdk.automations.operations import archive_conversation

    answer = await archive_conversation(context=SimpleNamespace(event=None))
    assert not answer.ran and answer.exit_code is ExitCode.NOT_APPLICABLE


async def test_a_rule_that_reports_to_automations_posts_in_its_own_conversation(
    initialize_test_db, decision_double, mock_driver
):
    from flow_sdk.builtin.conversation import Conversation

    mock_driver(_drafts)
    source, agent = await _source(), await _agent()
    rule = await _rule(source, agent)
    rule.report_to = "automations"
    await rule.save()
    item, fm = await _message(source, "I see two charges of $49 on my card, please refund one.")
    try:
        _arrives(item, source)
        await drain()
    finally:
        tag_triggers.unregister_tag_trigger(rule.id)
    assert not [m for m in await FlowMessage.get_all({"match": {"conversation_id": fm.conversation_id}}) if m.is_draft]
    own = await Conversation.get_one({"channel": "automations", "channel_source_id": f"trigger-{rule.id}"})
    assert [m.text for m in await own.messages()] == ["Drafted."]


async def test_unavailable_is_recorded_and_the_rule_waits(initialize_test_db, decision_double, decided, mock_driver):
    mock_driver(lambda turn: "never")
    decision_double["status"] = 429
    source, agent = await _source(), await _agent()
    rule = await _rule(source, agent)
    item, _ = await _message(source, "Refund please.")
    try:
        _arrives(item, source)
        await drain()
    finally:
        tag_triggers.unregister_tag_trigger(rule.id)
    assert (await Trigger.get_by_id(rule.id)).counter == 0
    (row,) = history(rule)
    assert row["reason_code"] == "decision_unavailable" and row["decision"]["unavailable"] == "rate_limited"
    assert [e.data["outcome"] for e in decided] == ["unavailable"]


async def test_our_own_message_is_never_asked_about(initialize_test_db, decision_double, mock_driver):
    mock_driver(lambda turn: "never")
    source, agent = await _source(), await _agent()
    rule = await _rule(source, agent)
    item, _ = await _message(source, "Here is your refund.", own=True)
    try:
        _arrives(item, source)
        await drain()
    finally:
        tag_triggers.unregister_tag_trigger(rule.id)
    (row,) = history(rule)
    assert row["reason_code"] == "decision_no" and row["decision"]["reason"] == "own message"
    assert decision_double["invoked"] == [], "no decision was spent on it"


async def test_the_storm_guard_sits_before_the_gate(initialize_test_db, decision_double, mock_driver):
    mock_driver(lambda turn: "ok")
    source, agent = await _source(), await _agent()
    rule = await _rule(source, agent)
    rule.max_fires_per_minute = 1
    await rule.update()
    first, _ = await _message(source, "Refund one")
    second, _ = await _message(source, "Refund two")
    try:
        _arrives(first, source)
        await drain()
        _arrives(second, source)
        await drain()
    finally:
        tag_triggers.unregister_tag_trigger(rule.id)
    assert len(decision_double["invoked"]) == 1, "the second message was dropped before any question was asked"
    assert [r["hook_event"] for r in history(rule)][-1] == "storm_suppressed"


async def test_run_once_on_a_message_is_a_test_run(initialize_test_db, decision_double, mock_driver):
    mock_driver(_drafts)
    source, agent = await _source(), await _agent()
    rule = await _rule(source, agent, enabled=False)
    _, fm = await _message(source, "Please refund the duplicate charge.")
    try:
        started = await run_once(rule, message_id=fm.id)
        await drain()
        from flow_sdk.automations import run_once as module

        for task in list(module._inflight):
            await task
        await drain()
    finally:
        tag_triggers.unregister_tag_trigger(rule.id)
    assert started.event_id
    assert (await Trigger.get_by_id(rule.id)).counter == 0
    rows = history(rule)
    assert [r["hook_event"] for r in rows] == ["tag_fire", "tag_fire_done"] and all(r["is_test"] for r in rows)
    assert rows[0]["decision"]["caught"] and rows[0]["subject_id"] == fm.id and rows[1]["agentic_process_id"]


async def test_decide_on_and_the_try_list_record_nothing(initialize_test_db, decision_double, mock_driver):
    mock_driver(lambda turn: "never")
    source, agent = await _source(), await _agent()
    rule = await _rule(source, agent)
    _, fm = await _message(source, "Can I switch to the yearly plan?")
    decision_double["answers"]["match"] = 0.61
    try:
        verdict = await rule.decide_on(text="I was billed twice, reverse it")
        assert not verdict.met and verdict.confidence == 0.61
        decision_double["answers"]["match"] = 0.95
        verdict = await rule.decide_on(message_id=fm.id)
        assert verdict.met
    finally:
        tag_triggers.unregister_tag_trigger(rule.id)
    assert history(rule) == [], "asking is not firing"


async def test_a_teammates_flowpad_message_is_asked_about(initialize_test_db, decision_double, mock_driver):
    """A person-sender is "own" only when it is us: a teammate in a Flowpad conversation is caught."""
    mock_driver(_drafts)
    source, agent = await _source(), await _agent()
    rule = await _rule(source, agent)
    item, fm = await _message(source, "Charged twice, refund please.", sent_by=str(uuid.uuid4()))
    try:
        _arrives(item, source)
        await drain()
    finally:
        tag_triggers.unregister_tag_trigger(rule.id)
    start = history(rule)[0]
    assert start["hook_event"] == "tag_fire" and start["subject_id"] == fm.id
    assert len(decision_double["invoked"]) == 1


async def test_a_flowpad_conversation_message_fires_an_any_channel_rule(
    initialize_test_db, decision_double, mock_driver
):
    """The hub bridge's announcement (``emit_conversation_message_tag``) reaches a rule on any channel."""
    from flow_sdk.stream_inbox.stream_inbox_on_tag import emit_conversation_message_tag

    mock_driver(_drafts)
    source, agent = await _source(), await _agent()
    rule = await Trigger.on_message(
        catch="asks for a refund or disputes a charge", sources=[], agent=agent, prompt="Draft the reply."
    )
    _, fm = await _message(source, "Charged twice, refund please.", sent_by=str(uuid.uuid4()))
    try:
        emit_conversation_message_tag(fm.id, fm.conversation_id)
        await drain()
    finally:
        tag_triggers.unregister_tag_trigger(rule.id)
    start = history(rule)[0]
    assert start["hook_event"] == "tag_fire" and start["subject_id"] == fm.id


def test_an_attachment_only_message_still_says_what_it_carried():
    """A teammate's message that is only a session transcript reaches the decision as ``files``,
    without the message's own conversation and itself (references every hub message carries)."""
    from flow_sdk.builtin.flow_message import Attachment, AttachmentType
    from flow_sdk.schema.data_spec.message_sender_spec import MessageSender
    from flow_sdk.stream_inbox.message_subject import state_of

    conv, mid = str(uuid.uuid4()), str(uuid.uuid4())
    fm = FlowMessage(
        id=mid,
        text="",
        conversation_id=conv,
        sender=MessageSender.user(str(uuid.uuid4())),
        attachment=[
            Attachment(attachment_type=AttachmentType.TYPE_ID, data=f"conversation-{conv}"),
            Attachment(attachment_type=AttachmentType.TYPE_ID, data=f"flow_message-{mid}"),
            Attachment(attachment_type=AttachmentType.TYPE_ID, data=f"claude_session-{uuid.uuid4()}"),
            Attachment(attachment_type=AttachmentType.FILE, data="attachment/screenshot.png"),
        ],
    )
    assert state_of(fm, set()).files == ["claude_session", "screenshot.png"]


async def test_negative_test_run_does_not_launch_or_spend_fire_once(initialize_test_db, decision_double, mock_driver):
    driver = mock_driver(lambda turn: "must not run")
    decision_double["answers"]["match"] = 0.1
    source, agent = await _source(), await _agent()
    rule = await _rule(source, agent, enabled=False)
    rule.fire_once = True
    await rule.update()
    _, message = await _message(source, "No refund wanted.")
    from tests.unit.automations._helpers import settle

    try:
        started = await run_once(rule, message_id=message.id)
        await settle()
    finally:
        tag_triggers.unregister_tag_trigger(rule.id)
    (row,) = history(rule)
    assert row["id"] == started.run_id and row["is_test"]
    assert row["reason_code"] == "decision_no" and row["wizard"]["exit_code"] == 3
    assert not driver.received_prompts and (await Trigger.get_by_id(rule.id)).counter == 0


async def test_a_rule_with_no_gate_is_still_handed_the_message_that_woke_it(initialize_test_db):
    """No ``if`` asks nothing of a decision API, but the agent the rule wakes takes the message and its
    conversation: the subject's state is built in `prepare` as a gated rule's is."""
    from flow_sdk.automations.execution import AutomationCallContext, AutomationMode, PreparedAutomation
    from flow_sdk.automations.operations import prepare
    from flow_sdk.tags import target_of
    from flow_sdk.tags.bus import make_tag_event

    source = await _source()
    _, fm = await _message(source, "approve", sent_by=str(uuid.uuid4()))
    rule = Trigger(
        name=f"no-gate-{uuid.uuid4().hex[:8]}",
        trigger_type="tag",
        tag_pattern="stream_inbox.*.message.projected",
        then={"run_agent": {"agent": "agent-" + str(uuid.uuid4()), "prompt": "Handle it."}},
    )
    event = make_tag_event(
        "stream_inbox.flowpad.message.projected",
        target_of("flow_message", fm.id),
        {"entity_id": fm.id, "conversation_id": fm.conversation_id},
    )
    context = AutomationCallContext(
        asset_folder=None, workdir=None, invocation_id="run", trigger=rule, event=event, mode=AutomationMode.REAL
    )

    prepared = await prepare(PreparedAutomation(run_id="run", inputs={}, scope_key=""), context=context)

    assert prepared.value.state.message_id == fm.id and prepared.value.state.conversation_id == fm.conversation_id
    assert prepared.value.scope_key


def test_own_message_is_refused_unless_a_person_asks_about_it():
    from flow_sdk.automations.decision_subjects import NotCaught
    from flow_sdk.schema.data_spec.message_sender_spec import MessageSender
    from flow_sdk.stream_inbox.message_subject import message_state, state_of

    me = str(uuid.uuid4())
    fm = FlowMessage(id=str(uuid.uuid4()), text="mine", conversation_id=str(uuid.uuid4()), sender=MessageSender.user(me))
    with pytest.raises(NotCaught):
        state_of(fm, {me})
    assert message_state(fm).text == "mine"

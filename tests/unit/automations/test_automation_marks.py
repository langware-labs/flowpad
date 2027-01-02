"""What a message an automation wrote starts with (``AutomationMark``): which one, what it does, how it ended, why."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.app.automation_message import find_automation_conversation, post_failure, report_missed
from flow_sdk.automations.describe import action_of, why_of
from flow_sdk.automations.lifecycle import end
from flow_sdk.builtin import reply_callbacks
from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.flow_message import FlowMessage, FlowMessageKind
from flow_sdk.builtin.trigger import Trigger
from flow_sdk.migrations.migration_2026_12_automation_marks import lift
from flow_sdk.schema.data_spec.automation_spec import AutomationRef
from flow_sdk.schema.data_spec.trigger_types import MESSAGE_CLASSIFIER, TriggerType
from tests.pytest_plugin import async_context
from tests.unit.automations._helpers import rule

pytestmark = pytest.mark.timeout(10)  # do not increase timeout without approval

ME, DANA, OMER, MAYA = (str(mint_uuid()) for _ in range(4))
DAILY = dict(expr="0 9 * * *", sched_trigger_type="cron")


def _callback(name: str) -> dict:
    return {"actions": [{"action_type": "callback", "callback_name": name}]}


def _steps(*refs: str) -> dict:
    return {"then": {"steps": [{"id": ref, "ref": ref} for ref in refs]}}


@pytest.mark.parametrize("action, fields", [
    ("wait_reply", {"awaits_reply": f"flow_message-{mint_uuid()}"}),
    ("tag_messages", {"uname": MESSAGE_CLASSIFIER}),
    ("report_usage", _steps("usage-summary")),
    ("continue_session", {"actions": [{"action_type": "prompt_process", "prompt": "go on",
                                       "target_type_id": f"agentic_process-{mint_uuid()}"}]}),
    ("run_agent", {"then": {"run_agent": {"agent": "helper", "prompt": "check"}}}),
    ("run_script", {"then": {"run_script": "backup.sh"}}),
    ("run_setup", _callback("builtin_run_llm_setup")),
    ("builtin_step", _callback("builtin_heartbeat_dispatch")),
    ("archive", _steps("archive-conversation")),
    (None, {}),
])
@async_context
async def test_what_an_automation_does_is_one_kind(action, fields):
    assert await action_of(rule(TriggerType.TAG, **fields)) == action


@pytest.mark.parametrize("why, kind, fields", [
    ("This automation runs every day at 9:00 AM.", TriggerType.SCHEDULE, DAILY),
    ("This automation runs once, on Dec 5 at 2:30 PM.", TriggerType.SCHEDULE,
     {"expr": "2026-12-05T14:30:00", "sched_trigger_type": "date"}),
    ("This automation runs on a schedule.", TriggerType.SCHEDULE, {"expr": "7 */3 * 2 *"}),
    ("This automation runs when a message is tagged billing.", TriggerType.TAG, {"message_tags": ["billing"]}),
])
@async_context
async def test_why_a_person_gets_its_messages(why, kind, fields):
    assert await why_of(rule(kind, **fields)) == why


async def _asked(members: dict[str, str], title: str | None = "Leftovers study", **fields) -> FlowMessage:
    conv = Conversation(title=title, members=[{"user_id": who, "name": name} for who, name in members.items()])
    await conv.save(None)
    asked = FlowMessage(text="Did it install?", conversation_id=conv.id, sender_id=ME, **fields)
    await asked.save()
    return asked


GROUP = {ME: "Alex Stone", DANA: "Dana Levi", OMER: "Omer Katz", MAYA: "Maya Stern"}


@pytest.mark.parametrize("name, members, fields", [
    ("Dana Levi · Leftovers study", {ME: "Alex Stone", DANA: "Dana Levi"}, {}),
    ("Dana Levi, Omer Katz +1 · Leftovers study", GROUP, {}),
    ("Omer Katz · Leftovers study", GROUP, {"mentions": [OMER]}),
    ("Dana Levi", {ME: "Alex Stone", DANA: "Dana Levi"}, {"title": None}),
    ("Leftovers study", {}, {}),
    ("Reply to “Did it install?”", {}, {"title": None}),
])
@async_context
async def test_a_wait_is_called_who_was_asked_and_where(name, members, fields):
    assert await reply_callbacks.wait_name(await _asked(members, **fields)) == name


async def _wait() -> Trigger:
    process = await AgenticProcess(name="Install check").save()
    asked = await _asked({ME: "Alex Stone", DANA: "Dana Levi"})
    return await reply_callbacks.create(str(process.id), str(asked.conversation_id), str(asked.id), "Go on")


async def _said(trigger: Trigger) -> list[FlowMessage]:
    return await FlowMessage.sent_in((await find_automation_conversation(str(trigger.id))).id)


@pytest.mark.parametrize("how, text", [
    ("expired", "Dana did not reply within 3 days. The follow-up was not sent."),
    ("cancelled", "The wait was cancelled before Dana replied. The follow-up was not sent."),
])
@async_context
async def test_a_wait_that_ended_says_so_in_one_line(how, text):
    trigger = await _wait()
    arrived = AsyncMock()
    with patch("flow_sdk.notifications.desktop.notify_desktop", arrived):
        await end(trigger, how)
    [said] = await _said(trigger)
    mark = said.automation
    assert (mark.action, mark.status, said.text) == ("wait_reply", how, text)
    assert mark.why == "Your session “Install check” waited for Dana's reply to “Did it install?”."
    # Its row carries the id of the person it ran for, whose name must not be the title.
    assert arrived.await_args.kwargs["title"] == "Automations · Wait for reply: Dana Levi · Leftovers study"


@async_context
async def test_a_failure_says_what_stopped_and_leads_to_its_run():
    trigger = await rule(TriggerType.SCHEDULE, then={"run_script": "backup.sh"}, **DAILY).save()
    error = "backup.sh: line 4: /Volumes/Backup: No such file or directory\nmore"
    ref = AutomationRef(trigger_id=str(trigger.id), name=trigger.name, run_id="r-1")
    assert await post_failure(ref, error) and await post_failure(ref, error) is None, "the same failure is said once"
    [said] = await _said(trigger)
    assert said.text == "The script stopped: /Volumes/Backup: No such file or directory"
    assert said.card()["details"] == [{"label": "Error", "value": error}]
    assert (said.automation.action, said.automation.status, said.automation.run_id) == ("run_script", "failed", "r-1")


@async_context
async def test_old_messages_get_their_mark_once_and_old_waits_their_name(tmp_path):
    trigger = await _wait()
    renamed = await _wait()
    for wait in (trigger, renamed):
        await end(wait, "expired")
    gone = await rule(TriggerType.SCHEDULE, name="Nightly backup", **DAILY).save()
    await report_missed(gone, "Flowpad was not running at 3:00 AM")
    # As they were before messages carried a mark: no mark, and a wait called after its question.
    old = "Reply to “Did it install?”"
    for wait in (trigger, renamed, gone):
        [said] = await _said(wait)
        await said.save_fields({"automation": None})
    for wait, title in ((trigger, old), (renamed, "What Dana said")):
        wait.name = old
        await wait.save_run_state("name")
        conv = await find_automation_conversation(str(wait.id))
        conv.title = title
        await conv.save(None)
    await gone.delete()
    before = [(await _said(w))[0].model_dump(include={"text", "is_read", "created_date"}) for w in (trigger, renamed, gone)]

    first = await lift(dry_run=False, db_path=str(tmp_path / "flowpad.db"))
    assert first.moved and not first.failed

    assert before == [(await _said(w))[0].model_dump(include={"text", "is_read", "created_date"})
                      for w in (trigger, renamed, gone)]
    mark = (await _said(trigger))[0].automation
    assert (mark.name, mark.action, mark.status) == ("Dana Levi · Leftovers study", "wait_reply", "expired")
    assert (await find_automation_conversation(str(trigger.id))).title == "Dana Levi · Leftovers study"
    assert (await find_automation_conversation(str(renamed.id))).title == "What Dana said", "a person's own title stays"
    left = (await _said(gone))[0].automation
    assert (left.name, left.action, left.status) == ("Nightly backup", None, "missed")
    again = tmp_path / "no-marker" / "flowpad.db"
    again.parent.mkdir()
    assert not (await lift(dry_run=False, db_path=str(again))).moved, "nothing is left to update"
    await (await _said(trigger))[0].save_fields({"automation": None})
    assert not (await lift(dry_run=False, db_path=str(tmp_path / "flowpad.db"))).moved, "it ran on this database"


@async_context
async def test_a_private_answer_is_marked_too(tmp_path):
    trigger = await rule(TriggerType.TAG, then={"run_script": "invoice.sh"}).save()
    conv = await Conversation(title="Invoice").save(None)
    note = FlowMessage(text="Total $1,840", conversation_id=conv.id, sender_name=trigger.name, delivery_status="draft",
                       draft_options={"private": True}, kind=FlowMessageKind.USER)
    note.add_private_context_entities(trigger.typeid)
    await note.save()
    await lift(dry_run=False, db_path=str(tmp_path / "flowpad.db"))
    mark = (await FlowMessage.get_by_id(note.id)).automation
    assert (mark.action, mark.status, mark.name) == ("run_script", "done", trigger.name)

"""Flowpad posting its own answer into a conversation -- a diagnosis, what an automation found.

One way for both: the message is written locally (``handle_add_message``), its details ride as a
``<kind>.value.json`` file a viewer opens by kind, and its arrival is the one notification
(CLAUDE.md "Notifications = message arrival only"). An automation's own messages go to ITS conversation
on the Automations channel -- one per automation, found again by the trigger it belongs to -- each drawn
by its ``card.value.json``. What a real run answered goes where its rule reports (``report_run``): the
conversation of the message that fired it, as a private message, or that same Automations conversation.
Every one of them carries its ``AutomationMark``: what each surface starts it with.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Sequence
from typing import Any, Optional

from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.conversation_channel import AUTOMATIONS
from flow_sdk.builtin.flow_message import CARD_FILE, FlowMessageKind
from flow_sdk.core.webapp.nano import APP_FILE, read_nano_app, render_header
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.responses.response import ApiSuccessResponse
from flow_sdk.schema.data_spec.automation_spec import (
    AutomationMark,
    AutomationRef,
    AutomationResult,
    AutomationResultStatus,
)

logger = logging.getLogger(__name__)
_own_conversation_lock = asyncio.Lock()


class Upload:
    """An in-memory file for the message send (what an upload looks like to it)."""

    def __init__(self, filename: str, content: bytes) -> None:
        self.filename = filename
        self._content = content

    async def read(self) -> bytes:
        return self._content


def as_card(value: Any) -> dict:
    """A value as a value file holds it: its fields, tagged with its kind."""
    from flow_sdk.schema.data_spec.spec import spec_tag  # noqa: PLC0415

    return {"spec_kind": spec_tag(value), **value.model_dump(mode="json")}


def value_json(value: Any) -> bytes:
    """A value as the ``.value.json`` a viewer opens by its kind."""
    return json.dumps(as_card(value), indent=2).encode("utf-8")


async def mark_of(automation: AutomationRef, status: Optional[AutomationResultStatus] = None) -> AutomationMark:
    """What a message about this automation starts with. One that is gone keeps its name, and says no more."""
    from flow_sdk.automations.describe import action_of, why_of  # noqa: PLC0415
    from flow_sdk.builtin.trigger import Trigger  # noqa: PLC0415

    mark = AutomationMark(trigger_id=automation.trigger_id, name=automation.name, status=status, run_id=automation.run_id)
    trigger = await Trigger.get_by_id(automation.trigger_id)
    if trigger is None:
        return mark
    return mark.model_copy(update={"action": await action_of(trigger), "why": await why_of(trigger)})


async def post_message(
    conversation_id: str,
    text: str,
    *,
    kind: FlowMessageKind,
    sender_name: str,
    someone: str,
    files: Optional[dict[str, bytes]] = None,
    asset_references: Optional[list[str]] = None,
    private: bool = False,
    app: Any = None,
    reply_to_id: str = "",
    made_by: Sequence[TypeId] = (),
    automation: Optional[AutomationMark] = None,
) -> Optional[str]:
    """Write Flowpad's message into the conversation and raise its arrival; the new message's id.
    ``private``: a private message -- this machine's user reads it there and shares or dismisses it.
    ``app``: an app message's ``MessageAppSpec``, written with the row.
    ``reply_to_id``: the message it answers. ``made_by``: what it came from, linked on this machine only.
    ``automation``: the mark of the automation that wrote it."""
    from flow_sdk.app.actions.notification_action import handle_add_message  # noqa: PLC0415
    from flow_sdk.notifications import notify_message_arrival  # noqa: PLC0415

    body: dict[str, Any] = {
        "conversation_id": conversation_id,
        "text": text,
        "kind": kind.value,
        "files": [Upload(n, c) for n, c in (files or {}).items()],
    }
    if private:  # shown under the automation's name until it is shared, when it becomes the person's own
        body.update(private=True, sender_name=sender_name)
    if asset_references:
        body["asset_references"] = list(asset_references)
    if reply_to_id:
        body["reply_to_id"] = reply_to_id
    added = await handle_add_message(body, someone, app=app, made_by=made_by, automation=automation)
    message_id = (added.data or {}).get("id") if isinstance(added, ApiSuccessResponse) else None
    if message_id:
        await notify_message_arrival(conversation_id, message_id, sender_name=sender_name, text=text)
    return message_id


async def automation_conversation(automation: AutomationRef, someone: str) -> Conversation:
    """The automation's own conversation on the Automations channel -- found by its trigger, or written."""
    return await own_conversation(f"trigger-{automation.trigger_id}", automation.name or "Automation", someone)


async def own_conversation(source_id: str, title: str, someone: str, channel: str = AUTOMATIONS.name) -> Conversation:
    """One of Flowpad's own conversations on ``channel`` -- found by its source id, or written. One caller at a time:
    two messages that arrive together open one conversation."""
    where = {"channel": channel, "channel_source_id": source_id}
    async with _own_conversation_lock:
        found = await Conversation.get_one(where)
        if found is not None:
            return found
        conv = Conversation(title=title)
        conv.channel, conv.channel_source_id = channel, source_id
        return await conv.save(someone)


def trigger_id_of(conv: Any) -> str:
    """The automation (trigger id) a conversation on the Automations channel belongs to; "" for any other."""
    source_id = str(getattr(conv, "channel_source_id", "") or "")
    return source_id.removeprefix("trigger-") if source_id.startswith("trigger-") else ""


async def find_automation_conversation(trigger_id: str) -> Optional[Conversation]:
    """The automation's conversation when it has one; a lookup, nothing is written."""
    return await Conversation.get_one({"channel": AUTOMATIONS.name, "channel_source_id": f"trigger-{trigger_id}"})


async def set_app_status(message_id: str, status: AutomationResultStatus) -> None:
    """Where an app message's work stands now (its chip). Read fresh and saved: the row's update is its notice."""
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

    message = await FlowMessage.get_by_id(message_id)
    if message is not None and message.app is not None and message.app.status != status:
        message.app = message.app.model_copy(update={"status": status})
        await message.save()


async def post_automation_result(automation: AutomationRef, result: AutomationResult, value: Any = None, *,
                                 text: str = "", asset_references: Optional[list[str]] = None,
                                 conversation: Optional[Conversation] = None) -> Optional[str]:
    """Post what an automation did into its conversation, as a card: ``result`` its Status, Summary and
    Details (``card.value.json``, drawn in place by the ``automation.result`` viewer), ``value`` what it found
    (``<kind>.value.json``), when it found something. The message's text is the summary, or ``text`` when a list row
    reads better with fewer words. Answers the message id."""
    from flow_sdk.server.routes.bootstrap import get_or_create_local_user  # noqa: PLC0415

    someone = (await get_or_create_local_user()).typeid
    conv = conversation or await automation_conversation(automation, someone)
    return await post_message(
        conv.id, text or result.summary,
        kind=FlowMessageKind.AUTOMATION_RESULT,
        sender_name=automation.name or "Automation",
        someone=someone,
        # The card first: it is what the message is drawn by; what was found rides beside it.
        files={CARD_FILE: value_json(result),
               **({f"{value.spec_kind}.value.json": value_json(value)} if value is not None else {})},
        asset_references=asset_references,
        automation=await mark_of(automation, result.status),
    )


async def post_app_message(automation: AutomationRef, html: str, value: Any, *,
                           status: Optional[AutomationResultStatus] = None, data: Optional[dict] = None) -> Optional[str]:
    """Post an APP MESSAGE into the automation's conversation: the nano-app ``html`` (``app.html``) and the
    ``value`` it opens on (``<kind>.value.json``). The conversation draws the app's block slot in the bubble;
    its ``app.header`` -- and its text -- is the app's header slot filled from ``data``, ``app.status`` where
    the work stands, so a list row and the arrival notice read right with no frame. Answers the message id."""
    from flow_sdk.schema.data_spec.message_app_spec import MessageAppSpec  # noqa: PLC0415
    from flow_sdk.server.routes.bootstrap import get_or_create_local_user  # noqa: PLC0415

    if read_nano_app(html) is None:
        raise ValueError("an app message carries a nano-app: the page has no nano-app manifest")
    header = render_header(html, data or {})
    someone = (await get_or_create_local_user()).typeid
    conv = await automation_conversation(automation, someone)
    return await post_message(
        conv.id, header, kind=FlowMessageKind.AUTOMATION_RESULT, sender_name=automation.name or "Automation",
        someone=someone, files={APP_FILE: html.encode("utf-8"), f"{value.spec_kind}.value.json": value_json(value)},
        app=MessageAppSpec(status=status, header=header),
        automation=await mark_of(automation),  # its status is the app's, which moves with the work
    )


async def post_failure(automation: AutomationRef, error: str) -> Optional[str]:
    """A real run failed: say what stopped and on what, the full error in Details -- once per streak. A rule that
    keeps failing the same way has already said it, so its newest message is left to stand."""
    what = _STOPPED.get((await mark_of(automation)).action, "The run")
    said = _SHELL_PLACE.sub("", error.strip().split("\n", 1)[0])
    result = AutomationResult.of("failed", f"{what} stopped: {said}", {"Error": error})
    return await _post_once(automation, result)


#: What a failed run says stopped, by what its automation does.
_STOPPED = {"run_agent": "The agent", "continue_session": "The session", "run_script": "The script",
            "start_workflow": "The workflow", "run_setup": "The setup"}
#: Where in a script a shell says its error is ("backup.sh: line 4: "): for Details, not for the sentence.
_SHELL_PLACE = re.compile(r"^\S+: line \d+: ")


async def _post_once(automation: AutomationRef, result: AutomationResult, *, text: str = "") -> Optional[str]:
    """Post ``result`` unless the conversation's newest message already says exactly that: a rule that keeps
    failing (or missing) the same way has said it once, and that message is left to stand."""
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
    from flow_sdk.server.routes.bootstrap import get_or_create_local_user  # noqa: PLC0415

    conv = await automation_conversation(automation, (await get_or_create_local_user()).typeid)
    newest = conv.latest_message_ref()  # one row read, however long the conversation is
    last = await FlowMessage.get_by_id(newest.id) if newest else None
    if last is not None and last.card() == as_card(result):
        return None
    return await post_automation_result(automation, result, conversation=conv, text=text)


async def report_missed(trigger: Any, reason: str, *, due: Any = None) -> Optional[str]:
    """A rule's run did not happen: post the ``reason`` (a clause: "Flowpad was not running at 9:00 AM") with Run now
    into its Automations conversation. Once per streak, like ``post_failure``."""
    from flow_sdk.schema.data_spec.automation_spec import AutomationResultAction  # noqa: PLC0415

    when = due.isoformat(timespec="minutes") if hasattr(due, "isoformat") else None
    result = AutomationResult.of("missed", f"{reason}, so this run did not happen.", {"Reason": reason, "Automation": trigger.name, "Due": when})
    result = result.model_copy(update={"actions": [
        AutomationResultAction(label="Run now", path=f"/api/v1/graph/trigger/{trigger.id}/run-now")]})
    return await _post_once(AutomationRef(trigger_id=str(trigger.id), name=trigger.name or ""), result, text=f"{reason}.")


async def report_run(trigger: Any, execution: Any) -> Optional[str]:
    """Post what a real run answered where its rule reports (``Trigger.report_to``): into the conversation of
    the message that fired it, as a private message, or into the rule's Automations conversation. The answer
    is the last step's: what it said (an agent's reply, a script's output), and its value as
    ``card.value.json`` when it returned one. Nothing is posted for a run that said nothing, or a rule that
    reports nowhere. The answer is linked to its run, its rule and the message it is about, which it replies to
    when it is posted beside it."""
    from flow_sdk.automations.execution import words_of  # noqa: PLC0415
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
    from flow_sdk.schema.data_spec.returned_value_spec import ExitCode  # noqa: PLC0415
    from flow_sdk.schema.data_spec.spec import DataSpec  # noqa: PLC0415
    from flow_sdk.server.routes.bootstrap import get_or_create_local_user  # noqa: PLC0415

    answer = execution.answer
    if answer is None or answer.exit_code is not ExitCode.OK:
        return None
    value = answer.value if isinstance(answer.value, DataSpec) else None
    text = words_of(answer)
    if not text and value is None:
        return None
    conversation_id = str(getattr(execution.state, "conversation_id", "") or "")
    private = bool(conversation_id) and trigger.report_to in (None, "", "conversation")
    if not private and trigger.report_to != "automations":
        return None
    someone = (await get_or_create_local_user()).typeid
    ref = AutomationRef(trigger_id=str(trigger.id), name=trigger.name or "", run_id=execution.run_id)
    if not private:
        conversation_id = (await automation_conversation(ref, someone)).id
    message_id = getattr(execution.state, "message_id", "")
    asked = await FlowMessage.get_by_id(message_id) if message_id else None
    # Deleted or moved while the run worked: the answer is still posted, as no reply.
    beside = asked is not None and str(asked.conversation_id or "") == str(conversation_id)
    made_by = [trigger.typeid]
    if execution.process_id:
        made_by.append(TypeId(f"agentic_process-{execution.process_id}"))
    if asked is not None:
        made_by.append(asked.typeid)
    return await post_message(
        conversation_id, text,
        kind=FlowMessageKind.USER if private else FlowMessageKind.AUTOMATION_RESULT,
        sender_name=trigger.name or "Automation",
        someone=someone,
        files={CARD_FILE: value_json(value)} if value is not None else None,
        private=private,
        reply_to_id=str(asked.id) if beside else "",
        made_by=made_by,
        automation=await mark_of(ref, "done"),
    )

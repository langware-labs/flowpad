"""Boot lift: a message an automation wrote before messages carried their ``AutomationMark`` gets it.

It is what every screen starts such a message with: which automation, what it does, how it ended, why it came. Read from
the message's own card and from the rule it belongs to; a rule that is gone leaves its name and how it ended. A wait
still called ``Reply to “<the words of the question>”`` gets the name a new one has, who was asked and where, and so
does its conversation unless a person renamed that. Texts, dates, what was read and the order of the list stay.
Once per database (a marker beside it says so); a second run would find nothing.
Approved by the user (2026-12-31): "Update them once".
"""

from __future__ import annotations

from collections.abc import Awaitable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from flow_sdk.app.automation_message import find_automation_conversation, mark_of, trigger_id_of
from flow_sdk.schema.data_spec.automation_spec import AutomationRef

MARKER = "automation_marks.updated"


@dataclass
class Report:
    dry_run: bool = True
    moved: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        out = [f"automation messages: {'would update' if self.dry_run else 'updated'} {len(self.moved)}"]
        if self.failed:
            out.append("automation messages: NOT updated: " + ", ".join(self.failed))
        return out


async def lift(*, dry_run: bool = True, db_path: str | None = None) -> Report:
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.builtin.flow_message import DeliveryStatus, FlowMessage, FlowMessageKind  # noqa: PLC0415
    from flow_sdk.builtin.trigger import Trigger  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    async def unmarked(field: str, value: str) -> list:
        return await FlowMessage.get_all(QueryFilter(match=ExpressionNode(op=QueryOp.AND, operands=[
            ExpressionNode(op=QueryOp.EQ, operands=[field, value]),
            ExpressionNode(op=QueryOp.IS_NULL, operands=["automation"]),
        ]))) or []

    report = Report(dry_run=dry_run)
    marker = Path(db_path or get_instance_settings().db_path).parent / MARKER
    if marker.exists():
        return report
    # Names first: a mark holds its automation's name.
    for rule in await Trigger.every():
        if rule.awaits_reply and rule.name.startswith("Reply to "):
            await _each(report, rule, _rename(rule, dry_run))
    for message in await unmarked("kind", FlowMessageKind.AUTOMATION_RESULT.value):
        conv = await Conversation.get_by_id(str(message.conversation_id or ""))
        await _each(report, message, _mark(message, trigger_id_of(conv), getattr(conv, "title", None), dry_run))
    for draft in await unmarked("delivery_status", DeliveryStatus.DRAFT.value):
        rule = draft.first_context_of_type(Trigger.get_type(), bucket="private")
        if draft.is_private and rule:
            await _each(report, draft, _mark(draft, rule.id, draft.sender_name, dry_run))
    if not dry_run and not report.failed:
        marker.touch()
    return report


async def _each(report: Report, row: Any, work: Awaitable[bool]) -> None:
    try:
        if await work:
            report.moved.append(str(row.id)[:8])
    except Exception as e:  # noqa: BLE001 — one bad row never stops the boot's pass
        report.failed.append(f"{str(row.id)[:8]} ({e})")


async def _rename(rule: Any, dry_run: bool) -> bool:
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
    from flow_sdk.builtin.reply_callbacks import wait_name  # noqa: PLC0415
    from flow_sdk.fs_store.operations.trigger_log import rename_rule  # noqa: PLC0415

    old = rule.name
    new = await wait_name(await FlowMessage.get_by_id(str(rule.awaits_reply).removeprefix("flow_message-")))
    if new.startswith("Reply to "):  # nobody and nowhere known: it is called what it was
        return False
    if not dry_run:
        rule.name = new
        await rule.save_run_state("name")
        rename_rule(old, new)
        conv = await find_automation_conversation(str(rule.id))
        if conv is not None and conv.title == old:
            conv.title = new
            await conv.save(None, notify=False)
    return True


async def _mark(message: Any, trigger_id: str, name: Optional[str], dry_run: bool) -> bool:
    from flow_sdk.builtin.trigger import Trigger  # noqa: PLC0415

    if not trigger_id:
        return False
    if not dry_run:
        rule = await Trigger.get_by_id(trigger_id)
        # An app message's status is its app's, which moves with the work.
        status = None if message.app is not None else (message.card() or {}).get("status") or "done"
        mark = await mark_of(AutomationRef(trigger_id=trigger_id, name=(rule.name if rule else name) or ""), status)
        await message.save_fields({"automation": mark.model_dump(mode="json")})
    return True

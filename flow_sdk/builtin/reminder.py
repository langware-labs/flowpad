"""A person's reminder: one thing is off their "needs you" list now, and back on top of it at a time.

The same for a session, a message, an event and a task (docs/needs-you.md "Dismiss and Remind me"): a one-time
schedule trigger whose one action, ``remind``, names the thing. The trigger is the only clock; what hides the thing
meanwhile is a session's own dismissal, or the ``NeedsYouMark`` that names the trigger. One waits per thing.

It is the person's: Calendar and the "needs you" lists show it (they read the triggers themselves), the Automations
page and the session do not.
"""

from datetime import datetime, timezone
from typing import Optional

from flow_sdk.builtin.needs_you_mark import NeedsYouMark
from flow_sdk.builtin.trigger import Trigger
from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp
from flow_sdk.schema.data_spec.trigger_action import STORED_REMIND, ActionType, TriggerAction
from flow_sdk.schema.data_spec.trigger_types import TriggerType
from flow_sdk.utils.loop_locks import keyed_loop_lock, new_registry

#: One reminder at a time is set per thing: two at once would each miss the other, and both would wait.
_SETTING = new_registry()


async def waiting(about: Optional[str] = None) -> list[Trigger]:
    """The reminders still to come; only those on ``about`` when given."""
    from flow_sdk.automations.lifecycle import status  # noqa: PLC0415

    match = [
        ExpressionNode(op=QueryOp.IN, operands=["action.action_type", list(STORED_REMIND)]),
        ExpressionNode(op=QueryOp.IS_NULL, operands=["ended_reason"]),
    ]
    if about:
        match.append(ExpressionNode(op=QueryOp.EQ, operands=["action.target_type_id", about]))
    rows = await Trigger.get_all(QueryFilter(match=ExpressionNode(op=QueryOp.AND, operands=match)))
    return [t for t in rows if status(t) == "active"]


async def remind(target: str, at: datetime, *, name: str, basis: str = "", about: str = "", prompt: str = "") -> Trigger:
    """Take ``target`` off its list as it is now (``basis``, as ``NeedsYouMark`` has it) and bring it back at ``at``,
    in place of the reminder it already has. ``about``: the thing itself, where ``target`` is not one (a repeating
    event's next date). ``prompt``: sent to a session then. Raises ``ValueError`` with the words a caller shows."""
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415
    from flow_sdk.builtin.trigger_arming import arm_trigger  # noqa: PLC0415
    from flow_sdk.core.entity.entity_model import Entity  # noqa: PLC0415

    at = at.astimezone()
    if at <= datetime.now(timezone.utc):
        raise ValueError("Pick a time in the future.")
    about = about or target
    thing = await Entity.get_by_typeid(about)
    if thing is None:
        raise ValueError("What this reminds of no longer exists.")
    session = isinstance(thing, AgenticProcess)
    if session and thing.hub_route:
        raise ValueError("A session that runs on another machine can't have a reminder.")
    async with keyed_loop_lock(_SETTING, target):
        mark = None if session else await NeedsYouMark.of(target)
        before = [mark.reminder] if mark else [str(t.id) for t in await waiting(about)]
        rule = Trigger(
            name=" ".join(name.split())[:60] or "Reminder",
            trigger_type=TriggerType.SCHEDULE,
            sched_trigger_type="date",
            expr=at.isoformat(timespec="seconds"),
            actions=[TriggerAction(action_type=ActionType.REMIND, target_type_id=about, prompt=prompt.strip() or None)],
            project_id=getattr(thing, "project_id", None),
            scope="user",
        )
        await rule.save()
        if mark:
            await mark.put_off(basis, str(rule.id))
        else:
            await thing.set_dismissed(True)
        await arm_trigger(rule, replace=True)
        for old in filter(None, before):
            await cancel(old)
    return rule


async def cancel(reminder_id: str) -> None:
    """Remove a waiting reminder. What it was about stays off its list, as dismissed."""
    rule = await Trigger.get_by_id(reminder_id)
    if rule is not None:
        await rule.cancel()

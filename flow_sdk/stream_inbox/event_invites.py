"""Flowpad events between people: an invitation and its answers travel as conversation messages
(``event_invite_spec``), and each person's own calendar holds the event.

A message from the hub that carries an invitation naming this machine's person becomes an entry on their
own calendar (``take``). What the invited people answered is read by the organizer's calendar when it is
pulled (``answers_in``). The calendar is whichever driver holds Flowpad's own events (``own_events``) —
found by what it declares, never by name.
What this machine's person sends is written by the surface that sends it (it already has the entry).
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from flow_sdk.contacts.identity import email_key, user_key

logger = logging.getLogger(__name__)

_UNSUBSCRIBE: list = []
_INFLIGHT: set = set()


def own_calendar_driver() -> Optional[Any]:
    """The loaded driver whose sources hold a person's own Flowpad events, or None."""
    from flow_sdk.ingest.driver_runtime import DRIVERS  # noqa: PLC0415

    return next((d for _key, d in DRIVERS.items() if getattr(d.cls, "own_events", False)), None)


async def ensure_user_calendar():
    """The local person's own calendar: made once, kept active. None when no driver holds own events."""
    from flow_sdk.builtin.data_source import DataSource, SourceStatus  # noqa: PLC0415
    from flow_sdk.tasks.cos import _adopt_unindexed  # noqa: PLC0415
    from flow_sdk.tasks.identity import LOCAL_USER  # noqa: PLC0415

    driver = own_calendar_driver()
    if driver is None:
        return None
    provider, key = driver.provider, driver.cls.identity_config_key
    source = await DataSource.find_for_account(provider, key, LOCAL_USER)
    if source is None:
        source = await _adopt_unindexed(provider, key, LOCAL_USER, name=driver.title or provider)
    wanted = {"status": SourceStatus.ACTIVE.value, "account_key": LOCAL_USER}
    changed = [f for f, v in wanted.items() if getattr(source, f, None) != v]
    if not changed and source.exist_in_db:
        return source
    for field in changed:
        setattr(source, field, wanted[field])
    return await source.save()


async def _my_keys() -> set[str]:
    """Everything the local person is known by: who is signed in, and the accounts on their own profile."""
    from flow_sdk.builtin.user import User  # noqa: PLC0415
    from flow_sdk.tasks.identity import local_email, local_user_id  # noqa: PLC0415

    me = await User.get_local()
    return {email_key(local_email()), user_key(local_user_id()), *(me.person_keys if me is not None else ())} - {""}


async def _on_calendar(source: Any, event_id: str) -> Any:
    """The entry ``event_id`` already has on this calendar, or None."""
    from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415

    return await SourceItem.get_one({"data_source_id": str(source.id), "item_key": event_id})


async def answers_in(conversation_id: str, event_id: str) -> dict[str, str]:
    """What each invited person last answered to ``event_id`` in the conversation its invitation was sent in:
    ``{address: answer}``. Read from the messages themselves, so an answer counts whether or not its sender's
    messages are held for approval — the organizer invited them."""
    from flow_sdk.builtin.flow_message import FlowMessage, carried_value  # noqa: PLC0415
    from flow_sdk.schema.data_spec.event_invite_spec import EVENT_ANSWER_TYPE, EventAnswer  # noqa: PLC0415

    answers: dict[str, str] = {}
    messages = await FlowMessage.get_all({"conversation_id": str(conversation_id)}) or []
    for message in sorted(messages, key=lambda m: str(m.created_date or "")):
        carried = carried_value(message.attachment, EVENT_ANSWER_TYPE)
        if carried is None:
            continue
        answer = EventAnswer.model_validate(carried[1])
        if answer.event_id == event_id:
            answers[answer.attendee.strip().lower()] = answer.answer
    return answers


async def take(message_id: str) -> bool:
    """Put the invitation one arrived message carries on the person's own calendar. Returns whether it
    did: False for a message that invites nobody here. (An ANSWER is not taken here: the calendar reads the answers of its
    own events when it is pulled — ``answers_in``.)"""
    from flow_sdk.builtin.flow_message import FlowMessage, carried_value  # noqa: PLC0415
    from flow_sdk.schema.data_spec.event_invite_spec import EVENT_INVITE_TYPE, EventInvite  # noqa: PLC0415

    message = await FlowMessage.get_one({"id": message_id}) if message_id else None
    if message is None:
        return False
    invited = carried_value(message.attachment, EVENT_INVITE_TYPE)
    if invited is None:
        return False
    invite = EventInvite.model_validate(invited[1])
    # Only someone it names is invited.
    mine = await _my_keys()
    if not any(user_key(p.address) in mine for p in invite.attendees):
        return False
    source = await ensure_user_calendar()
    if source is None:
        return False
    said = {
        "title": invite.title, "text": invite.text or None,
        "start": invite.start.isoformat(), "end": invite.end.isoformat(), "all_day": invite.all_day,
        "location": invite.location,
    }
    held = await _on_calendar(source, invite.event_id)
    if held is not None:
        # The same message again changes nothing. Another one is the invitation again -- its organizer moved the
        # event: the entry follows, and keeps the answer given.
        if held.data.message_id == str(message.id):
            return False
        # Several can arrive at once (a sender just trusted): an older invitation never undoes a later one.
        last = await FlowMessage.get_one({"id": held.data.message_id}) if held.data.message_id else None
        if last is not None and last.created_date and message.created_date and message.created_date < last.created_date:
            return False
        await source.update_item(str(held.id), {**said, "message_id": str(message.id)})
        return True
    await source.create_item({
        "uid": invite.event_id, **said, "my_answer": "none",
        "organizer": {"name": invite.organizer.name, "address": invite.organizer.address},
        "attendees": [{"name": p.name, "address": p.address, "me": user_key(p.address) in mine} for p in invite.attendees],
        "conversation_id": str(message.conversation_id or ""), "message_id": str(message.id),
    })
    return True


async def _safely(message_id: str) -> None:
    try:
        if await take(message_id):
            logger.info("[event-invites] message %s: its invitation is on the calendar", message_id)
    except Exception:  # noqa: BLE001 — one message's invitation must not take the bus down
        logger.exception("[event-invites] message %s was not put on the calendar", message_id)


def start() -> None:
    """Listen for conversation messages from the hub. Idempotent."""
    if _UNSUBSCRIBE:
        return
    from flow_sdk.stream_inbox.stream_inbox_on_tag import CONVERSATION_MESSAGE_TAG  # noqa: PLC0415
    from flow_sdk.tags import on_tag  # noqa: PLC0415

    async def _on(event) -> None:
        from flow_sdk.request_context.detached import add_detached_done_callback, create_detached_task  # noqa: PLC0415

        message_id = str((event.data or {}).get("entity_id") or "")
        task = create_detached_task(_safely(message_id), name="event-invites")
        _INFLIGHT.add(task)
        add_detached_done_callback(task, _INFLIGHT.discard)

    _UNSUBSCRIBE.append(on_tag(CONVERSATION_MESSAGE_TAG, _on))

"""Which Flowpad user a just-trusted sender is: the ``contact-match`` block, run like a task recap.

Trusting a sender who is not a Flowpad user (``User.trust_senders``) starts one small-model call over the
address book (the same email needs no call: ``User.upsert_contact`` already keeps it one row). Its answer waits on the contact as
``match_candidate`` — the row's "?" — until the user answers ``accept`` (Match) or ``refuse`` (Not them).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Awaitable, Callable

from flow_sdk.schema.data_spec.compute_call_spec import CallRecord
from flow_sdk.schema.data_spec.contact_match_spec import ContactMatchDigestSpec, ContactMatchPerson
from flow_sdk.schema.data_spec.returned_value_spec import ExitCode, ReturnedValue

if TYPE_CHECKING:
    from flow_sdk.builtin.compute_op import ComputeOp
    from flow_sdk.builtin.user import User

#: One start at a time, so two Trust clicks cannot both start a call for one contact.
_STARTING = asyncio.Lock()
MAX_MESSAGES = 5
MAX_MESSAGE_CHARS = 300


async def _block() -> "ComputeOp":
    from flow_sdk.builtin.compute_op import ComputeOp  # noqa: PLC0415

    op = await ComputeOp.by_name("contact-match")
    if op is None or not op.is_system():
        raise LookupError("This Flowpad has no contact-match block")
    return op


async def _people(contact: "User") -> list["User"]:
    """The Flowpad users this contact may be: every other contact with a hub id, but the user, the
    blocked and those the user already said this one is not."""
    from flow_sdk.builtin.user import User  # noqa: PLC0415

    self_ids = await User.self_ids()
    excluded = {str(contact.id), *contact.match_refused, *self_ids}
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

    # Only contacts the hub knows (a hub id): the query carries that, not a walk of every contact.
    on_hub = QueryFilter(match=ExpressionNode(op=QueryOp.IS_NOT_NULL, operands=["user_id"]))
    return [row for row in await User.get_all(on_hub) or []
            if row.user_id and not row.blocked and not row.uname
            and str(row.id) not in excluded and row.user_id not in self_ids]


async def match_digest(contact: "User", people: list["User"]) -> ContactMatchDigestSpec:
    from flow_sdk.stream_inbox.trust import _messages_where  # noqa: PLC0415

    profile = contact.profiles[0]
    wrote = [m for m in await _messages_where("sender", "$LIKE", f"%{profile.address}%") if contact.is_sender(m.sender)]
    wrote.sort(key=lambda m: str(m.sent_at or m.created_date or ""))
    return ContactMatchDigestSpec(
        channel=profile.channel, address=profile.address, display_name=contact.name or profile.name or "",
        messages=[" ".join((m.text or "").split())[:MAX_MESSAGE_CHARS] for m in wrote[-MAX_MESSAGES:]],
        people=[ContactMatchPerson(id=str(p.id), display_name=p.name or "", email=p.email or "",
                                   profiles=[f"{q.channel}:{q.address}" for q in p.profiles]) for p in people],
    )


async def _restamp(*contacts: "User") -> None:
    from flow_sdk.stream_inbox.trust import restamp_contacts  # noqa: PLC0415

    await restamp_contacts([c for c in contacts if c is not None])


async def _set(contact_id: str, **fields) -> "User | None":
    """Set the match fields on the row as it is now; the rest of it stays."""
    from flow_sdk.builtin.user import User  # noqa: PLC0415

    contact = await User.get_by_id(contact_id)
    if contact is None:  # matched or deleted meanwhile
        return None
    for name, value in fields.items():
        setattr(contact, name, value)
    return await contact.save()


async def start_match(contact: "User") -> CallRecord | None:
    """Look for the Flowpad user *contact* is, in the background. None when there is nothing to look at:
    a Flowpad user already, a question already open, or nobody in the book to be."""
    from flow_sdk.builtin.user import User  # noqa: PLC0415

    contact_id = str(contact.id)
    async with _STARTING:
        contact = await User.get_by_id(contact_id) or contact
        if contact.user_id or contact.match_candidate or contact.match_call or not contact.profiles:
            return None
        people = await _people(contact)
        if not people:
            return None
        op = await _block()
        digest = await match_digest(contact, people)
        ids = {p.id for p in digest.people}
        named = asyncio.Event()

        async def keep(run: Callable[[], Awaitable[ReturnedValue]]) -> ReturnedValue:
            await named.wait()  # the row names this call before its answer can land
            answer = await run()
            found = answer.value.candidate if answer.exit_code is ExitCode.OK and answer.value is not None else None
            fields = {"match_call": None}
            if found in ids:
                fields |= {"match_candidate": found, "match_reasons": list(answer.value.reasons)}
            await _restamp(await _set(contact_id, **fields))
            return answer

        call = await op.start(input=digest, around=keep)
        try:
            await _restamp(await _set(contact_id, match_call=call.call_id))
        finally:
            named.set()
        return call


async def accept(contact: "User", target: "User") -> "User":
    """*contact* is *target*: its profiles and trust move onto *target*, and its own row goes."""
    for profile in contact.profiles:
        target = await target.add_profile(profile.channel, profile.address, profile.name)
    now = datetime.now(timezone.utc)
    target.linked_at = {**target.linked_at, **{f"{p.channel}:{p.address}": now for p in contact.profiles}}
    target = await target.save()
    if contact.trusted and not target.trusted:
        target = await target.set_trusted(True)
    await contact.delete()
    await _restamp(target)
    return target


async def refuse(contact: "User") -> "User":
    """*contact* is not its candidate: the question closes, and that person is never suggested again."""
    if contact.match_candidate:
        contact.match_refused = [*contact.match_refused, contact.match_candidate]
    contact.match_candidate, contact.match_reasons = None, []
    contact = await contact.save()
    await _restamp(contact)
    return contact


__all__ = ["accept", "match_digest", "refuse", "start_match"]

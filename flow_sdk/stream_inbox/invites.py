"""Calendar invites on channel messages: answer one Yes / No / Maybe.

An invite is a message carrying a ``text/calendar`` file (``METHOD:REQUEST``). ``answer_invite`` reads
it, writes the iTIP ``METHOD:REPLY`` for the account owner (``flow_sdk.sources.calendar``), has the
channel's driver mail it to the organizer (``InviteAnswering``), and keeps the answer as local state on
the message — ``SourceItem.rsvp``, projected to ``FlowMessage.rsvp`` — the way ``reactions`` are kept.
The reply mail itself is recorded in the conversation like any message we send.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from flow_sdk.sources.calendar import Answer, CalendarInvite, parse_invite, reply_ics

if TYPE_CHECKING:  # pragma: no cover
    from flow_sdk.builtin.flow_message import FlowMessage

_CALENDAR_SUFFIX = ".ics"  # the extension the asset registry opens as a calendar (``AssetEditor.ICS``)


def invite_of(message: FlowMessage) -> Optional[CalendarInvite]:
    """The invite a message's calendar file holds, or None when it carries none."""
    from flow_sdk.builtin.flow_message import AttachmentType  # noqa: PLC0415
    from flow_sdk.stream_inbox.projection import message_file_path  # noqa: PLC0415

    for attachment in message.attachment or []:
        rel = str(attachment.data or "")
        if attachment.attachment_type != AttachmentType.FILE or not rel.lower().endswith(_CALENDAR_SUFFIX):
            continue
        path = message_file_path(str(message.id), rel)
        invite = parse_invite(path.read_bytes()) if path.is_file() else None
        if invite is not None:
            return invite
    return None


def _attendee(source: Any, invite: CalendarInvite) -> str:
    """The account owner's address among the invite's attendees."""
    from flow_sdk.stream_inbox.projection import is_self_address  # noqa: PLC0415

    mine = next((address for address in invite.attendees if is_self_address(source, address)), "")
    if not mine:
        raise ValueError("this invite does not list you as an attendee")
    return mine


async def answer_invite(message: FlowMessage | str, answer: Answer) -> None:
    """Answer the invite ``message`` carries with ``answer`` (accepted / declined / tentative)."""
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415
    from flow_sdk.stream_inbox.reactions import resolve_channel_message  # noqa: PLC0415

    source, driver, item = await resolve_channel_message(message, verb="answer")
    if not isinstance(message, FlowMessage):
        message = await FlowMessage.get_one({"source_item_id": str(item.id)})
    invite = invite_of(message) if message is not None else None
    if invite is None or invite.method != "REQUEST":
        raise ValueError("this message carries no calendar invite to answer")
    ics = reply_ics(invite, _attendee(source, invite), answer)  # refuses an answer that is not one of ANSWERS
    subject = f"{answer.capitalize()}: {invite.summary or item.name or ''}".strip()
    await driver.answer_invite(source, item.origin, ics, subject, invite.organizer)
    for row in (item, message):  # the truth on the item, its projection on the message the surface reads
        if row.rsvp != answer:
            row.rsvp = answer
            await row.save()

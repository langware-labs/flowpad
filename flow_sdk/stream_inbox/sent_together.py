"""One session sends the same request to several people: its conversations are one row in the Stream Inbox.

The session and the title say so, with no model: filing (``filing.py``) reads only what other people
write, one conversation at a time, and would guess at each.
"""

from __future__ import annotations

from datetime import datetime, timezone

from flow_sdk.builtin.conversation import Conversation
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.schema.data_spec.message_filing_spec import MessageFilingSpec
from flow_sdk.stream_inbox.filing import WEEK, fileable


def _has_subject(conversation: Conversation) -> bool:
    """Whether the title says what it is about: without ``--title`` it is only who it is with."""
    rest = (conversation.title or "").casefold()
    for member in conversation.members or []:
        for key in ("name", "email", "user_id"):
            rest = rest.replace(str(member.get(key) or "").casefold(), "")
    return bool(rest.strip(" ,"))


async def group_sent_together(conversation: Conversation, session: TypeId) -> None:
    """``session`` opens ``conversation`` (its first message is about to be saved): group what it sent this
    week under this title, under the one that began first. All of them are placed, not only this one:
    parallel sends are linked in any order. One that was filed before, or by hand, stays where it is."""
    from flow_sdk.app.actions.notification_action import SESSION_ROLE  # noqa: PLC0415
    from flow_sdk.stream_inbox.projection import default_owner  # noqa: PLC0415

    if conversation.message_count or not _has_subject(conversation):
        return
    since = datetime.now(timezone.utc) - WEEK
    sent = [c for c in await Conversation.get_all({"title": conversation.title})
            if c.created_date >= since and c.get_context_entry_data(session) == SESSION_ROLE]
    if len(sent) < 2:
        return
    first, *later = sorted(sent, key=lambda c: c.created_date)
    owner = str(await default_owner())
    for each in filter(fileable, later):
        try:
            await each.set_stream_inbox_parent(str(first.id), owner, filing=MessageFilingSpec(by="session"))
        except ValueError:   # it has children of its own, or is not in the person's own Stream Inbox
            continue

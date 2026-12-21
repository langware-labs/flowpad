"""``EmailAddressing`` — how a mail source reads the application's send arguments.

Shared by every source whose channel is email, because the rule is email's, not a provider's: a
reply to a known message keeps the exchange one thread on the recipient's side; a bare send to
``to`` starts a new one, and only then does ``subject`` mean anything.
"""
from __future__ import annotations

from email.message import EmailMessage, Message
from typing import Optional

from flow_sdk.sources.values.items import ArchiveData, ArchiveItem, EmailMessageData, UserProfile
from flow_sdk.sources.values.origin import CloudOrigin


class EmailAddressing:
    """Mixed into a mail ``Source``; ``origin`` and ``provider`` are the source's own."""

    def message_for(
        self, *, thread_key: str, to: str, text: str, subject: str = "", in_reply_to: str = "", conversation_id: str = ""
    ) -> tuple[EmailMessageData, Optional[CloudOrigin]]:
        answered = str(in_reply_to or "").strip()
        if answered:
            # The reply keeps its subject (``Re: <the answered subject>``): the sent copy is recorded
            # with it, and a provider that does not derive one itself sends it.
            return EmailMessageData(text=text, subject=subject or None), self.origin(answered)  # type: ignore[attr-defined]
        recipients = self.people(to)
        if not recipients:
            raise ValueError(f"a {self.provider} send needs a recipient address in `to`")  # type: ignore[attr-defined]
        return EmailMessageData(text=text, subject=subject or None, recipients=recipients), None

    def archive_report(self, key: str, archived: bool) -> ArchiveItem:
        """The report that the message keyed ``key`` was archived in the mailbox, or is back in its inbox."""
        return ArchiveItem(
            origin=self.origin(f"{key}#archive"),  # type: ignore[attr-defined]
            data=ArchiveData(target=self.origin(key), archived=archived),  # type: ignore[attr-defined]
        )

    def people(self, addresses: str) -> tuple[UserProfile, ...]:
        """A comma-separated address line as recipients (the To or Cc line)."""
        return tuple(
            UserProfile(origin=self.origin(a), address=a)  # type: ignore[attr-defined]
            for a in (x.strip() for x in str(addresses or "").split(","))
            if a
        )


__all__ = ["EmailAddressing"]


def calendar_part(message: Message) -> Optional[bytes]:
    """The bytes of a message's first ``text/calendar`` part (an invite rides inline, beside its
    text and html, where an attachment walk never looks), or None."""
    part = next((p for p in message.walk() if p.get_content_type() == "text/calendar"), None)
    payload = part.get_payload(decode=True) if part is not None else None
    return payload if isinstance(payload, bytes) and payload else None


def add_calendar_reply(message: EmailMessage, ics: str) -> None:
    """Carry an iTIP ``METHOD:REPLY`` body as the ``text/calendar`` alternative calendar servers act on."""
    message.add_alternative(ics, subtype="calendar", params={"method": "REPLY"})

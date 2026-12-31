"""``EmailAddressing`` — how a mail source reads the application's send arguments.

Shared by every source whose channel is email, because the rule is email's, not a provider's: a
reply to a known message keeps the exchange one thread on the recipient's side; a bare send to
``to`` starts a new one, and only then does ``subject`` mean anything.
"""
from __future__ import annotations

import re
from email.message import EmailMessage, Message
from typing import ClassVar, Iterable, Optional

from flow_sdk.schema.data_spec.contact_profile_spec import AddressKind, fold_address
from flow_sdk.sources.values.items import ArchiveData, ArchiveItem, EmailMessageData, UserProfile
from flow_sdk.sources.values.origin import CloudOrigin


def addresses(people: Iterable[UserProfile]) -> list[str]:
    """The address of each of ``people``, those with none left out."""
    return [a for p in people if (a := str(p.address or p.origin.key or "").strip())]


def sender_vouched(message: Message, address: str) -> bool:
    """Whether the receiving server found that ``message`` came from ``address``, the ``From`` it claims.

    ``From`` is whatever its writer typed. The server that took the mail in checked it and wrote what it found
    in ``Authentication-Results``, above every header the mail arrived with, so only the first one is read.
    DMARC settles it either way. With no DMARC answer, SPF or DKIM must have passed for the address's own
    domain. A mail the server did not judge (no such header) is taken as it is.
    """
    verdict = str(message.get("Authentication-Results") or "").lower()
    if not verdict or "dmarc=pass" in verdict:
        return True
    domain = re.escape(address.rpartition("@")[2].lower())
    return "dmarc=fail" not in verdict and bool(re.search(rf"\b(?:spf|dkim)=pass\b[^;]*[=@.]{domain}(?![\w.-])", verdict))


class EmailAddressing:
    """Mixed into a mail ``Source``; ``origin`` and ``provider`` are the source's own."""

    address_kind: ClassVar[AddressKind] = AddressKind.EMAIL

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
        """The report that the message keyed ``key`` was archived in the mailbox, or is back among its incoming mail."""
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

    def copies(self, cc: str, *, to: str, own: Iterable[str] = ()) -> tuple[UserProfile, ...]:
        """The Cc line of a mail to ``to``: each address of ``cc`` once, never one of ``to`` or our own."""
        ours = getattr(self, "address", "") or self.config.get("address") or ""  # type: ignore[attr-defined]
        seen = {fold_address(a) for a in (*(p.address for p in self.people(to)), *own, ours)}
        out = []
        for person in self.people(cc):
            if fold_address(person.address) not in seen:
                seen.add(fold_address(person.address))
                out.append(person)
        return tuple(out)


__all__ = ["EmailAddressing", "addresses"]


def calendar_part(message: Message) -> Optional[bytes]:
    """The bytes of a message's first ``text/calendar`` part (an invite rides inline, beside its
    text and html, where an attachment walk never looks), or None."""
    part = next((p for p in message.walk() if p.get_content_type() == "text/calendar"), None)
    payload = part.get_payload(decode=True) if part is not None else None
    return payload if isinstance(payload, bytes) and payload else None


def add_calendar_reply(message: EmailMessage, ics: str) -> None:
    """Carry an iTIP ``METHOD:REPLY`` body as the ``text/calendar`` alternative calendar servers act on, and as an
    ``invite.ics`` file: a mail service that drops the bare alternative (Gmail's API does) still delivers the answer."""
    message.add_alternative(ics, subtype="calendar", params={"method": "REPLY"})
    message.add_attachment(ics.encode(), maintype="application", subtype="ics", filename="invite.ics")

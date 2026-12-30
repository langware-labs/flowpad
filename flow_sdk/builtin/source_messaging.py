"""Sending through a source — a reply, a new message, the wait for an answer — split out of ``data_source.py`` as
it was. ``DataSource`` inherits it."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from flow_sdk.builtin.source_item import MessageSpec
from flow_sdk.ingest.driver_runtime import SendOutcome
from flow_sdk.schema.data_spec.source_item_spec import SourceItemSpec

if TYPE_CHECKING:
    from flow_sdk.builtin.conversation import Conversation


def _plain_text_of(html: str) -> str:
    """The readable text of an HTML body: tags dropped, entities decoded, whitespace folded."""
    import html as html_lib  # noqa: PLC0415
    import re  # noqa: PLC0415

    body = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html or "")
    body = re.sub(r"(?i)<br\s*/?>|</(p|div|h[1-6]|li|tr)>", "\n", body)
    return re.sub(r"[ \t]+", " ", html_lib.unescape(re.sub(r"<[^>]+>", " ", body))).strip()


def _address_line(value) -> str:
    """``to`` / ``cc`` as one comma-separated line, from a string or a list."""
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v).strip() for v in value if str(v).strip())
    return str(value or "")


def _outcome_dict(outcome: SendOutcome) -> dict:
    """A send outcome on the wire: the id the channel assigned, whether it was only drafted, and
    whether the local copy was recorded (a SENT but unrecorded message must never be re-sent)."""
    return {
        "external_id": outcome.external_id,
        "status": str(outcome.status),
        "recorded": outcome.recorded,
        "artifact_id": outcome.artifact_id,
    }


def _normalize_message_id(value: object) -> str:
    """Comparable form of an RFC message id from a send or received header."""
    normalized = "".join(str(value or "").split()).casefold()
    if len(normalized) >= 2 and normalized[0] == "<" and normalized[-1] == ">":
        return normalized[1:-1]
    return normalized


class SourceMessaging:
    """Sending through a source."""

    def _refuse_when_paused(self) -> None:
        """A paused source sends nothing, as it reads nothing (``poll_refusal``): pausing is a person's decision."""
        from flow_sdk.builtin.data_source import SourceStatus  # noqa: PLC0415

        if self.status == SourceStatus.DISABLED.value:
            raise RuntimeError(self.poll_refusal())

    def reply_spec(self, item, *, body: str, files=(), quote: bool = True) -> MessageSpec:
        """The reply to ``item``, in THIS channel's shape.

        The one constructor a caller should reach for, because picking the class
        by hand is picking the addressing rule by hand: ``EmailMessageSpec``
        addresses the author, a ``ChannelMessageSpec`` addresses the channel, and a
        caller that guesses wrong on a Slack source sends the reply as a DM to
        the person instead of posting it where everyone is reading. The driver
        already knows which rule is its own (``outbound_spec``); ask it.

        Synchronous because every ``reply_to`` is a pure constructor — no I/O,
        so this is safe to call anywhere the item is in hand.
        """
        driver = self._driver()
        if driver is None:
            raise RuntimeError(f"no driver for {self.provider}")
        spec = driver.outbound_spec(self).reply_to(item, body=body, files=files)
        return spec if quote else spec.model_copy(update={"quote": False})

    async def copying(self, item, spec: MessageSpec) -> MessageSpec:
        """``spec``, the reply to ``item``, copied to the other people of the conversation ``item`` is in —
        unchanged on a channel whose people are not its recipients (``ChannelSpec.people``)."""
        from flow_sdk.builtin.agent_serve import conversation_of  # noqa: PLC0415
        from flow_sdk.stream_inbox.conversation_people import copied, copies_people  # noqa: PLC0415

        driver = self._driver()
        if not copies_people(driver):
            return spec
        cc = await copied(driver, await conversation_of(item, self), spec.to[0])
        return spec.model_copy(update={"cc": cc}) if cc else spec

    async def start(self, *, to: str, body: str, subject: str = "") -> "Conversation":
        """Open a conversation with *to* on this line — send the email, place the call, write the first chat
        message — and answer the Conversation it is. Its ``address`` is *to*, so it can be continued
        (``Conversation.send``) before anyone answers."""
        from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
        from flow_sdk.stream_inbox.projection import conversation_of_sent  # noqa: PLC0415

        self._refuse_when_paused()
        driver = self._driver()
        if driver is None or not driver.sends:
            raise RuntimeError(f"the {self.provider} driver cannot send")
        outcome = await driver.send(self, thread_key="", to=to, text=body, subject=subject)
        conversation_id = await conversation_of_sent(str(self.id), outcome, source=self)
        if not conversation_id:
            raise RuntimeError(f"the {self.provider} message to {to} was {outcome.status.value} but not recorded here")
        return await Conversation.get_one({"id": conversation_id})

    async def send(self, spec: MessageSpec) -> SendOutcome:
        """Deliver one outbound message through this source's driver.

        Message-shape validation belongs here rather than on each workflow
        surface: a direct SDK caller and ``blocks.StreamInbox`` must reject the same
        unsupported attachment or recipient shape before provider I/O begins.
        """
        from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415
        from flow_sdk.builtin.source_item import EmailMessageSpec  # noqa: PLC0415

        if len(spec.to) != 1:
            raise ValueError(f"exactly one recipient for now, got {len(spec.to)}")

        self._refuse_when_paused()
        driver = DataDriver.loaded(self.provider)
        if driver is None or not driver.sends:
            raise RuntimeError(f"the {self.provider} driver cannot send")
        return await driver.send(
            self,
            thread_key=spec.thread_key,
            to=spec.to[0],
            text=spec.body,
            subject=spec.subject if isinstance(spec, EmailMessageSpec) else "",
            in_reply_to=spec.reply_to_external_id,
            # Checked against the channel's own limits before any provider I/O (``resolve_files``).
            files=tuple(f.to_item() for f in spec.files),
            quote=spec.quote,
            **({"cc": _address_line(spec.cc)} if spec.cc else {}),
        )

    async def expect_reply(self, sent: SendOutcome) -> SourceItemSpec:
        """Sync until this source contains a reply to ``sent``.

        The caller owns the outer deadline. This method deliberately carries
        no second timeout, retry budget, or sleep that could disagree with it.
        Existing rows are checked before the first provider call so an already
        ingested reply returns without needless network I/O.
        """
        from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415
        from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415
        from flow_sdk.ingest.ingestor import ingest_items  # noqa: PLC0415
        from flow_sdk.ingest.sync import sync_source  # noqa: PLC0415

        expected = _normalize_message_id(sent.external_id)
        if not expected:
            raise ValueError("cannot expect a reply to a send with no external_id")
        driver = DataDriver.loaded(self.provider)

        while True:
            items = await SourceItem.get_all({"data_source_id": self.id})
            for item in items:
                if _normalize_message_id(item.reply_to_external_id) == expected:
                    return SourceItemSpec.model_validate(
                        {key: getattr(item, key) for key in SourceItemSpec.model_fields}
                    )
            if driver is not None and driver.finds_replies:
                reply = await driver.wait_for_reply(self, str(sent.external_id))
                await ingest_items([reply])
                return reply
            else:
                await sync_source(self, now=datetime.now(timezone.utc), trigger="reply")

    async def send_text(
        self,
        *,
        to: str,
        text: str,
        thread_key: str = "",
        subject: str = "",
        in_reply_to: str = "",
        cc: str = "",
        html: str = "",
    ) -> dict:
        from flow_sdk.builtin.agent_mailbox import on_list  # noqa: PLC0415
        from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415

        self._refuse_when_paused()
        driver = await DataDriver.find(self.provider or "")
        if driver is None or not driver.sends:
            raise RuntimeError(f"{self.provider} cannot send")
        # A blocked person is never written to, as they are never called (``agent_serve.call_refusal``).
        blocked = [a.strip() for a in f"{to},{cc}".split(",") if on_list(self.blocked_senders, a.strip(), self.channel)]
        if blocked:
            raise PermissionError(f"{', '.join(blocked)} is blocked on this line")
        if not (text or "").strip():
            if not (html or "").strip():
                raise ValueError("text is required")
            # An HTML-only email still carries a plain part (clients without HTML, and the record's text).
            text = _plain_text_of(html)
        extra = {k: v for k, v in (("cc", cc), ("html", html)) if v}
        outcome = await driver.send(
            self, thread_key=thread_key, to=to, text=text, subject=subject, in_reply_to=in_reply_to, **extra
        )
        return _outcome_dict(outcome)

    async def reply_to_item(self, item_id: str, text: str) -> dict:
        from flow_sdk.builtin.source_item import SourceItem  # noqa: PLC0415

        item = await SourceItem.get_one({"id": item_id, "data_source_id": self.id}) if item_id else None
        if item is None:
            raise LookupError(f"no item {item_id!r} on this source")
        if not (text or "").strip():
            raise ValueError("text is required")
        return _outcome_dict(await self.send(await self.copying(item, self.reply_spec(item, body=text))))

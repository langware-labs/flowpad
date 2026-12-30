"""``WhatsAppSource`` — a business number on Meta's Cloud API.

**Nothing to list.** The Cloud API has no endpoint that lists messages: inbound arrives once, as
a webhook POST from Meta, and if it is dropped it is gone. So this source is not ``Listable``;
``events_from_webhook`` turns Meta's envelope into the contract's events, and the application's
webhook route hands them to its one ingestion chokepoint.

Three more facts:

* **No echo of itself.** Our own outbound comes back only as a delivery ``status``, never as a
  message: what ``send`` returns is the only copy there will be.
* **No threads.** The conversation IS the pair (business number, person), so a conversation's
  key is the person's ``wa_id`` and a message lives in that person's scope —
  ``(whatsapp, <account>/messages/<wa_id>, <wamid>)`` — which is what lets a reply be routed
  from the answered message alone. A quote (``context.id``) is provenance, never membership.
* **The 24-hour window.** A free-form message is allowed only within 24h of the person's last
  one; outside it Meta accepts nothing but an approved template. An answer is inside the window
  by construction, so this sends plain text and lets Meta's own refusal surface when it is not.

Files and reactions:

* **A file is a media handle.** Inbound media arrives as an id, never bytes; the file's origin is
  ``(whatsapp, <account>/media, <media id>)`` — a stream of its own, so a media id can never be
  read as a message id — and ``open`` trades the id for a short-lived download link and reads it.
  Outbound, the bytes are uploaded to ``/media`` first and the message names the returned id; one
  file per message, the caption on the file.
* **A reaction is state, not a message.** It names the reacted message by its wamid in the same
  person's scope as the message itself, so it lands on the row that message was ingested under
  (ours included — a reaction to our reply names our wamid). One emoji per person: a new one
  replaces the old, and a removal carries no emoji at all.

Groups (Meta's Groups API):

* **A group is a conversation; its sender is still a person.** A message carries ``group_id`` beside
  ``from`` (the participant), so the conversation is the group — ``(whatsapp, <account>/groups,
  <group_id>)`` — and its messages live in the group's scope, ``(whatsapp, <account>/groups/<group_id>,
  <wamid>)``; the sender stays the person's own origin. Sends, replies and reactions into a group go
  to ``recipient_type: group`` with the group id as ``to``. A 1:1 chat is addressed exactly as before.
* **A group source** (config ``group``) is one group of the number: its hub claim chains under the
  number's account claim and routes only that group here, and everyone in the group may write —
  being in the group is the admission. The number's own source keeps its allowlist for 1:1 chats.
* **A group's own news is not a message.** ``group_*`` webhook fields (created, members joined or
  left, subject changed) carry ``value.groups``, never ``messages``; no record kind holds a
  conversation's title or members, so they yield nothing here. The group verbs (``create_group``,
  ``invite_link``, ``group_info`` ...) are Graph calls, so they work against Meta and against a
  service speaking its API alike.
"""
from __future__ import annotations

import asyncio
import json
import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Annotated, Any, AsyncGenerator, AsyncIterator, ClassVar, Mapping, Optional, Union

from pydantic import StringConstraints

from flow_sdk.builtin.source_item import MessageSpec
from flow_sdk.schema.data_spec.contact_profile_spec import AddressKind
from flow_sdk.sources import http
from flow_sdk.sources.binding import SourceBinding
from flow_sdk.sources.capabilities import (
    Arrival,
    Calls,
    ChannelCapabilitiesSpec,
    History,
    Link,
    People,
    ReadState,
    Seen,
    Threads,
)
from flow_sdk.sources.config import Sharing, SourceConfig, config_field
from flow_sdk.sources.credentials import ResolvedSecrets
from flow_sdk.sources.errors import (
    AccessDenied,
    NotFound,
    OutcomeUnknown,
    Rejected,
    SourceError,
    SourceUnavailable,
    Unsupported,
    is_transient,
)
from flow_sdk.sources.families import MessageSource
from flow_sdk.sources.files import FileSupport, check_files, read_file
from flow_sdk.sources.protocols import Verdict
from flow_sdk.sources.setup_steps import ReturnedValue, SourceUpdateSpec, setup_step
from flow_sdk.sources.values.event import DataSourceEvent, EventKind
from flow_sdk.sources.values.items import (
    FileItem,
    FileKind,
    MessageData,
    MessageFileData,
    MessageItem,
    ReactionData,
    ReactionItem,
    ReactionMode,
    UserProfile,
)
from flow_sdk.sources.values.origin import CloudOrigin

#: Graph's base — the default when the config's ``base_url`` is empty; a test points it at a loopback double.
GRAPH_API_BASE = "https://graph.facebook.com"
#: Pinned: Meta versions the whole surface and deprecates on a schedule, so the version is a fact
#: about this source, not a default to inherit from whatever Meta serves today.
GRAPH_VERSION = "v23.0"
#: A source is ABOUT one business number, and every conversation arrives through one webhook.
MESSAGES_STREAM = "messages"
#: Message types that are sentences someone wrote; a reaction or a system notice is not.
TEXTUAL = frozenset({"text", "button", "interactive"})
#: Where a media handle lives: beside the messages, never among them.
MEDIA_STREAM = "media"
#: Where a reaction report is keyed (by the wamid of the reaction itself).
REACTIONS_STREAM = "reactions"
#: Where a group conversation lives, and (narrowed by its id) the group's messages.
GROUPS_STREAM = "groups"
#: The webhook fields a new app subscription asks for: messages, and Meta's four group fields (a group's
#: news — created, people joining, renamed — arrives only to an app subscribed to them).
WEBHOOK_FIELDS = "messages,group_lifecycle_update,group_participants_update,group_settings_update,group_status_update"
#: What ``group_info`` reads: Meta's group fields.
GROUP_FIELDS = "subject,description,participants,total_participant_count,join_approval_mode"
#: Meta's message ``type`` for a file, by what the recipient's app shows. A voice note is an ``audio``
#: whose bytes are OGG/Opus — Meta tells them apart by the codec, and reports ``voice: true`` inbound.
WIRE_TYPE: dict[FileKind, str] = {
    FileKind.IMAGE: "image",
    FileKind.VIDEO: "video",
    FileKind.AUDIO: "audio",
    FileKind.VOICE: "audio",
    FileKind.DOCUMENT: "document",
    FileKind.STICKER: "sticker",
}
#: The inbound message types that carry a file, and the kind each is shown as.
MEDIA_TYPES: dict[str, FileKind] = {
    "image": FileKind.IMAGE,
    "video": FileKind.VIDEO,
    "audio": FileKind.AUDIO,
    "document": FileKind.DOCUMENT,
    "sticker": FileKind.STICKER,
}


class WhatsAppMessageSpec(MessageSpec):
    """Outbound WhatsApp message: the generic shape, chat-targeted replies — the person, or the group.

    No extra fields — WhatsApp has no subject, and templates, media and
    interactive replies are explicit non-goals for now (the driver sends plain
    text inside the 24-hour window).
    """

    @classmethod
    def reply_to(cls, m, *, body: str, files=()) -> "WhatsAppMessageSpec":
        """A reply to inbound message ``m`` — a pure constructor, no I/O.

        WhatsApp replies target the CHAT, and the chat IS the thread: a 1:1
        conversation is the pair (business number, wa_id), a group's is the
        group — so ``to`` and ``thread_key`` carry the same id (a wa_id, or the
        group id: a reply in a group goes to the group, never privately to
        whoever wrote) and there is nothing to derive. The
        replied-to id rides ``reply_to_external_id`` and becomes Meta's
        ``context`` — which renders as a quote and does not start a thread,
        because WhatsApp has none.
        """
        thread_key = str(getattr(m, "thread_key", "") or "")
        return cls(
            to=[thread_key],
            body=body,
            thread_key=thread_key,
            reply_to_external_id=str(getattr(m, "external_id", "") or ""),
            files=list(files),
        )


class WhatsAppMessageData(MessageData):
    spec_kind: ClassVar[str] = "ingest.message.whatsapp"
    digest_exclude: ClassVar[frozenset[str]] = frozenset({"raw"})

    raw: Optional[dict] = None


class WhatsAppConfig(SourceConfig):
    """What a whatsapp source is configured with. Its secrets are the credential in auth, never here.

    Every field may start empty: a source is created first and set up by its wizard, step by step
    (setup_wizards) — verify says which value is still missing."""

    phone_number_id: Annotated[str, StringConstraints(strip_whitespace=True)] = ""
    #: Proves the callback URL is yours: made by the setup, held by the hub, which answers Meta's handshake.
    verify_token: Annotated[str, StringConstraints(strip_whitespace=True)] = ""
    #: The Meta app the number belongs to — what the webhook is subscribed on.
    app_id: Annotated[str, StringConstraints(strip_whitespace=True)] = ""
    #: The WhatsApp Business Account the number is in — what the app is subscribed to.
    waba_id: Annotated[str, StringConstraints(strip_whitespace=True)] = ""
    #: The person's own number the test mode was proven on (a Meta test recipient).
    test_recipient: str = config_field("", sharing=Sharing.PRIVATE)
    #: Who may drive the owning agent from this number (wa_ids); the row keeps it as allowed_senders.
    allowed_senders: list[Annotated[str, StringConstraints(pattern=r"^[0-9]+$")]] = []
    #: Where Graph is. Empty means Meta's own host; a test names a loopback double. Never a secret.
    base_url: str = ""
    #: One group of this number (Meta's group id): the source is that group alone, claimed on the hub
    #: under the number's account. Empty is the number itself.
    group: Annotated[str, StringConstraints(strip_whitespace=True)] = ""


class WhatsAppSource(MessageSource):

    Config = WhatsAppConfig
    provider = "whatsapp"
    capabilities = ChannelCapabilitiesSpec(
        arrival=frozenset({Arrival.PUSH}),
        history=History.NONE,
        threads=Threads.QUOTE,
        thread_read=False,
        send_new=True,
        reply=True,
        send_into_thread=False,
        recipients_max=1,
        people=People.NONE,
        files_in=True,
        files_out=FileSupport(
        kinds=frozenset(FileKind),
        per_message=1,
        max_bytes={
            FileKind.IMAGE: 5_000_000,
            FileKind.VIDEO: 16_000_000,
            FileKind.AUDIO: 16_000_000,
            FileKind.VOICE: 16_000_000,
            FileKind.DOCUMENT: 100_000_000,
            FileKind.STICKER: 500_000,
        },
        caption_max=1024,
        caption_kinds=frozenset({FileKind.IMAGE, FileKind.VIDEO, FileKind.DOCUMENT}),
    ),
        reactions_in=True,
        reactions_out=True,
        reactions_per_actor=1,
        read_marking=False,
        read_state=ReadState.NONE,
        keeps_unread=True,
        edits=Seen.NEVER,
        deletes=Seen.NEVER,
        echoes_sends=False,
        permalink=Link.NONE,
        verify=True,
        picker=False,
        calls=Calls.NONE,
        account_key="phone_number_id",
    )
    address_kind = AddressKind.PHONE
    proves_sender = True

    def __init__(self, binding: SourceBinding) -> None:
        super().__init__(binding)
        self._client: Any = None

    @property
    def phone_number_id(self) -> str:
        return str(self.config.get("phone_number_id") or "").strip()

    @property
    def base_url(self) -> str:
        return str(self.config.get("base_url") or GRAPH_API_BASE).rstrip("/")

    @property
    def group(self) -> str:
        """The one group this source is, or ``""`` for the number itself."""
        return self.account_part(self.config)

    # ── what a group source says about itself ───────────────────────────────
    @classmethod
    def account_part(cls, config: Mapping[str, Any]) -> str:
        """A group source is part of its number: it is not the number's own source's twin. THE reader of ``group``."""
        return str(config.get("group") or "").strip()

    @classmethod
    def open_inbound_for(cls, config: Mapping[str, Any]) -> bool:
        """Everyone in a group may write: its claim routes only that group here, so being in it is the
        admission. The number itself admits its allowlist."""
        return bool(cls.account_part(config))

    @classmethod
    def room_of(cls, item: Any) -> str:
        """A group message's conversation is continued at the group, never at whoever wrote in it."""
        namespace = getattr(item, "origin_namespace", "") or getattr(getattr(item, "origin", None), "namespace", "")
        parts = str(namespace or "").split("/")
        return parts[-1] if len(parts) >= 2 and parts[-2] == GROUPS_STREAM else ""

    @classmethod
    def tag_of(cls, address: str) -> str:
        """A phone number is tagged without its "+"."""
        return "@" + address.lstrip("+")

    def origin(self, key: str, *within: str) -> CloudOrigin:
        return super().origin(key, *(within or (MESSAGES_STREAM,)))

    def conversation_origin(self, wa_id: str) -> CloudOrigin:
        """The person, who is the conversation."""
        return self.origin(wa_id)

    def message_origin(self, message_id: str, wa_id: str) -> CloudOrigin:
        return self.origin(message_id, MESSAGES_STREAM, wa_id)

    def group_origin(self, group_id: str) -> CloudOrigin:
        """The group, which is the conversation."""
        return self.origin(group_id, GROUPS_STREAM)

    def group_message_origin(self, message_id: str, group_id: str) -> CloudOrigin:
        return self.origin(message_id, GROUPS_STREAM, group_id)

    def media_origin(self, media_id: str) -> CloudOrigin:
        """A media handle: Meta's media id, account-wide (a download needs nothing but the id)."""
        return self.origin(media_id, MEDIA_STREAM)

    # ── what the application asks ───────────────────────────────────────────
    @classmethod
    def outbound_spec(cls) -> type:
        return WhatsAppMessageSpec

    def message_for(self, *, thread_key: str, to: str, text: str, subject: str = "", in_reply_to: str = "", conversation_id: str = ""):
        """``to`` is the person's wa_id — the person IS the conversation — or a group's id, and
        ``in_reply_to`` quotes a message there, which renders as a quote and starts no thread. A
        subject has no equivalent."""
        quoted = str(in_reply_to or "").strip()
        group = next((v for v in (str(to or "").strip(), str(thread_key or "").strip()) if v), "")
        if is_group_id(group):
            if quoted:
                return MessageData(text=text), self.group_message_origin(quoted, group)
            return MessageData(text=text, conversation=self.group_origin(group)), None
        wa_id = digits(to) or digits(thread_key)
        if not wa_id:
            raise ValueError("a whatsapp send needs the recipient's wa_id in `to`")
        if quoted:
            return MessageData(text=text), self.message_origin(quoted, wa_id)
        return MessageData(text=text, conversation=self.conversation_origin(wa_id)), None

    @classmethod
    def webhook_challenge(cls, params: dict, configs: list) -> Optional[str]:
        """Meta's one-time handshake: the challenge back when ``hub.verify_token`` matches a row's,
        compared in constant time against every row so a wrong guess is not distinguishable by how
        long the refusal took. ``None`` refuses."""
        import hmac  # noqa: PLC0415

        if params.get("hub.mode") != "subscribe":
            return None
        offered = str(params.get("hub.verify_token") or "")
        matched = False
        for config in configs:
            expected = str((config or {}).get("verify_token") or "")
            if expected and hmac.compare_digest(expected, offered):
                matched = True
        return str(params.get("hub.challenge") or "") if matched else None

    @classmethod
    def webhook_account(cls, payload: dict) -> str:
        """Which business number a delivery is about — the row's ``phone_number_id``. Meta nests it three
        deep and repeats it per change; the first wins, because one POST is about one number."""
        for entry in _list(payload.get("entry") if isinstance(payload, dict) else None):
            for change in _list(entry.get("changes") if isinstance(entry, dict) else None):
                value = change.get("value") if isinstance(change, dict) else None
                metadata = value.get("metadata") if isinstance(value, dict) else None
                if isinstance(metadata, dict) and metadata.get("phone_number_id"):
                    return str(metadata["phone_number_id"])
        return ""

    @classmethod
    def webhook_targets(cls, payload: dict):
        """Route each account/group in a batch independently; signing still covers the original body."""
        from flow_sdk.schema.data_spec.webhook_spec import WebhookTargetSpec

        targets = []
        for entry in _list(payload.get("entry")):
            for change in _list(entry.get("changes") if isinstance(entry, dict) else None):
                value = change.get("value") if isinstance(change, dict) else None
                if not isinstance(value, dict):
                    continue
                metadata = value.get("metadata")
                account = str(metadata.get("phone_number_id") or "") if isinstance(metadata, dict) else ""
                groups: dict[str, list] = {}
                for message in _list(value.get("messages")):
                    if isinstance(message, dict):
                        groups.setdefault(str(message.get("group_id") or "").strip(), []).append(message)
                for part, messages in groups.items():
                    narrowed = {**payload, "entry": [{**entry, "changes": [
                        {**change, "value": {**value, "messages": messages}},
                    ]}]}
                    targets.append(WebhookTargetSpec(account=account, part=part, payload=narrowed))
        return targets

    @classmethod
    def webhook_authentic(cls, headers: Mapping[str, str], body: bytes, credentials: ResolvedSecrets, url: str) -> bool:
        """Meta's ``X-Hub-Signature-256: sha256=<hex hmac of the raw body>`` under the app secret. A row
        with no app secret accepts nothing."""
        import hashlib  # noqa: PLC0415
        import hmac  # noqa: PLC0415

        stored = credentials.values.get("app_secret")
        secret = stored.get_secret_value() if stored is not None else ""
        offered = str(headers.get("x-hub-signature-256") or "")
        if not secret or not offered:
            return False
        return hmac.compare_digest("sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(), offered)

    async def _open(self) -> None:
        self._client = http.client()

    async def _close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    # ── inbound: the webhook ────────────────────────────────────────────────
    def events_from_webhook(self, payload: Any) -> list[DataSourceEvent]:
        """Meta's webhook body → the messages it carries, as upserts. Pure, and total: Meta posts
        the same envelope for receipts, alerts and types nothing renders, and a webhook that
        fails is RETRIED — so an unknown shape yields nothing rather than an error. A group source
        takes its own group's messages only; a ``group_*`` field carries none."""
        events: list[DataSourceEvent] = []
        for entry in _list(payload.get("entry") if isinstance(payload, dict) else None):
            for change in _list(entry.get("changes") if isinstance(entry, dict) else None):
                value = change.get("value") if isinstance(change, dict) and isinstance(change.get("value"), dict) else {}
                # `statuses` is the delivery-receipt lane for messages WE sent: nobody wrote those.
                names = {
                    digits(c.get("wa_id")): str((c.get("profile") or {}).get("name") or "")
                    for c in _list(value.get("contacts"))
                    if isinstance(c, dict)
                }
                for message in _list(value.get("messages")):
                    if not isinstance(message, dict) or (self.group and str(message.get("group_id") or "").strip() != self.group):
                        continue
                    item = self._item(message, names)
                    if item is not None:
                        events.append(DataSourceEvent(id=item.origin.key, kind=EventKind.UPSERT, origin=item.origin, item=item))
        return events

    def _item(self, message: dict, names: dict[str, str]) -> Union[MessageItem, ReactionItem, None]:
        message_id, wa_id, kind = str(message.get("id") or "").strip(), digits(message.get("from")), str(message.get("type") or "")
        if not (message_id and wa_id):
            return None
        # The person, in a group too: the group is where they wrote, not who they are.
        sender = UserProfile(origin=self.conversation_origin(wa_id), name=names.get(wa_id) or None)
        group = str(message.get("group_id") or "").strip()

        def at(key: str) -> CloudOrigin:
            return self.group_message_origin(key, group) if group else self.message_origin(key, wa_id)

        if kind == "reaction":
            return self._reaction(message, message_id, wa_id, sender, at)
        files = tuple(f for f in (self._file(message, kind),) if f is not None)
        # The words are the message's own even when they ride a file: a media message's are its caption.
        text = _text_of(message, kind) if kind in TEXTUAL else (files[0].data.caption or "" if files else "")
        if not (text or files):
            return None
        quoted = str((message.get("context") or {}).get("id") or "")
        data = WhatsAppMessageData(
            text=text or None,
            conversation=self.group_origin(group) if group else self.conversation_origin(wa_id),
            sender=sender,
            sent_at=_when(message.get("timestamp")),
            attachments=files,
            in_reply_to=at(quoted) if quoted else None,
            raw=message,
        )
        return MessageItem(origin=at(message_id), data=data)

    def _file(self, message: dict, kind: str) -> Optional[FileItem]:
        """The file a media message carries, as its handle; the words on it are its caption."""
        media = message.get(kind) if kind in MEDIA_TYPES else None
        if not isinstance(media, dict) or not str(media.get("id") or "").strip():
            return None
        as_ = FileKind.VOICE if kind == "audio" and media.get("voice") else MEDIA_TYPES[kind]
        data = MessageFileData(
            name=str(media.get("filename") or "").strip() or None,
            media_type=str(media.get("mime_type") or "").strip() or None,
            as_=as_,
            caption=str(media.get("caption") or "").strip() or None,
            sha256=str(media.get("sha256") or "").strip() or None,
        )
        return FileItem(origin=self.media_origin(str(media["id"]).strip()), data=data)

    def _reaction(self, message: dict, message_id: str, wa_id: str, sender: UserProfile, at) -> Optional[ReactionItem]:
        """The person's one emoji on a message, now; a removal omits ``emoji`` and says ``()``. The
        target is in the scope the message is in (``at``): the person's chat, or the group."""
        reaction = message.get("reaction") if isinstance(message.get("reaction"), dict) else {}
        target = str(reaction.get("message_id") or "").strip()
        if not target:
            return None
        emoji = str(reaction.get("emoji") or "")
        data = ReactionData(
            target=at(target),
            sender=sender,
            emojis=(emoji,) if emoji else (),
            mode=ReactionMode.SET,
            sent_at=_when(message.get("timestamp")),
        )
        return ReactionItem(origin=self.origin(message_id, REACTIONS_STREAM, wa_id), data=data)

    # ── the bytes of an inbound file ────────────────────────────────────────
    def open(self, file: FileItem, *, chunk_size: int = 65536):
        """A media id is traded for a download link (valid minutes), and the link is read with the same
        token. An expired id is Meta's 404 — ``NotFound``."""
        self._require_open()
        return self._download(file, chunk_size)

    @asynccontextmanager
    async def _download(self, file: FileItem, chunk_size: int) -> AsyncGenerator[AsyncIterator[bytes], None]:
        origin = file.origin
        if origin != self.media_origin(origin.key):
            raise ValueError(f"{origin!r} is not a WhatsApp media handle of this source")
        link = str((await self._graph("GET", origin.key)).get("url") or "")
        if not link:
            raise NotFound("Meta has no download link for this media", origin=origin)
        headers = {"Authorization": f"Bearer {self._token()}"}
        async with http.stream(self._client, link, headers=headers, hint="Meta: media download", origin=origin, chunk_size=chunk_size) as chunks:
            yield chunks

    # ── setup ───────────────────────────────────────────────────────────────
    async def verify(self) -> Verdict:
        """One ``GET /{phone_number_id}``: a wrong id is refused, a bad or expired token is refused,
        and a token for a DIFFERENT business fails on the id rather than sending from elsewhere."""
        if not self.phone_number_id:
            return Verdict(ready=False, detail="No business number yet — paste the phone number ID from the Meta app.")
        if self._token() is None:
            return Verdict(ready=False, detail="No access token yet — paste one from the Meta app's WhatsApp setup.")
        try:
            number = await self._display_number()
        except AccessDenied:
            return Verdict(
                ready=False,
                detail="Meta refused the token. A temporary token from the setup page expires in 24 hours — "
                "create a System User token for one that does not.",
                refused=True,
            )
        except SourceError as exc:
            if is_transient(exc):
                raise  # the provider did not answer: that says nothing about the setup
            return Verdict(ready=False, detail=f"Meta refused the request: {exc}")
        return Verdict(ready=True, detail=f"Sending as {number or self.phone_number_id}. Point Meta's webhook at this instance.")

    async def whoami(self) -> tuple[UserProfile, ...]:
        number = await self._display_number()
        profiles = [UserProfile(origin=CloudOrigin(kind="whatsapp", namespace="business", key=self.phone_number_id), name=number or None)]
        if digits(number) and digits(number) != self.phone_number_id:
            profiles.append(UserProfile(origin=CloudOrigin(kind="whatsapp", namespace="business", key=digits(number))))
        return tuple(profiles)

    async def _display_number(self) -> str:
        body = await self._graph("GET", self.phone_number_id, params={"fields": "display_phone_number"})
        return str(body.get("display_phone_number") or "").strip()

    # ── setup steps (what the whatsapp-test wizard calls: flow source step) ─
    @setup_step("app")
    async def _app_step(self, *, check: bool, values: Mapping[str, str]) -> ReturnedValue:
        """The Meta app: its App ID and App secret authenticate as the app. Kept: the id in config, the
        secret in the credential (it also verifies every delivery's signature)."""
        app_id = str(values.get("app_id") or self.config.get("app_id") or "").strip()
        secret = str(values.get("app_secret") or self._secret("app_secret") or "").strip()
        if not (app_id and secret):
            return ReturnedValue.not_yet("Paste the App ID and App secret (App settings → Basic).")
        try:
            app = await self._graph("GET", app_id, token=f"{app_id}|{secret}", params={"fields": "id,name"})
        except SourceError as exc:
            return ReturnedValue.not_yet(f"Meta refused that App ID and secret: {exc}")
        named = f"App {app.get('name') or app_id}"
        if check:
            return ReturnedValue.satisfied(named, ran=False)
        return ReturnedValue.satisfied(named, value=SourceUpdateSpec(config={"app_id": app_id}, secrets={"app_secret": secret}))

    @setup_step("number")
    async def _number_step(self, *, check: bool, values: Mapping[str, str]) -> ReturnedValue:
        """The business number and a token that can send from it. The 24-hour token API Setup shows is
        traded for a long-lived one when the app's secret is known; either way it is proven by reading
        the number it sends as."""
        phone = str(values.get("phone_number_id") or self.phone_number_id).strip()
        waba = str(values.get("waba_id") or self.config.get("waba_id") or "").strip()
        token = str(values.get("access_token") or self._token() or "").strip()
        missing = [label for label, v in (("Phone number ID", phone), ("WhatsApp Business Account ID", waba), ("access token", token)) if not v]
        if missing:
            return ReturnedValue.not_yet(f"Paste the {', '.join(missing)} (WhatsApp → API Setup).")
        try:
            body = await self._graph("GET", phone, token=token, params={"fields": "display_phone_number"})
        except AccessDenied:
            return ReturnedValue.not_yet("Meta refused the token — copy a fresh one from WhatsApp → API Setup.")
        except SourceError as exc:
            return ReturnedValue.not_yet(f"Meta refused the Phone number ID: {exc}")
        number = str(body.get("display_phone_number") or phone)
        if check:
            return ReturnedValue.satisfied(f"Sending as {number}", ran=False)
        kept, lasting = token, ""
        app_id, secret = str(self.config.get("app_id") or ""), self._secret("app_secret")
        if app_id and secret:
            try:
                traded = await self._graph("GET", "oauth/access_token", token=token, params={
                    "grant_type": "fb_exchange_token", "client_id": app_id, "client_secret": secret, "fb_exchange_token": token,
                })
                kept, lasting = str(traded.get("access_token") or token), " (token extended)"
            except SourceError:
                lasting = " (a 24-hour token — the production setup makes a permanent one)"
        update = SourceUpdateSpec(config={"phone_number_id": phone, "waba_id": waba}, secrets={"access_token": kept})
        return ReturnedValue.satisfied(f"Sending as {number}{lasting}", value=update)

    @setup_step("me")
    async def _me_step(self, *, check: bool, values: Mapping[str, str]) -> ReturnedValue:
        """The person's own phone, proven by a message reaching it: Meta's hello_world template (the one
        a test number may always send). Refused with 131030 until the number is one of the app's test
        recipients. The number becomes the source's one allowed sender. A group source has nobody to
        prove: everyone in the group may write."""
        if self.group:
            return ReturnedValue.not_applicable("a group admits everyone in it")
        number = digits(values.get("my_number") or self.config.get("test_recipient"))
        if not number:
            return ReturnedValue.not_yet("Enter your own WhatsApp number, with its country code.")
        if check:
            done = digits(self.config.get("test_recipient")) == number
            return ReturnedValue.satisfied(f"+{number} gets messages", ran=False) if done else ReturnedValue.not_yet("not sent yet")
        template = {"name": "hello_world", "language": {"code": "en_US"}}
        try:
            await self._graph("POST", f"{self.phone_number_id}/messages", json={
                "messaging_product": "whatsapp", "to": number, "type": "template", "template": template,
            })
        except SourceError as exc:
            if "131030" in str(exc):
                return ReturnedValue.not_yet(
                    f"Meta will not message +{number} yet: add it under WhatsApp → API Setup → To, enter the code "
                    "Meta sends to your phone, then continue."
                )
            return ReturnedValue.not_yet(f"Meta refused the message: {exc}")
        update = SourceUpdateSpec(config={"test_recipient": number}, allowed_senders=[number])
        return ReturnedValue.satisfied(f"Sent a hello to +{number} — check your phone", value=update)

    @classmethod
    def hub_claim(cls, config: Mapping[str, Any], secrets: Mapping[str, str]) -> Optional[dict]:
        """This number as an account claim on the hub's ``webhook/@whatsapp`` chain (the generic
        ``public-webhook`` step asks): the hub proves the token reads this number, keeps the app secret and
        verify token write-only, checks Meta's signature at its edge and hands each message to this channel.
        A number on a server of one's own (``base_url``: a bridge service speaking Meta's API) is proven THERE.
        ``None`` until the number, its token and its app secret are known.

        A group source is a group claim UNDER that account claim (``under``): the hub routes the group's
        messages here rather than to the number's own place. Nothing to prove — the account claim did."""
        number, token, app_secret = str(config.get("phone_number_id") or ""), secrets.get("access_token"), secrets.get("app_secret")
        group = cls.account_part(config)
        if group:
            return {"provider": "whatsapp", "kind": "group", "key": group, "under": {"kind": "account", "key": number}} if number else None
        if not (number and token and app_secret):
            return None
        proof = {"credential": token, "app_secret": app_secret, "verify_token": str(config.get("verify_token") or "")}
        base_url = str(config.get("base_url") or "").strip().rstrip("/")
        if base_url:
            proof["graph_url"] = f"{base_url}/{GRAPH_VERSION}"
        return {"provider": "whatsapp", "key": number, "proof": proof}

    @setup_step("subscribe")
    async def _subscribe_step(self, *, check: bool, values: Mapping[str, str]) -> ReturnedValue:
        """Meta sends THIS number's messages to our public URL: the number's own webhook override points at
        it (Meta checks it right away — the hub answers with the verify token) and the business account is
        subscribed to the app. The app's own callback is never repointed: on an app shared by several
        numbers (or instances) that would take every number's messages — the last setup would win.
        A group source rides its number's webhook: there is nothing of its own to point."""
        if self.group:
            return ReturnedValue.not_applicable("a group arrives through its number's webhook")
        app_id, secret = str(self.config.get("app_id") or ""), self._secret("app_secret")
        waba, verify_token = str(self.config.get("waba_id") or ""), str(self.config.get("verify_token") or "")
        number, callback = str(self.config.get("phone_number_id") or ""), self._secret("webhook_url")
        if not (app_id and secret and waba and number and verify_token and callback):
            return ReturnedValue.not_yet("The app, the number and the public URL come first.")
        app_token = f"{app_id}|{secret}"

        async def subscribed() -> bool:
            mine = await self._graph("GET", number, params={"fields": "webhook_configuration"})
            ours = str((mine.get("webhook_configuration") or {}).get("phone_number") or "") == callback
            apps = await self._graph("GET", f"{waba}/subscribed_apps")
            return ours and bool(_list(apps.get("data")))

        try:
            if await subscribed():
                return ReturnedValue.satisfied("Meta sends this number's messages here", ran=False)
            if check:
                return ReturnedValue.not_yet("Meta's webhook is not pointed here yet")
            # An override only takes effect on an app that has a messages webhook at all: a first app gets one
            # (our URL); an app that already has one keeps it — whoever set it.
            hooks = await self._graph("GET", f"{app_id}/subscriptions", token=app_token)
            if not any(h.get("object") == "whatsapp_business_account" for h in _list(hooks.get("data"))):
                await self._graph("POST", f"{app_id}/subscriptions", token=app_token, params={
                    "object": "whatsapp_business_account", "callback_url": callback,
                    "verify_token": verify_token, "fields": WEBHOOK_FIELDS,
                })
            await self._graph("POST", f"{waba}/subscribed_apps")
            await self._graph("POST", number, params={
                "webhook_configuration": json.dumps({"override_callback_uri": callback, "verify_token": verify_token}),
            })
            ok = await subscribed()
        except SourceError as exc:
            return ReturnedValue.not_yet(f"Meta refused the webhook: {exc}")
        return ReturnedValue.satisfied("Meta sends this number's messages here") if ok else ReturnedValue.not_yet(
            "Meta took the webhook but does not list it yet — continue again in a moment"
        )

    # ── send ────────────────────────────────────────────────────────────────
    async def send(self, data: MessageData) -> MessageItem:
        self._require_open()
        _check_outgoing(data, self.files)
        if (data.conversation is None) == (not data.recipients):
            raise ValueError("address exactly one of a conversation or recipients")
        if data.conversation is not None:
            (recipient_type, to), conversation = self._chat_of(data.conversation), data.conversation
        else:
            if len(data.recipients) != 1:
                raise Unsupported("a WhatsApp message goes to exactly one person")
            recipient_type, to = "individual", digits(data.recipients[0].origin.key)
            conversation = self.conversation_origin(to)
        if not to:
            raise NotFound("no WhatsApp number to send to")
        return await self._send(recipient_type, to, data, conversation, quoted="")

    async def reply(self, origin: CloudOrigin, data: MessageData) -> MessageItem:
        self._require_open()
        _check_outgoing(data, self.files)
        if data.conversation is not None or data.recipients:
            raise ValueError("a reply is routed from the message it answers; leave conversation and recipients empty")
        recipient_type, to = self._chat_of_message(origin)
        conversation = self.group_origin(to) if recipient_type == "group" else self.conversation_origin(to)
        sent = await self._send(recipient_type, to, data, conversation, quoted=origin.key)
        return MessageItem(origin=sent.origin, data=sent.data.model_copy(update={"in_reply_to": origin}))

    async def _send(self, recipient_type: str, to: str, data: MessageData, conversation: CloudOrigin, *, quoted: str) -> MessageItem:
        self._number()
        payload: dict[str, Any] = {"messaging_product": "whatsapp", "recipient_type": recipient_type, "to": to}
        if data.attachments:
            payload.update(await self._media_message(data.attachments[0], data.text))
        else:
            payload.update({"type": "text", "text": {"body": data.text or ""}})
        if quoted:
            payload["context"] = {"message_id": quoted}
        body = await self._graph("POST", f"{self.phone_number_id}/messages", json=payload)
        sent_id = str(((body.get("messages") or [{}])[0]).get("id") or "")
        if not sent_id:
            raise OutcomeUnknown("Meta accepted the message but returned no id for it")
        data = WhatsAppMessageData(
            text=data.text,
            attachments=data.attachments,
            conversation=conversation,
            sender=UserProfile(origin=CloudOrigin(kind="whatsapp", namespace="business", key=self.phone_number_id)),
            sent_at=datetime.now(timezone.utc),
            raw=body,
        )
        at = self.group_message_origin(sent_id, to) if recipient_type == "group" else self.message_origin(sent_id, to)
        return MessageItem(origin=at, data=data)

    async def _media_message(self, file: FileItem, text: Optional[str]) -> dict:
        """Upload the bytes, then the message names the media id Meta answered with."""
        fd = file.data
        media_type = fd.media_type or "application/octet-stream"
        content = await asyncio.to_thread(read_file, file)
        uploaded = await self._graph(
            "POST",
            f"{self.phone_number_id}/media",
            data={"messaging_product": "whatsapp", "type": media_type},
            files={"file": (fd.name or "file", content, media_type)},
        )
        media_id = str(uploaded.get("id") or "")
        if not media_id:
            raise OutcomeUnknown("Meta accepted the upload but returned no media id")
        wire = WIRE_TYPE[fd.as_]
        media: dict[str, Any] = {"id": media_id}
        caption = fd.caption or (text or "").strip()
        if caption:
            media["caption"] = caption
        if fd.as_ is FileKind.DOCUMENT and fd.name:
            media["filename"] = fd.name
        return {"type": wire, wire: media}

    # ── reactions ───────────────────────────────────────────────────────────
    async def react(self, target: CloudOrigin, emoji: str) -> None:
        """Our one emoji on ``target``; a second replaces the first (Meta keeps one per person)."""
        self._require_open()
        if not emoji:
            raise ValueError("react needs an emoji; unreact takes ours back")
        await self._react(target, emoji)

    async def unreact(self, target: CloudOrigin, emoji: str = "") -> None:
        """Take ours back. We hold at most one, so whichever ``emoji`` is named, the one goes."""
        self._require_open()
        await self._react(target, "")

    async def _react(self, target: CloudOrigin, emoji: str) -> None:
        self._number()
        recipient_type, to = self._chat_of_message(target)
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": recipient_type,
            "to": to,
            "type": "reaction",
            "reaction": {"message_id": target.key, "emoji": emoji},
        }
        await self._graph("POST", f"{self.phone_number_id}/messages", json=payload)

    # ── groups (Graph calls: Meta's Groups API, or a service speaking it) ───
    async def create_group(self, subject: str, *, description: Optional[str] = None, join_approval_mode: Optional[str] = None) -> str:
        """A new group with this number as its admin. Meta answers with a ``request_id`` only: the group's
        id and invite link arrive later, in the ``group_lifecycle_update`` webhook (``group_create``)."""
        subject = str(subject or "").strip()
        if not subject:
            raise ValueError("a group needs a subject")
        body: dict[str, Any] = {"messaging_product": "whatsapp", "subject": subject}
        if description:
            body["description"] = description
        if join_approval_mode:
            body["join_approval_mode"] = join_approval_mode
        answer = await self._graph("POST", f"{self._number()}/groups", json=body)
        request_id = str(answer.get("request_id") or "")
        if not request_id:
            raise OutcomeUnknown("Meta accepted the group but returned no request id")
        return request_id

    async def list_groups(self, *, limit: Optional[int] = None, after: str = "") -> dict:
        """The number's groups, one page: Graph's ``{data: [...], paging}`` as it answered."""
        params: dict[str, Any] = {k: v for k, v in (("limit", limit), ("after", after)) if v}
        return await self._graph("GET", f"{self._number()}/groups", params=params)

    async def rooms(self) -> list[dict]:
        return [{"id": str(g["id"]), "name": str(g.get("subject") or g["id"])}
                for g in (await self.list_groups()).get("data") or [] if g.get("id")]

    async def group_info(self, group_id: str) -> dict:
        """The group's subject, description, participants, their count and its join approval mode."""
        return await self._graph("GET", _group_id(group_id), params={"fields": GROUP_FIELDS})

    async def invite_link(self, group_id: str) -> str:
        return await self._link("GET", group_id)

    async def reset_invite_link(self, group_id: str) -> str:
        """A new invite link; the old one stops working."""
        return await self._link("POST", group_id, json={"messaging_product": "whatsapp"})

    async def remove_participants(self, group_id: str, wa_ids: list[str]) -> dict:
        return await self._graph("DELETE", f"{_group_id(group_id)}/participants", json=_participants(wa_ids))

    async def add_participants(self, group_id: str, wa_ids: list[str]) -> dict:
        """Add people directly. NOT a Meta call — Meta adds people only through the invite link; a service
        speaking Meta's API over WhatsApp Web extends it with this. Refused, it says so."""
        try:
            return await self._graph("POST", f"{_group_id(group_id)}/participants", json=_participants(wa_ids))
        except (Rejected, NotFound) as exc:
            raise Rejected(
                f"{exc} — adding people directly is an extension of a WhatsApp Web-backed service, not a call on "
                "Meta's Cloud API; on Meta, send them the group's invite link instead"
            ) from exc

    async def _link(self, verb: str, group_id: str, **kwargs: Any) -> str:
        link = str((await self._graph(verb, f"{_group_id(group_id)}/invite_link", **kwargs)).get("invite_link") or "")
        if not link:
            raise OutcomeUnknown("Meta answered with no invite link")
        return link

    def _number(self) -> str:
        if not self.phone_number_id:
            raise Rejected("this source has no phone_number_id; verify it first")
        return self.phone_number_id

    # ── transport ───────────────────────────────────────────────────────────
    def _chat_of_message(self, origin: object) -> tuple[str, str]:
        """``(recipient_type, to)`` of the chat a message origin hangs off: its person (``individual``,
        their wa_id) or its group (``group``, the group id, verbatim — it is not a number)."""
        if not isinstance(origin, CloudOrigin):
            raise TypeError(f"expected CloudOrigin, got {type(origin).__name__}")
        for recipient_type, base in (("individual", self.origin("-").namespace), ("group", self.origin("-", GROUPS_STREAM).namespace)):
            if origin.kind != self._scope.kind or not (origin.namespace == base or origin.namespace.startswith(base + "/")):
                continue
            rest = origin.namespace[len(base) + 1:] if origin.namespace != base else ""
            to = rest.strip() if recipient_type == "group" else digits(rest)
            if not to:
                raise NotFound(f"{origin!r} names no message", origin=origin)
            return recipient_type, to
        raise ValueError(f"{origin!r} is outside this source's scope")

    def _chat_of(self, origin: object) -> tuple[str, str]:
        """``(recipient_type, to)`` of a conversation origin: a person, or a group."""
        if not isinstance(origin, CloudOrigin):
            raise TypeError(f"expected CloudOrigin, got {type(origin).__name__}")
        if origin == self.origin(origin.key):
            return "individual", digits(origin.key)
        if origin == self.group_origin(origin.key):
            return "group", origin.key.strip()
        raise ValueError(f"{origin!r} is outside this source's scope")

    def _token(self) -> Optional[str]:
        return self._secret("access_token")

    def _secret(self, key: str) -> Optional[str]:
        secret = self.credentials.values.get(key)
        return secret.get_secret_value() if secret is not None and secret.get_secret_value() else None

    async def _graph(self, verb: str, path: str, *, token: Optional[str] = None, **kwargs: Any) -> dict:
        """One Graph call; Meta's refusal message rides the error. token overrides the source's own —
        the app's token (<app id>|<app secret>) for app-level calls, a pasted one during setup."""
        token = token or self._token()
        if token is None:
            raise AccessDenied("This WhatsApp source has no access token.")
        url, headers = f"{self.base_url}/{GRAPH_VERSION}/{path}", {"Authorization": f"Bearer {token}"}
        refused = (400, 401, 403, 404)
        if self._client is not None:
            response = await http.request(self._client, verb, url, headers=headers, ok_statuses=refused, **kwargs)
        else:
            async with http.client() as client:
                response = await http.request(client, verb, url, headers=headers, ok_statuses=refused, **kwargs)
        try:
            body = response.json() if response.content else {}
        except ValueError as exc:
            raise SourceUnavailable(f"Meta answered {verb} {path} with undecodable JSON") from exc
        if response.status_code >= 400:
            error = (body.get("error") or {}) if isinstance(body, dict) else {}
            message = f"Meta: {error.get('message') or f'HTTP {response.status_code}'}"
            if response.status_code in (401, 403):
                raise AccessDenied(message)
            raise NotFound(message) if response.status_code == 404 else Rejected(message)
        return body if isinstance(body, dict) else {}


def digits(value: Any) -> str:
    """A wa_id is a phone number in international digits — no ``+``, no spaces. Normalised both
    ways, because one number arrives written three ways, and two spellings of one correspondent
    would fork the conversation. The one wa_id that is not a number is the hub's connection probe
    sender, ``probe-<nonce>``: kept verbatim, so the agent's answer goes back to it."""
    text = str(value or "").strip()
    if _PROBE_SENDER.fullmatch(text):
        return text
    return "".join(ch for ch in text if ch.isdigit())


#: The hub's connection-probe sender — the round trip's far end, answered like a person.
_PROBE_SENDER = re.compile(r"probe-[A-Za-z0-9_-]+")


def is_group_id(value: Any) -> bool:
    """A group id is Meta's opaque token, never a phone number: a wa_id is digits (however written);
    anything else addressed is a group."""
    text = str(value or "").strip()
    return bool(text) and not set(text) <= set("+0123456789 -().") and not _PROBE_SENDER.fullmatch(text)


def _group_id(value: Any) -> str:
    group = str(value or "").strip()
    if not group:
        raise ValueError("name the group (its id)")
    return group


def _participants(wa_ids: Any) -> dict:
    people = [d for d in (digits(w) for w in (wa_ids or [])) if d]
    if not people:
        raise ValueError("name at least one participant (a phone number with its country code)")
    return {"messaging_product": "whatsapp", "participants": [{"user": p} for p in people]}


def _check_outgoing(data: object, support: FileSupport) -> None:
    """Text or one local file of a kind WhatsApp shows; the provider's fields left empty. Before any I/O."""
    if not isinstance(data, MessageData):
        raise TypeError(f"expected MessageData, got {type(data).__name__}")
    if data.sender is not None or data.in_reply_to is not None or data.sent_at is not None:
        raise ValueError("sender, in_reply_to and sent_at are assigned by the provider")
    if not data.attachments and not (data.text or "").strip():
        raise ValueError("a WhatsApp message needs text or a file")
    check_files(data.attachments, support, title="WhatsApp", text=data.text)
    for f in data.attachments:
        fd = f.data
        if fd.as_ is FileKind.VOICE and not (fd.media_type or "").lower().startswith("audio/ogg"):
            raise ValueError(
                f"a WhatsApp voice note must be OGG/Opus (audio/ogg); {fd.name or 'this file'} is {fd.media_type or 'of no known type'}. "
                "Convert it (ffmpeg -i in -c:a libopus out.ogg) or send it with as_='audio'."
            )
        text = (data.text or "").strip()
        if text and fd.caption:
            raise ValueError("a captioned file carries no text of its own; send the words as a message of their own")
        if text and not support.captions(fd.as_):
            raise ValueError(f"WhatsApp shows no caption on a {fd.as_.value}; send the words as a message of their own")


def _text_of(message: dict, kind: str) -> str:
    """The words, whichever shape carried them: a tapped reply button is a person answering."""
    if kind == "text":
        return str((message.get("text") or {}).get("body") or "").strip()
    if kind == "button":
        return str((message.get("button") or {}).get("text") or "").strip()
    interactive = message.get("interactive") or {}
    for shape in ("button_reply", "list_reply"):
        reply = interactive.get(shape) or {}
        if reply.get("title"):
            return str(reply["title"]).strip()
    return ""


def _when(timestamp: Any) -> datetime:
    """Meta sends unix seconds as a STRING."""
    try:
        return datetime.fromtimestamp(int(str(timestamp)), tz=timezone.utc)
    except (TypeError, ValueError):
        return datetime.now(timezone.utc)


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


__all__ = [
    "GRAPH_API_BASE",
    "GRAPH_VERSION",
    "GROUPS_STREAM",
    "MEDIA_STREAM",
    "MESSAGES_STREAM",
    "REACTIONS_STREAM",
    "TEXTUAL",
    "WhatsAppMessageData",
    "WhatsAppSource",
    "digits",
    "is_group_id",
]

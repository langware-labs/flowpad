"""``VoiceChannel`` — what every voice source is, whatever carries its audio.

Three drivers ship on it — a phone line, a browser's microphone and speakers, a sound file — and
each owns only its transport: how a call starts (``start_call``) and how it is held (``accept``).
Everything the rest of the system reads is the same on all three, which is the point: a call on
any of them is the channel ``voice``, a thread per person, one message per sentence
(``VoiceTurnData``), and the agent answering as itself.

* **Channel.** ``origin_kind = "voice"`` for every voice driver, the way two WhatsApp transports
  share ``whatsapp`` — a person's calls read as one kind of conversation whichever way they came in.
* **Addressing.** A call IS the thread: ``<account>/calls`` scopes it and ``<person>/<call>`` keys
  it (``IncomingCall.conversation_key``: the dial's token for a call we placed — so the note the dial
  leaves and the call are one conversation — else the call's id). A voice message outside any call is
  the person's own thread, keyed by their address.
  A sentence lives in ``<account>/calls/<person>``. Replies quote nothing — speech has no quote.
* **The key.** Calls run on ``OPENAI_API_KEY`` from the source's credential (``auth.env``: the
  project's store, then the process environment), else the key this machine stored for OpenAI.
"""

from __future__ import annotations

import os
import secrets
from typing import Any, ClassVar, Optional

from flow_sdk.schema.data_spec.channel_spec import ActionSpec
from flow_sdk.schema.data_spec.contact_profile_spec import AddressKind
from flow_sdk.sources.errors import AccessDenied, NotFound, Rejected, Unsupported
from flow_sdk.sources.families import MessageSource
from flow_sdk.sources.memory import check_outgoing
from flow_sdk.sources.values.call import IncomingCall
from flow_sdk.sources.values.items import MessageData, MessageItem, UserProfile
from flow_sdk.sources.values.origin import CloudOrigin

#: The channel every voice driver stamps.
VOICE = "voice"
CALLS = "calls"
PEOPLE = "people"
#: What a line with a live person on it declares (``actions``); ``VoiceChannel.act`` carries it out.
HANG_UP = ActionSpec(id="hang_up", label="Hang up", icon_name="PhoneOff", ends=True)


def thread_origin(kind: str, account: str, person: str, call_id: str = "") -> CloudOrigin:
    """A thread on a voice source: one call, ``(voice, <account>/calls, <person>/<call id>)`` — or,
    with no call, the person's own, ``(voice, <account>/calls, <person>)``."""
    return CloudOrigin(kind=kind, namespace=f"{account}/{CALLS}", key=f"{person}/{call_id}" if call_id else person)


def sentence_origin(kind: str, account: str, person: str, key: str) -> CloudOrigin:
    """One sentence, inside the person's scope — so a reply is routed from the sentence alone."""
    return CloudOrigin(kind=kind, namespace=f"{account}/{CALLS}/{person}", key=key)


def person_profile(kind: str, account: str, address: str, name: str = "") -> UserProfile:
    return UserProfile(origin=CloudOrigin(kind=kind, namespace=f"{account}/{PEOPLE}", key=address),
                       name=name or None, address=address)


class VoiceChannel(MessageSource):
    """The shared half of a voice source. A driver subclasses it and adds its transport."""

    origin_kind: ClassVar[str] = VOICE
    address_kind: ClassVar[AddressKind] = AddressKind.PHONE
    #: Calls on the line in this process, by (driver, person): the session ``say_to`` speaks into, and the
    #: call's conversation key.
    _live: ClassVar[dict[tuple[str, str], tuple[Any, str]]] = {}

    @classmethod
    def outbound_spec(cls) -> type:
        from flow_sdk.builtin.source_item import VoiceMessageSpec  # noqa: PLC0415

        return VoiceMessageSpec

    # ── who we are here ─────────────────────────────────────────────────────
    @property
    def account(self) -> str:
        """The address this source answers at — its identity config value."""
        return str(self.config.get(type(self).identity_config_key) or self.binding.account_key or "").strip()

    def thread(self, person: str, call: str = "") -> CloudOrigin:
        return thread_origin(self._scope.kind, self.account, person, call)

    def ours(self) -> UserProfile:
        return person_profile(self._scope.kind, self.account, self.account, self.binding.persona.name if self.binding.persona else "")

    async def whoami(self) -> tuple[UserProfile, ...]:
        return (self.ours(),)

    # ── the OpenAI key a call runs on ───────────────────────────────────────
    def api_key(self) -> str:
        key = self.secret("OPENAI_API_KEY")
        if not key:
            try:
                from flow_sdk.lm_api import get_lm_api  # noqa: PLC0415

                key = get_lm_api("openai") or ""
            except Exception:  # noqa: BLE001 — a store that cannot be read has no key
                key = ""
        if not key:
            raise AccessDenied("no OpenAI key for voice — set OPENAI_API_KEY or store one with `flow llm`")
        return key

    def secret(self, name: str) -> str:
        """A credential value by its variable name (the manifest's ``auth.env``), else the process environment."""
        stored = self.credentials.values.get(name) if self.credentials is not None else None
        value = stored.get_secret_value() if stored is not None else ""
        return value.strip() or os.environ.get(name, "").strip()

    def client(self):
        """The one OpenAI client this source holds a call with — closed when its session closes."""
        if getattr(self, "_voice_client", None) is None:
            from flow_sdk.external_apis.voice.live import client_for  # noqa: PLC0415

            self._voice_client = client_for(self.api_key(), base_url=str(self.config.get("base_url") or "").strip())
        return self._voice_client

    async def _close(self) -> None:
        client, self._voice_client = getattr(self, "_voice_client", None), None
        if client is not None:
            await client.close()

    # ── send: said TO a person ──────────────────────────────────────────────
    def message_for(self, *, thread_key: str, to: str, text: str, subject: str = "", in_reply_to: str = "", conversation_id: str = ""):
        """A voice send is to a person — their address is the thread. Nothing is quoted."""
        person = str(to or thread_key or "").strip()
        if not person:
            raise ValueError("a voice send needs the person it is said to")
        return MessageData(text=text, conversation=self.thread(person)), None

    async def send(self, data: MessageData) -> MessageItem:
        self._require_open()
        check_outgoing(data, reply=False, support=self.files)
        return await self.say_to(self._person_of(data), data.text or "")

    async def reply(self, origin: CloudOrigin, data: MessageData) -> MessageItem:
        self._require_open()
        check_outgoing(data, reply=True, support=self.files)
        base = f"{self.account}/{CALLS}/"
        person = origin.namespace[len(base):] if origin.namespace.startswith(base) else ""
        if not person:
            raise NotFound(f"{origin!r} is not a sentence on this voice source", origin=origin)
        said = await self.say_to(person, data.text or "")
        return said.model_copy(update={"data": said.data.model_copy(update={"in_reply_to": origin})})

    async def say_to(self, person: str, text: str) -> MessageItem:
        """Deliver ``text`` to ``person`` the way this transport can (dial them, speak it, write a clip)."""
        raise Unsupported(f"{type(self).__name__} cannot say anything outside a call")

    def said(self, person: str, text: str, key: str, *, call: str = "", **extra: Any) -> MessageItem:
        """What we said to ``person`` — in the call ``call`` (its conversation key) when there is one —
        as the item ``send`` answers with."""
        from datetime import datetime, timezone  # noqa: PLC0415

        from flow_sdk.sources.values.call import VoiceTurnData  # noqa: PLC0415

        extra.setdefault("sent_at", datetime.now(timezone.utc))
        return MessageItem(
            origin=sentence_origin(self._scope.kind, self.account, person, key),
            data=VoiceTurnData(text=text, conversation=self.thread(person, call), sender=self.ours(), **extra),
        )

    # ── a live call: what the transport's ``accept`` holds, and ``say_to`` speaks into ──
    def hold(self, call: IncomingCall, session):
        """Register *session* as *call*'s live line; answers it wrapped to forget the line when the call ends."""
        key, entry = (self.provider, call.caller), (session, call.conversation_key)
        VoiceChannel._live[key] = entry

        def forget() -> None:
            if VoiceChannel._live.get(key) is entry:  # a later call from the same person keeps its own line
                VoiceChannel._live.pop(key, None)

        return _Forgetting(session, forget)

    async def say_live(self, person: str, text: str) -> Optional[MessageItem]:
        """Speak *text* into *person*'s live call and answer what was said — ``None`` when they are on none."""
        live = VoiceChannel._live.get((self.provider, person))
        if live is None:
            return None
        session, call = live
        await session.say(text)
        return self.said(person, text, f"say-{secrets.token_hex(6)}", call=call)

    async def act(self, conversation: CloudOrigin, action: str, text: str = "") -> Optional[MessageItem]:
        """``HANG_UP``: *text* is said, and the call ends when nobody is talking any more."""
        person, _, call = conversation.key.partition("/")
        session, on_the_line = VoiceChannel._live.get((self.provider, person), (None, ""))
        if session is None or call != on_the_line:
            raise Rejected("nobody is on the line in this conversation")
        said = await self.say_live(person, text) if text.strip() else None
        await session.finish()
        return said

    async def dial(self, person: str, *, brief: str = "") -> dict:
        """Call *person* for *brief*, whoever wants it: the call button, a message, the agent. A call this line may
        not place is refused here, before anybody's phone rings."""
        from flow_sdk.builtin.agent_serve import call_refusal  # noqa: PLC0415
        from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415

        line = await DataSource.get_by_id(self.binding.source_id)
        why = call_refusal(line, person) if line is not None else "the line is not saved"
        if why:
            raise AccessDenied(f"not calling: {why}")
        return await self._dial(person, brief)

    async def _dial(self, person: str, brief: str) -> dict:
        """The transport's half of ``dial``: place the call. Never called directly, or nobody checks it."""
        raise Unsupported(f"{type(self).__name__} cannot call anybody")

    def _person_of(self, data: MessageData) -> str:
        thread = data.conversation
        if thread is None:
            if len(data.recipients) != 1:
                raise Unsupported("a voice send is said to exactly one person")
            return data.recipients[0].address or data.recipients[0].origin.key
        if thread.namespace != f"{self.account}/{CALLS}":
            raise NotFound(f"{thread!r} is not a call on this voice source", origin=thread)
        return thread.key.partition("/")[0]

    # ── calls: every voice driver has them ──────────────────────────────────
    async def start_call(self, offer: Any, *, instructions: str) -> "tuple[dict, Optional[IncomingCall]]":
        raise NotImplementedError

    async def accept(self, call: IncomingCall, *, instructions: str):
        raise NotImplementedError

    async def reject(self, call: IncomingCall) -> None:
        return None


class _Forgetting:
    """A call session that forgets its person's line when the call ends; the rest is the session's own."""

    def __init__(self, session, forget):
        self._session, self._forget = session, forget

    async def events(self):
        try:
            async for event in self._session.events():
                yield event
        finally:
            self._forget()

    def __getattr__(self, name: str):
        return getattr(self._session, name)


__all__ = ["CALLS", "HANG_UP", "VOICE", "VoiceChannel", "person_profile", "sentence_origin", "thread_origin"]

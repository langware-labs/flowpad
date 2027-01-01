"""``VoiceBrowserSource`` — a voice line the browser calls: its microphone in, the agent's voice out.

**The browser never holds a key.** It posts its WebRTC offer to this instance
(``POST /api/v1/data_source/<id>/call``, ``{"offer": {"sdp": …}}``); the server creates the call
on OpenAI GPT-Live with the real key and hands back the SDP answer. Audio then flows straight
between the browser and OpenAI — never through this process. What this process holds is the call's
control channel (the sideband), where the sentences and the agent's delegations arrive.

The caller is whoever is at the browser — our own UI, behind the app's own auth — so the line is
open (``open_inbound``): there is no stranger to keep out.
"""
from __future__ import annotations

import secrets
from typing import Any, ClassVar, Optional

from flow_sdk.external_apis.voice import live
from flow_sdk.sources.capabilities import (
    Calls,
    ChannelCapabilitiesSpec,
    History,
    Link,
    People,
    ReadState,
    Seen,
    Threads,
)
from flow_sdk.sources.config import SourceConfig
from flow_sdk.sources.files import FileSupport
from flow_sdk.sources.values.call import IncomingCall
from flow_sdk.sources.values.items import MessageItem
from flow_sdk.sources.voice import HANG_UP, VoiceChannel


class VoiceBrowserConfig(SourceConfig):
    """What a browser voice line is configured with. Its key is the credential's, never here."""

    room: str = "desk"
    voice: str = ""
    model: str = ""
    #: OpenAI's API root. Empty means OpenAI's own; a test names a loopback double.
    base_url: str = ""


class VoiceBrowserSource(VoiceChannel):

    Config = VoiceBrowserConfig
    provider = "voice_browser"
    capabilities = ChannelCapabilitiesSpec(
        arrival=frozenset(),
        history=History.NONE,
        threads=Threads.CONVERSATION,
        thread_read=False,
        send_new=False,
        reply=False,
        send_into_thread=True,
        recipients_max=1,
        people=People.NONE,
        files_in=False,
        files_out=FileSupport(),
        reactions_in=False,
        reactions_out=False,
        reactions_per_actor=0,
        read_marking=False,
        read_state=ReadState.NONE,
        keeps_unread=True,
        edits=Seen.NEVER,
        deletes=Seen.NEVER,
        echoes_sends=False,
        permalink=Link.NONE,
        verify=False,
        picker=False,
        calls=Calls.WEBRTC,
        account_key="room",
    )
    actions: ClassVar = (HANG_UP,)
    open_inbound: ClassVar[bool] = True
    #: A line with nobody on it cannot be spoken into: a send then is a draft, kept for when they call.
    sends_may_draft: ClassVar[bool] = True

    async def start_call(self, offer: Any, *, instructions: str) -> "tuple[dict, Optional[IncomingCall]]":
        """A browser's SDP offer → the call, created server side. ``offer.caller`` names who is calling."""
        sdp = str((offer or {}).get("sdp") or "")
        if not sdp.strip():
            raise ValueError("a browser call needs the browser's SDP offer")
        answer, call_id = await live.create(
            self.client(), sdp=sdp, session=live.session_config(self.config, instructions=instructions)
        )
        caller = str((offer or {}).get("caller") or "").strip() or f"browser-{secrets.token_hex(3)}"
        call = IncomingCall(call_id=call_id, caller=caller, dialed=self.account,
                            caller_name=str((offer or {}).get("caller_name") or "").strip())
        return {"sdp": answer}, call

    async def accept(self, call: IncomingCall, *, instructions: str):
        """The call was created with its instructions (``start_call``); only its control channel is left to hold."""
        return self.hold(call, live.LiveCall(self.client(), call.call_id))

    async def reject(self, call: IncomingCall) -> None:
        await live.LiveCall(self.client(), call.call_id).hangup()

    async def say_to(self, person: str, text: str) -> MessageItem:
        """Said into the person's live call. A browser line reaches nobody who is not on it, so with no
        call the message is a draft (no ``sent_at``) — the outcome says so rather than pretending."""
        said = await self.say_live(person, text)
        return said if said is not None else self.said(person, text, f"draft-{secrets.token_hex(6)}", sent_at=None)

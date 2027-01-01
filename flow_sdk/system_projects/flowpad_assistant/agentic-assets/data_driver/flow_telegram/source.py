"""``FlowTelegramSource`` — Telegram on Flowpad's own bot, your Telegram account linked to it.

A ``FlowChannel`` (``flow_sdk/sources/flow_channel.py``): Connect, the gate, inbound and the reply back through the
hub are the same on every such channel. What is Telegram's is here: the envelope is a Bot API ``Update`` (``{"message": …}``), a person is their numeric user id (their private chat with the bot has the
same id), and a message id is only unique inside its chat — so a message is ``<chat id>:<message id>``, exactly as
the hub names it. The deep link is ``t.me/<bot>?start=<code>``: Telegram sends ``/start <code>`` when you press Start.
"""

from __future__ import annotations

from typing import Any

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
from flow_sdk.sources.files import FileSupport
from flow_sdk.sources.flow_channel import FlowChannel, unix_time

#: The medium (the stream inbox shows it as Telegram), not the transport.
CHANNEL = "telegram"


class FlowTelegramSource(FlowChannel):
    provider = "flow_telegram"
    origin_kind = CHANNEL
    channel = CHANNEL
    title = "Telegram"
    capabilities = ChannelCapabilitiesSpec(
        arrival=frozenset({Arrival.PUSH}),
        history=History.NONE,
        threads=Threads.QUOTE,
        thread_read=False,
        send_new=False,
        reply=True,
        send_into_thread=False,
        recipients_max=1,
        people=People.NONE,
        files_in=False,
        files_out=FileSupport(),
        reactions_in=False,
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
        account_key="sender",
    )
    noun = "Telegram account"

    def sender_of(self, value: Any) -> str:
        text = str(value or "").strip()
        return text if text.lstrip("-").isdigit() else ""

    def display_sender(self, sender: str) -> str:
        return f"Telegram {sender}"

    def items_of(self, payload: dict) -> list[dict]:
        message = payload.get("message")
        if not isinstance(message, dict):
            return []
        chat = message.get("chat") if isinstance(message.get("chat"), dict) else {}
        author = message.get("from") if isinstance(message.get("from"), dict) else {}
        chat_id = str(chat.get("id") or "")
        replied = (message.get("reply_to_message") or {}).get("message_id")
        name = " ".join(str(x) for x in (author.get("first_name"), author.get("last_name")) if x)
        return [
            {
                "id": f"{chat_id}:{message.get('message_id')}" if chat_id and message.get("message_id") else "",
                "sender": chat_id,
                "name": name or None,
                "text": str(message.get("text") or ""),
                "reply_to": f"{chat_id}:{replied}" if replied else "",
                "at": unix_time(message.get("date")),
            }
        ]

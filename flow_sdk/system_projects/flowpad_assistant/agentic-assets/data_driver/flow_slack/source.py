"""``FlowSlackSource`` — Slack on Flowpad's own Slack app, your Slack account linked to it.

A ``FlowChannel`` (``flow_sdk/sources/flow_channel.py``): Connect, the gate, inbound and the reply back through the
hub are the same on every such channel. What is Slack's is here: the envelope is an Events API ``event_callback`` (a DM to the
app, naming the person as ``user``), a person is their Slack user id, and a
message is ``<channel>:<ts>``, exactly as the hub names it. Connect's link adds the Flow app to the person's
workspace and opens its DM, where they send ``link <code>``.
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

#: The medium (the stream inbox shows it as Slack), not the transport.
CHANNEL = "slack"


class FlowSlackSource(FlowChannel):
    provider = "flow_slack"
    origin_kind = CHANNEL
    channel = CHANNEL
    title = "Slack"
    capabilities = ChannelCapabilitiesSpec(
        arrival=frozenset({Arrival.PUSH}),
        history=History.NONE,
        threads=Threads.NONE,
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
        reactions_per_actor=0,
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
    noun = "Slack account"

    @classmethod
    def own_address_on_hub(cls, provider: str, external_id: str) -> str:
        # A Slack id holds in one workspace: the hub files it as ``<workspace>:<id>``.
        return external_id.rpartition(":")[2] if provider == "slack_channel" else ""

    def sender_of(self, value: Any) -> str:
        text = str(value or "").strip()
        return text if text.isalnum() else ""

    def display_sender(self, sender: str) -> str:
        return f"Slack {sender}"

    def items_of(self, payload: dict) -> list[dict]:
        event = payload.get("event")
        if not isinstance(event, dict) or event.get("type") != "message":
            return []
        channel, ts = str(event.get("channel") or ""), str(event.get("ts") or "")
        replied = str(event.get("thread_ts") or "")
        return [
            {
                "id": f"{channel}:{ts}" if channel and ts else "",
                "sender": str(event.get("user") or ""),
                "name": None,
                "text": str(event.get("text") or ""),
                "reply_to": f"{channel}:{replied}" if replied and replied != ts else "",
                "at": unix_time(ts),
            }
        ]

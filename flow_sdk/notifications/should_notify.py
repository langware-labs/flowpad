"""Whether a message's arrival raises the new-message notification: only a message a person wrote does.

Prompt, CLI and live-session traffic never does -- the session that sent it already knows. ``notify_message_arrival``
asks this once, for every path that raises it (a hub message, an automation's message, Remote control).
"""

from __future__ import annotations

from typing import Any

from flow_sdk.builtin.conversation_channel import AUTOMATIONS, REMOTE_CONTROL


def is_session_traffic(attachments: Any, remote_worker_session_id: Any) -> bool:
    """A live-session message that lives only in the session view: a prompt, an answer, a lifecycle line. The prompt
    that OPENS a session is not: its card asks the host to approve it (its carrier has the ``session_start`` marker)."""
    from flow_sdk.builtin.flow_message import (  # noqa: PLC0415
        SESSION_START_MARKER_KEY,
        carrier_marker,
        has_session_carrier,
    )

    if not has_session_carrier(attachments) and not remote_worker_session_id:
        return False
    return SESSION_START_MARKER_KEY not in (carrier_marker(attachments) or {})


async def should_notify(fm: Any) -> bool:
    """No for:
    - live-session traffic (its own lines, the turns sent into it and their answers) -- but the request that
      opens one does notify the host, who must approve it;
    - a note that a staffer looked at a ticket (nobody wrote anything);
    - a machine's IT reply (one send answers once per machine, in a table) -- but how an upgrade ended does;
    - Remote control: the owner's own prompts and the assistant's answers to them;
    - the note that a session's reply wait was answered (the session waking IS the result);
    - a message this machine's own person wrote (an echo of their send).
    Yes for anything else: a person's message, and every other automation result."""
    from flow_sdk.app.automation_message import trigger_id_of  # noqa: PLC0415
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.builtin.flow_message import (  # noqa: PLC0415
        SESSION_START_MARKER_KEY,
        carrier_marker,
        is_upgrade_reply,
        live_session_event_of,
    )
    from flow_sdk.builtin.trigger import Trigger  # noqa: PLC0415
    from flow_sdk.builtin.user import User  # noqa: PLC0415
    from flow_sdk.schema.data_spec.guest_message_spec import is_view_note  # noqa: PLC0415

    opens_session = SESSION_START_MARKER_KEY in (carrier_marker(fm.attachment) or {})  # the host must approve it
    if is_session_traffic(fm.attachment, fm.remote_worker_session_id) or (
        not opens_session and live_session_event_of(fm) is not None
    ):
        return False
    if (fm.it_reply and not is_upgrade_reply(fm.it_reply)) or is_view_note(fm):
        return False
    conv = await Conversation.get_by_id(fm.conversation_id)
    channel = getattr(conv, "channel", None)
    if channel == REMOTE_CONTROL.name:
        return False
    if channel == AUTOMATIONS.name:  # Flowpad wrote it, under the automation's name
        if (fm.card() or {}).get("status") != "done":
            return True
        rule = await Trigger.get_by_id(trigger_id_of(conv)) if trigger_id_of(conv) else None
        return not (rule is not None and rule.awaits_reply)
    return str(fm.sender_id or "") not in await User.self_ids()

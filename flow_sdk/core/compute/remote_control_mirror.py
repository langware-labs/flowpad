"""The hub's copy of a Remote control conversation is not kept on a machine that is remote-controlled.

Such a machine writes its own Remote control conversation (``remote_control_chat``): what was asked from the
phone and what the assistant answered, as it happens, hub or no hub. The hub keeps the same exchange as a
conversation of its owner's, and a desktop mirrors its owner's hub conversations -- so the machine's Stream Inbox showed
the exchange twice. Here the hub's copy is hub-only on such a machine, the way a hub-only message kind is: read
at the hub, never kept as a local row.

The hub's row does not say which machine it drives, so on a remote-controlled machine every hub conversation of
that kind is left at the hub. A machine that is not remote-controlled mirrors them like any other conversation.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

KIND = "remote_control"

#: Hub conversations already known to be hub-only here / known to be mirrored here, by id.
_HUB_ONLY: set[str] = set()
_MIRRORED: set[str] = set()


def controlled_machine(store: Path | None = None) -> bool:
    """Whether this machine was set up for Remote control (its node is locked)."""
    from flow_sdk.core.compute import access_keys  # noqa: PLC0415

    return access_keys.this_machine_locked(store)


def hub_only_row(hub_row: dict[str, Any] | None, *, controlled: bool) -> bool:
    """Whether a hub conversation row stays at the hub on this machine. Pure."""
    return controlled and str((hub_row or {}).get("kind") or "") == KIND


async def drop_local_copy(conversation_id: str) -> None:
    """Remove a copy an earlier sync left here: the row with its messages."""
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

    try:
        await Conversation.drop_hub_deleted(conversation_id)
    except Exception as e:  # noqa: BLE001 — the next sync tries again
        logger.debug("remote control: the hub's copy %s is not removed yet: %s", conversation_id, e)


async def note_hub_row(hub_row: dict[str, Any]) -> bool:
    """A hub conversation row arrived: True when it stays at the hub (any local copy is dropped)."""
    conversation_id = str((hub_row or {}).get("id") or "")
    if not conversation_id:
        return False
    if str(hub_row.get("kind") or "") != KIND:
        _MIRRORED.add(conversation_id)  # a kind never changes: no later message asks again
        return False
    if not controlled_machine():
        return False
    _MIRRORED.discard(conversation_id)
    if conversation_id not in _HUB_ONLY:
        _HUB_ONLY.add(conversation_id)
        await drop_local_copy(conversation_id)
    return True


async def hub_only_conversation(conversation_id: str, store: Path | None = None) -> bool:
    """Whether a hub message of this conversation is left at the hub. Asks the hub once per unknown conversation,
    and only on a remote-controlled machine."""
    conversation_id = str(conversation_id or "")
    if not conversation_id or conversation_id in _MIRRORED or not controlled_machine(store):
        return False
    if conversation_id in _HUB_ONLY:
        return True
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.db.drivers.db_base_record import BuiltinEntityType  # noqa: PLC0415

    # The hub's row says what it is. A local row does not: a path that met it through a message keeps it bare.
    local = await Conversation.get_one({"id": conversation_id})
    if local is not None and str(getattr(local, "kind", "") or "") == KIND:
        row: Any = {"id": conversation_id, "kind": KIND}
    else:
        try:
            row = await HubProxy.try_call("GET", BuiltinEntityType.CONVERSATION, conversation_id)
        except Exception as e:  # noqa: BLE001 — unknown stays unknown: asked again with the next message
            logger.debug("remote control: the hub did not say what %s is: %s", conversation_id, e)
            return False
    if not isinstance(row, dict) or not row.get("id"):
        return False
    if await note_hub_row(row):
        return True
    _MIRRORED.add(conversation_id)
    return False

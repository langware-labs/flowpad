"""The local WebSocket sees one ordered DataOp stream across all producers."""

import json

import pytest

from flow_sdk.api import messages as current_messages
from flow_sdk.api.api_types import messages as compatibility_messages
from flow_sdk.fs_store.type_id import TypeId as CompatibilityTypeId
from flow_sdk.fs_store.type_id import TypeId as CurrentTypeId
from flow_sdk.core.network import resource_tracker

ENTITY_ID = "10000000-0000-4000-8000-000000000001"
UPDATE_AND_EVENT = 2


def test_wire_sequence_overrides_independent_producer_counters() -> None:
    current = current_messages.DataOpMessage(
        op=current_messages.OperationType.UPDATE,
        to_entity=CurrentTypeId(type="task", id=ENTITY_ID),
        data={"id": ENTITY_ID, "type": "task", "status": "to_do"},
    )
    compatibility = compatibility_messages.DataOpMessage(
        op=compatibility_messages.OperationType.UPDATE,
        to_entity=CompatibilityTypeId(type="task", id=ENTITY_ID),
        data={"id": ENTITY_ID, "type": "task", "status": "in_progress"},
    )
    # Recreate the real hazard: the newer logical frame came from a producer
    # whose private counter is lower than the previous producer's counter.
    current.instance_id = 900
    compatibility.instance_id = 1

    first = resource_tracker._prepare_data_op_message(current)
    second = resource_tracker._prepare_data_op_message(compatibility)

    assert first["instance_id"] != 900
    assert second["instance_id"] != 1
    assert second["instance_id"] == first["instance_id"] + 1


def test_cleared_entity_field_travels_as_null() -> None:
    """The client merges an update into its row: an omitted field keeps the old value."""
    from flow_sdk.builtin.conversation import Conversation

    conversation = Conversation(id=ENTITY_ID, title="t", ended_at=None)
    op = current_messages.DataOpMessage(
        op=current_messages.OperationType.UPDATE,
        to_entity=CurrentTypeId(type="conversation", id=ENTITY_ID),
        data=conversation,
    )

    wire = resource_tracker._prepare_data_op_message(op)

    assert "ended_at" in wire["data"] and wire["data"]["ended_at"] is None


@pytest.mark.asyncio
async def test_an_event_never_overtakes_the_row_update_saved_before_it(monkeypatch) -> None:
    """``flow show`` saves the display history, then sends ``on_show``: a client that reads the
    row on the event must find the entry there."""
    from flow_sdk.app.actions import watch_registry
    from flow_sdk.core.network import connections

    class _Socket:
        def __init__(self) -> None:
            self.sent: list[str] = []

        async def send_text(self, text: str) -> None:
            self.sent.append(json.loads(text)["message_type"])

    socket = _Socket()
    monkeypatch.setattr(connections, "get_all_connections", lambda: {"tab-1": socket})
    monkeypatch.setattr(watch_registry, "get_watched_by", lambda _key: {"tab-1"})
    update = current_messages.DataOpMessage(
        op=current_messages.OperationType.UPDATE,
        to_entity=CurrentTypeId(type="task", id=ENTITY_ID),
        data={"id": ENTITY_ID, "type": "task", "status": "to_do"},
    )

    await resource_tracker.handle_entity_op(update)
    reached = await resource_tracker.send_flow_data_to_entity(f"task-{ENTITY_ID}", {"element_type": "entity_event"})

    assert reached == {"tab-1"}
    assert len(socket.sent) == UPDATE_AND_EVENT and socket.sent[-1] == "flow_data_msg"
    assert resource_tracker._UNSENT_UPDATES == {}

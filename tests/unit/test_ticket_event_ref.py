"""A ticket event's typed reference, read from the hub's ``metadata.ticket_event``, old lines included."""

from flow_sdk.builtin.flow_message import FlowMessage, FlowMessageKind, derive_ticket_event
from flow_sdk.schema.data_spec.guest_message_spec import TicketEventKind, TicketEventRef


def test_a_pickup_and_a_line_from_before_event_existed_both_read():
    fm = FlowMessage(text="Flowpad Support picked up your ticket.")
    derive_ticket_event(fm, {"metadata": {"ticket_event": {"event": "picked_up", "by": "desk"}}})
    assert fm.kind == FlowMessageKind.TICKET_EVENT and fm.ticket_event.event is TicketEventKind.PICKED_UP
    assert TicketEventRef.from_hub({"status": "open", "by": "requester"}).event is TicketEventKind.REOPENED
    assert TicketEventRef.from_hub({"event": "nonsense"}) is None

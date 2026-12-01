"""Put a test process in a status without driving the events that lead there."""

from flow_sdk.builtin.agentic_process.session_status import next_status
from flow_sdk.core.entity.projected_fields import PROJECTION_SENTINEL


def set_status(process, status: str, *, dismissed: bool = False) -> None:
    """Test setup only: production code moves the status through ``apply_status`` / ``transition``.
    A plain fake (no projection guard) just gets the attributes."""
    if hasattr(process, "_set_projection"):
        process._set_projection("status", status, PROJECTION_SENTINEL)
        process._set_projection("dismissed", dismissed, PROJECTION_SENTINEL)
    else:
        process.status, process.dismissed = status, dismissed


class FakeStatusMixin:
    """``apply_status`` for a fake process: the real transition table, no guard, no save."""

    status = "ready"
    pty_mode = False

    def apply_status(self, event, **facts) -> bool:
        nxt = next_status(self.status, event, pty_mode=bool(self.pty_mode), **facts)
        changed, self.status = nxt != self.status, nxt
        return changed

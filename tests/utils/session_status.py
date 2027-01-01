"""Put a test process in a status without driving the events that lead there."""

from flow_sdk.builtin.agentic_process.session_status import next_status


def set_status(process, status: str, *, dismissed: bool = False) -> None:
    """Test setup only: production code moves the status through ``apply_status`` / ``transition``.
    A plain fake just gets the attributes."""
    if hasattr(process, "_project_status"):
        process._project_status(status, dismissed)
    else:
        process.status, process.dismissed = status, dismissed


class FakeStatusMixin:
    """``apply_status`` for a fake process: the real transition table, no save."""

    status = "ready"
    pty_mode = False

    async def settle_ended_turn(self) -> None:
        await self.notify_updated()

    def apply_status(self, event, **facts) -> bool:
        nxt = next_status(self.status, event, pty_mode=bool(self.pty_mode), **facts)
        changed, self.status = nxt != self.status, nxt
        return changed


def live_worker(process) -> None:
    """Test setup only: the session's worker is alive (this test process stands in for it), so a
    mid-turn transcript tail counts as a turn in flight."""
    import os

    from flow_sdk.builtin.agentic_process import worker_identity

    process.worker_proc = worker_identity.identify(os.getpid())

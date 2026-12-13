"""Backend restart markers and worker-exit classification.

The session's status lives in ``flow_sdk/builtin/agentic_process/session_status.py``.
"""

from __future__ import annotations

import os
import signal

from flow_sdk.instances.restart_marker import BACKEND_RESTART_MARKER_FILENAME, request_backend_restart  # noqa: F401

_RECOVERABLE_WORKER_SIGNALS = frozenset(
    int(signum)
    for name in ("SIGTERM", "SIGKILL", "SIGHUP")
    if (signum := getattr(signal, name, None)) is not None
)


def backend_restart_requested() -> bool:
    """Whether this exact backend generation is being replaced in-place."""
    from flow_sdk.instance_settings import get_instance_settings

    marker = (
        get_instance_settings().instance_dir
        / BACKEND_RESTART_MARKER_FILENAME
    )
    try:
        return int(marker.read_text().strip()) == os.getpid()
    except (OSError, ValueError):
        return False


def is_recoverable_worker_interruption(exit_code: int | None) -> bool:
    """Whether a signal exit is an external termination rather than a crash."""
    return (
        exit_code is not None
        and exit_code < 0
        and -exit_code in _RECOVERABLE_WORKER_SIGNALS
    )


def clear_backend_restart_request() -> None:
    """Consume a restart marker after the replacement backend has started."""
    from flow_sdk.instance_settings import get_instance_settings

    (get_instance_settings().instance_dir / BACKEND_RESTART_MARKER_FILENAME).unlink(missing_ok=True)

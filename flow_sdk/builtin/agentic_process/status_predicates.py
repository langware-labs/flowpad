"""Turn EVIDENCE, and the derived ``WorkerMode`` (Interactive / CLI).

The session's status is saved (``session_status``); "is a turn in flight" for every
reader is ``is_working(process.status)``. :func:`is_turn_busy` is the evidence that
status is written FROM (``AgenticProcess.follow_worker``): the prompt lock, the worker
registry, a terminal's mid-turn transcript tail. Only the status writer and the
admission guards (``switch-mode`` / ``restart`` 409, the prompt gate) read it — a
guard must see a turn admitted a moment ago, before its status write lands.

See ``docs/agent/agentic_process_statuses.md``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from flow_sdk._compat import StrEnum
from flow_sdk.builtin.worker_history import _coerce_datetime
from flow_sdk.transcript_analyzer.worker_status import (
    WorkerStatus,
)
from flow_sdk.transcript_analyzer.worker_status import (
    is_running as is_worker_running,
)
from flow_sdk.transcript_analyzer.worker_status import (
    is_terminal as is_worker_terminal,
)

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess


__all__ = [
    "is_turn_busy",
    "is_ready_for_input",
    "is_worker_running",
    "is_worker_terminal",
    "WorkerMode",
    "get_worker_mode",
]


class WorkerMode(StrEnum):
    """Which mode the worker is currently running in.

    Derived from the *transport* ``pty_mode``, not tab ``visible``:
      - ``pty_mode is True``  → ``INTERACTIVE`` (PTY worker, xterm in the dock)
      - ``pty_mode is False`` → ``CLI`` (headless ``claude -p`` subprocess per turn)

    A hidden live PTY (``visible=False`` but ``pty_mode=True``) is still an
    INTERACTIVE worker — visibility is only tab chrome. ``session_id`` survives
    both directions (both modes write the same
    ``~/.claude/projects/<encoded-cwd>/<sid>.jsonl``), so switching is two-way via
    the ``switch-mode`` action.
    """

    INTERACTIVE = "interactive"
    CLI = "cli"


def get_worker_mode(process: "AgenticProcess") -> WorkerMode:
    """Derive ``WorkerMode`` from the transport intent ``process.pty_mode``."""
    return WorkerMode.INTERACTIVE if process.pty_mode else WorkerMode.CLI


# ---------------------------------------------------------------------------
# The busy predicate — single source of truth for "is a turn in flight?"
#
# Mirrored byte-for-byte in TS by the ``worker_busy`` set in
# ``test_fixtures/status_sets.json`` (consumed by ``isBusy`` / the wire
# projection on both sides).
# ---------------------------------------------------------------------------

# Raw worker statuses that mean "the worker is mid-turn and the user must wait".
# NOTE api_error is deliberately NOT here: an API error is something the user can
# just re-prompt past, so it maps to a *ready* process status. While a turn is
# genuinely retrying the prompt lock (or ``_turn_in_flight``) is held, which
# keeps the process ``busy`` regardless of this set.
_BUSY_WORKER_STATUSES: frozenset[WorkerStatus] = frozenset(
    {
        WorkerStatus.INITIALIZING,
        WorkerStatus.WORKING,
        WorkerStatus.THINKING,
        WorkerStatus.TOOL_CALL,
        WorkerStatus.TOOL_RUNNING,
    }
)


def is_turn_busy(
    process: "AgenticProcess",
    worker_status: WorkerStatus | None = None,
) -> bool:
    """True when a turn is in flight — the single ``busy`` boolean.

    ``busy`` is a function of process state, resolved from six signals (any
    one → busy):

      1. the per-process prompt lock is held (headless / chat-over-PTY turn), OR
      2. a print-mode worker is registered globally (covers separately hydrated
         transcript-watcher instances), OR
      3. ``_turn_in_flight`` is set (a worker spinning up before its transcript
         lands), OR
      4. the raw ``worker_status`` is a mid-turn activity state
         (``_BUSY_WORKER_STATUSES``) — **INTERACTIVE (PTY) transport only**, and
         only if the live worker wrote that tail (:func:`_tail_predates_worker`); a permission
         prompt holds the turn midway, so it counts too, OR
      5. another live OS process is running a turn on it
         (:func:`turn_owned_elsewhere` — a local deployment's loop), OR
      6. its headless turn task is still running its tail (slot release, turn-end
         bookkeeping) — the worker can read terminal a moment before that ends.

    A native-xterm turn holds no lock and sets no ``_turn_in_flight`` flag, so
    (3) is the only signal that keeps it ``busy`` — that is why the ``switch-mode``
    409 must key on this predicate, not the lock alone.

    Signal (4) is transport-gated: every CLI-mode (headless ``claude -p``) turn
    already has a registered worker, prompt lock, or ``_turn_in_flight`` for its whole duration,
    so for CLI mode the transcript tail adds nothing — and it lies. A killed or
    crashed print-mode CLI never writes its terminal transcript entry, leaving a
    mid-turn tail forever; counting it would pin ``busy`` True with no live turn
    to cancel (the "can't stop the conversation" bug). A live PTY worker, by
    contrast, is exactly the case the tail signal exists for.

    ``worker_status`` is optional — if the caller already resolved it (e.g. the
    serializer), pass it to avoid a second transcript tail-read.
    """
    # Lazy import breaks the cycle: agentic_process imports this leaf module at
    # load time. ``_PROMPT_LOCKS`` is the single runtime source; both headless
    # (``prompt``) and chat-over-PTY turns hold it for the turn's duration.
    try:
        from flow_sdk.builtin.agentic_process.agentic_process import (
            prompt_lock_locked,
            prompt_task_active,
            prompt_worker_active,
        )
    except Exception:
        prompt_lock_locked = None
        prompt_task_active = None
        prompt_worker_active = None
    if prompt_lock_locked is not None and prompt_lock_locked(process.id):
        return True
    if prompt_worker_active is not None and prompt_worker_active(process.id):
        return True
    if prompt_task_active is not None and prompt_task_active(process.id):
        return True
    if getattr(process, "_turn_in_flight", False):
        return True
    if turn_owned_elsewhere(process, worker_status):
        return True
    if get_worker_mode(process) is not WorkerMode.INTERACTIVE:
        return False
    resolved = worker_status if worker_status is not None else process.fetch_worker_status()
    if resolved is WorkerStatus.PENDING_USER:
        from flow_sdk.builtin.agentic_process import permission_wait  # noqa: PLC0415 -- cycle

        return permission_wait.open_for(process) is not None
    if resolved not in _BUSY_WORKER_STATUSES or _tail_predates_worker(process):
        return False
    # A mid-turn tail counts only while the worker that writes it is alive: a killed worker's last
    # line (a tool result) reads mid-turn forever, and a restart must not take it for a turn.
    return bool(getattr(process, "remote", False)) or _worker_alive(process)


def _worker_alive(process: "AgenticProcess") -> bool:
    from flow_sdk.builtin.agentic_process import worker_identity  # noqa: PLC0415

    return worker_identity.alive(getattr(process, "worker_proc", None))


def _tail_predates_worker(process: "AgenticProcess") -> bool:
    """True when the live PTY worker has not written its transcript since it launched.

    A mid-turn tail then belongs to the worker BEFORE it -- killed between a
    tool's result and its reply -- and nobody is working on that turn. A resumed
    ``claude --resume`` sits idle at its prompt and writes nothing until the next
    message (it holds the closing "No response requested." in memory until then),
    so without this a session reopened over an interrupted turn read ``busy`` and
    greyed the Chat switch until a new turn ended.
    """
    from datetime import datetime  # noqa: PLC0415

    from flow_sdk.builtin.agentic_process import transcript_cache  # noqa: PLC0415 -- cycle
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (  # noqa: PLC0415
        AgenticProcessContextKey,
    )

    started_at = (getattr(process, "context_data", None) or {}).get(AgenticProcessContextKey.WORKER_STARTED_AT.value)
    path = transcript_cache.transcript_path(process) if started_at else None
    if path is None:
        return False
    try:
        started = datetime.fromisoformat(started_at).timestamp()
        if path.stat().st_mtime < started:
            return True
        # The file changed, but not necessarily by a turn: a resumed ``claude --resume`` appends
        # untimestamped bookkeeping rows (cost-state, api-request-route) at launch. Only a
        # timestamped row written after the worker started is the live worker's.
        last = _last_entry_time(path)
        return last is not None and last < started
    except (OSError, ValueError):
        return False


def _last_entry_time(path: "Path", window: int = 65536) -> float | None:
    """The newest ``timestamp`` among the transcript's last rows (epoch seconds), or None."""
    import json  # noqa: PLC0415

    with path.open("rb") as f:
        f.seek(0, 2)
        f.seek(max(0, f.tell() - window))
        lines = f.read().splitlines()
    for raw in reversed(lines):
        try:
            at = _coerce_datetime(json.loads(raw).get("timestamp"))  # ISO, or OpenCode's epoch-ms
        except (ValueError, AttributeError):
            continue
        if at:
            return at.timestamp()
    return None


def turn_owned_elsewhere(process: "AgenticProcess", worker_status: WorkerStatus | None = None) -> bool:
    """True when ANOTHER live OS process is running a turn on *process*.

    Signals 1–3 of :func:`is_turn_busy` live in the memory of the process that
    runs the turn. A local agent deployment runs its turns in its own process
    (``builtin/agent_loop``), so the app — which serves ``busy`` to every client —
    holds none of them. What it can read is the turn record that runner writes on
    the row (``agent_serve.started_record``): a turn STARTED by a pid that is
    still alive is in flight. A dead pid is not — a loop that crashed mid-turn
    must not pin ``busy`` forever (the same trap signal 4 is gated against).

    The record closes only after the runner has read the reply, while the app's
    last live push fires on the transcript's own turn end. So the transcript has
    the last word: once its tail stopped working, the turn is over here too —
    otherwise that final push would leave every client showing "working".
    """
    import os  # noqa: PLC0415

    from flow_sdk.builtin.agent_serve import OWNER_PID, STARTED, turns_of  # noqa: PLC0415

    own = os.getpid()
    owned = any(
        isinstance(record, dict)
        and record.get("status") == STARTED
        and isinstance(record.get(OWNER_PID), int)
        and record[OWNER_PID] != own
        and _pid_alive(record[OWNER_PID])
        for record in turns_of(process).values()
    )
    if not owned:
        return False
    tail = worker_status if worker_status is not None else process.fetch_worker_status()
    return tail is None or tail in _BUSY_WORKER_STATUSES


def _pid_alive(pid: int) -> bool:
    from flow_sdk.core.app_ports import pid_alive  # noqa: PLC0415

    return pid_alive(pid)


def is_ready_for_input(
    process: "AgenticProcess",
    worker_status: WorkerStatus | None = None,
) -> bool:
    """A new prompt can be sent now: the saved status takes one (``session_status.accepts_prompt``)
    and no turn was admitted since it was written."""
    from flow_sdk.builtin.agentic_process.session_status import accepts_prompt  # noqa: PLC0415

    return accepts_prompt(
        process.status, pty_mode=bool(process.pty_mode), has_session=bool(process.session_id)
    ) and not is_turn_busy(process, worker_status)

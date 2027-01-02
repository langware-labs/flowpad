"""Session status — the ONE saved status of an ``AgenticProcess``.

A dot path whose first segment is the family; the rest picks the action:

    starting · working · waiting.question · waiting.plan · waiting.permission
    ready · ready.done · ready.goal · ready.interrupted · ready.background
    ready.interrupted.<cause>   what cut the turn: user · app_closed · process_closed
    error.turn.<reason>   the last turn failed; the worker is fine (re-prompt)
    error.<launch code>   the session is down (fix, then restart) — ``LaunchErrorCode``
    error.crashed
    closing · closed

It changes only when something happens (``StatusEvent``), through ``next_status``.
Nobody derives it: every consumer reads the saved value, and "is a turn in flight"
is ``is_working(status)``. The worker's own raw state (``WorkerStatus``) is a
diagnostic and feeds nothing here. Truth table: ``test_fixtures/session_status_cases.json``.
"""

from __future__ import annotations

from flow_sdk._compat import StrEnum

STARTING = "starting"
WORKING = "working"
WAITING_QUESTION = "waiting.question"
WAITING_PLAN = "waiting.plan"
#: The worker asks to be allowed to run something, in its terminal (``permission_wait``).
WAITING_PERMISSION = "waiting.permission"
READY = "ready"
READY_DONE = "ready.done"
READY_GOAL = "ready.goal"
READY_INTERRUPTED = "ready.interrupted"
#: What cut the turn (``turn_cut``): its person, Flowpad closing, or the worker ended from outside. A plain
#: ``ready.interrupted`` has no known cause (rows written before the causes, a worker that went silent).
CUT_BY_USER, CUT_BY_APP, CUT_BY_PROCESS = INTERRUPT_CAUSES = ("user", "app_closed", "process_closed")
#: The turn ended, but work it launched (a background command, a monitor, a subagent) still runs
#: and will wake the worker. Not done, not the person's to act on.
READY_BACKGROUND = "ready.background"
ERROR_CRASHED = "error.crashed"
CLOSING = "closing"
CLOSED = "closed"

_ERROR_TURN = "error.turn"
#: Why a turn failed — a closed set, so the statuses can be listed in a query.
TURN_ERROR_REASONS = ("signed_out", "limit", "refused", "timeout")
#: Resting results a person has not looked at yet — with waiting/error, the "Requiring your action"
#: list (``needs_you``). ONLY statuses the person must act on belong here. A session whose own work
#: still runs (background tasks, monitors, subagents) is ``ready.background`` and stays OUT; it joins
#: the list once that work wakes it and the resulting turn ends. Do not add a status here unless the
#: person must act on it.
_UNREVIEWED = frozenset({READY_DONE, READY_GOAL})


class StatusEvent(StrEnum):
    """What happened to the session. The only inputs that move its status."""

    START_REQUESTED = "start_requested"
    WORKER_UP = "worker_up"
    TURN_STARTED = "turn_started"
    QUESTION_ASKED = "question_asked"
    PLAN_PRESENTED = "plan_presented"
    PERMISSION_ASKED = "permission_asked"
    TURN_ENDED = "turn_ended"
    TURN_INTERRUPTED = "turn_interrupted"
    TURN_FAILED = "turn_failed"
    LAUNCH_FAILED = "launch_failed"
    LAUNCH_CLEARED = "launch_cleared"
    CRASHED = "crashed"
    EXIT_REQUESTED = "exit_requested"
    WORKER_EXITED = "worker_exited"
    #: The backend restarted: every worker it ran is gone, and with it any turn in flight.
    BACKEND_RESTARTED = "backend_restarted"


def family(status: str | None) -> str:
    return (status or CLOSED).split(".", 1)[0]


def error_turn(reason: str = "") -> str:
    return f"{_ERROR_TURN}.{reason}" if reason in TURN_ERROR_REASONS else _ERROR_TURN


def interrupted(cause: str = "") -> str:
    return f"{READY_INTERRUPTED}.{cause}" if cause in INTERRUPT_CAUSES else READY_INTERRUPTED


def is_interrupted(status: str | None) -> bool:
    """The last turn was cut before it finished, whatever cut it."""
    return status == READY_INTERRUPTED or (status or "").startswith(READY_INTERRUPTED + ".")


def in_turn(status: str | None) -> bool:
    """A turn is running, or holds for its person's answer."""
    return family(status) in ("working", "waiting")


#: ``in_turn``, for queries.
IN_TURN_STATUSES = (WORKING, WAITING_QUESTION, WAITING_PLAN, WAITING_PERMISSION)
#: Every status in which a terminal (PTY) session's worker is alive — for queries.
LIVE_STATUSES = (
    *IN_TURN_STATUSES, READY, READY_DONE, READY_GOAL, READY_BACKGROUND,
    READY_INTERRUPTED, *(f"{READY_INTERRUPTED}.{cause}" for cause in INTERRUPT_CAUSES),
    _ERROR_TURN, *(f"{_ERROR_TURN}.{reason}" for reason in TURN_ERROR_REASONS),
)


def error_launch(code: str) -> str:
    return f"error.{code}"


def is_turn_error(status: str | None) -> bool:
    """The last turn failed and the worker is still usable."""
    return status == _ERROR_TURN or (status or "").startswith(_ERROR_TURN + ".")


def is_session_error(status: str | None) -> bool:
    """The session itself is down: a launch failure or a crash."""
    return family(status) == "error" and not is_turn_error(status)


def is_working(status: str | None) -> bool:
    """A turn is in flight — the one meaning of "busy"."""
    return status == WORKING


def has_active_work(status: str | None) -> bool:
    """Work is running now: a turn, or the background work a finished turn left behind."""
    return is_working(status) or status == READY_BACKGROUND


def needs_you(status: str | None) -> bool:
    """The session waits for its person (before the ``dismissed`` flag is applied)."""
    return family(status) in ("waiting", "error") or status in _UNREVIEWED or is_interrupted(status)


def seen_by_looking(status: str | None) -> bool:
    """Looking at the session is enough to take it off the list only when its goal is met: nothing
    is left to do. Every other status waits for an act (a prompt, a dismiss, a menu action)."""
    return status == READY_GOAL


def worker_up(status: str | None) -> bool:
    """A terminal (PTY) session's worker is alive. A chat session keeps none between turns."""
    return family(status) in ("working", "waiting", "ready") or is_turn_error(status)


def has_worker(status: str | None, *, pty_mode: bool, resting: bool = False) -> bool:
    """An OS worker exists or is coming up / going down. A chat session has one only during a turn, and a ``resting``
    one has given it up (``idle_rest``)."""
    if status in (STARTING, CLOSING):
        return True
    return worker_up(status) and not resting if pty_mode else is_working(status)


def is_startable(status: str | None) -> bool:
    return status == CLOSED or is_session_error(status)


def accepts_prompt(status: str | None, *, pty_mode: bool, has_session: bool = False) -> bool:
    """A new prompt can be sent now. Never on a permission prompt: a digit in it, or its Enter, would answer that."""
    if status == WAITING_PERMISSION:
        return False
    if family(status) in ("ready", "waiting") or is_turn_error(status):
        return True
    return status == CLOSED and not pty_mode and has_session


_ASKED = {
    StatusEvent.QUESTION_ASKED: WAITING_QUESTION,
    StatusEvent.PLAN_PRESENTED: WAITING_PLAN,
    StatusEvent.PERMISSION_ASKED: WAITING_PERMISSION,
}


def next_status(
    current: str | None,
    event: StatusEvent,
    *,
    pty_mode: bool = False,
    worker_alive: bool = False,
    goal_met: bool = False,
    background_work: bool = False,
    fresh_turn: bool = False,
    reason: str = "",
    code: str = "",
    cause: str = "",
    just_cut: bool = False,
) -> str:
    """The status after *event*. Returns *current* when the event does not apply."""
    current = current or CLOSED
    if event is StatusEvent.LAUNCH_FAILED:
        return error_launch(code or "unknown")
    if event is StatusEvent.CRASHED:
        return ERROR_CRASHED
    if event is StatusEvent.LAUNCH_CLEARED:
        # A terminal whose worker is still at its prompt (a launch prompt answered) needs no restart.
        return (READY if worker_alive or not pty_mode else CLOSED) if is_session_error(current) else current
    if event is StatusEvent.START_REQUESTED:
        # A respawn under a live status (recovery, chat -> terminal) keeps what the session was doing.
        return STARTING if current in (CLOSED, CLOSING, READY) or is_session_error(current) else current
    if event is StatusEvent.WORKER_UP:
        return READY if current == STARTING else current
    if event is StatusEvent.EXIT_REQUESTED:
        return CLOSING if current != CLOSED else current
    if event is StatusEvent.BACKEND_RESTARTED:
        # A turn in flight was cut short — a question or plan with it: the worker that asked is gone, and
        # a respawned one (``--resume``) does not ask again. An exit under way is done. A terminal's
        # resting status is otherwise kept for the watchdog that respawns it; a chat keeps no worker.
        if in_turn(current) or (current == STARTING and not pty_mode):
            return interrupted(CUT_BY_APP)
        return CLOSED if current == CLOSING else current
    if event is StatusEvent.WORKER_EXITED:
        # A session-level error already says why the worker is gone.
        return current if is_session_error(current) else CLOSED
    if current in (CLOSING, CLOSED) and event is not StatusEvent.TURN_STARTED:
        return current
    if event is StatusEvent.TURN_STARTED:
        return current if current == CLOSING else WORKING
    if event in _ASKED:
        return current if is_session_error(current) else _ASKED[event]
    # A late or repeated turn end never rewrites a resting status — unless the worker wrote this turn
    # after it started (``fresh_turn``): a turn that started and ended between two looks.
    # Background work that ended without waking the worker settles into the result it was holding.
    if current == READY_BACKGROUND and event is StatusEvent.TURN_ENDED and not background_work:
        return READY_GOAL if goal_met else READY_DONE
    # The worker reports its running work a moment after its turn reads as ended: the result was not final.
    if current in _UNREVIEWED and event is StatusEvent.TURN_ENDED and background_work:
        return READY_BACKGROUND
    recut = just_cut and is_interrupted(current)  # the worker was already going down when its turn read as stopped
    if not in_turn(current) and current != STARTING and not recut and not (fresh_turn and current == READY):
        return current
    if event is StatusEvent.TURN_ENDED:
        if background_work:
            return READY_BACKGROUND
        return READY_GOAL if goal_met else READY_DONE
    if event is StatusEvent.TURN_INTERRUPTED:
        return interrupted(cause)
    if event is StatusEvent.TURN_FAILED:
        return error_turn(reason)
    return current


#: A remote machine on an older version still sends the lifecycle words it used before.
_OLD_LIFECYCLE = {"new": READY, "starting": STARTING, "running": READY, "stopping": CLOSING, "stopped": CLOSED,
                  "failed": ERROR_CRASHED}


def from_remote(status: str | None) -> str:
    """A status a remote machine reported, in this vocabulary."""
    return _OLD_LIFECYCLE.get(status or "", status or CLOSED)

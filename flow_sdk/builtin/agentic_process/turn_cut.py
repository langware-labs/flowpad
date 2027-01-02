"""Who cut a turn: ``ready.interrupted.<cause>`` (``session_status.INTERRUPT_CAUSES``).

Nothing left behind tells it afterwards: a killed Codex writes the same abort line as a stopped one, and a
Copilot terminal ended from outside exits with 0 like a typed ``/exit``. So it is noted where it happens.
In memory only: a backend that dies takes its notes along, and the next boot writes ``app_closed``.
"""

from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING

from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.builtin.agentic_process import worker_identity
from flow_sdk.builtin.process_lifecycle import backend_restart_requested

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process import AgenticProcess

#: A worker's exit this soon after a key, or after its turn was cut, belongs to it. Links two events; nothing waits on it.
_LINK_SECONDS = 5.0
#: Keys that stop a turn or quit a worker: Esc, Ctrl-C, Ctrl-D, Enter, and the digit that picks a menu line.
#: A terminal also answers its program on this channel (focus, mouse, cursor position): longer escape sequences.
_KEY = re.compile(rb"\x1b+|[\x03\x04]+|[0-9]|[^\x1b]*\r")

_closing = False
_stopped: set[str] = set()  # process ids whose chat turn its person stopped
_key_at: dict[str, float] = {}  # shell id -> the last such key
_cut_at: dict[str, float] = {}  # process id -> when a live terminal worker's turn read as cut


def note_shutdown() -> None:
    """This backend is going down. Only a flag: safe from a signal handler."""
    global _closing
    _closing = True


def app_closing() -> bool:
    return _closing or backend_restart_requested()


def note_stop(process_id: str) -> None:
    _stopped.add(process_id)


def note_turn(process_id: str) -> None:
    """A new chat turn got its worker: an earlier Stop is spent."""
    _stopped.discard(process_id)


def forget(process_id: str) -> None:
    """The session is gone, and its notes with it."""
    _stopped.discard(process_id)
    _cut_at.pop(process_id, None)


def decides(data: bytes) -> bool:
    """A key that stops a turn, quits a worker or picks a menu line."""
    return _KEY.fullmatch(data) is not None


def note_key(shell_id: str, data: bytes) -> None:
    """What the terminal sent: only a key that can stop or quit counts."""
    if decides(data):
        note_press(shell_id)


def note_press(shell_id: str) -> None:
    """The person acted on this terminal: such a key, or Flowpad's own Stop or Submit, which type for them."""
    for old in [shell for shell, at in _key_at.items() if not _recent(at)]:
        del _key_at[old]  # no exit reads it any more, and a plain terminal has none
    _key_at[shell_id] = time.monotonic()


def _recent(at: float | None) -> bool:
    return at is not None and time.monotonic() - at < _LINK_SECONDS


def worker_gone(process: "AgenticProcess") -> bool:
    """A terminal whose worker is dead: its exit callback says what cut the turn, with the exit in hand."""
    return bool(process.pty_mode and process.worker_proc) and not worker_identity.alive(process.worker_proc)


def cause(process: "AgenticProcess", *, silent: bool = False) -> str:
    """Why this session's turn reads as cut. *silent*: it only stopped writing, which has no known cause."""
    process_id = str(process.id)
    if app_closing():
        return ss.CUT_BY_APP
    if not process.pty_mode:
        return ss.CUT_BY_USER if process_id in _stopped else ss.CUT_BY_PROCESS
    if silent:
        return ""
    # A terminal worker that lives on without its turn was stopped by its person.
    if ss.in_turn(process.status):
        _cut_at[process_id] = time.monotonic()
    return ss.CUT_BY_USER


def exit_cause(process: "AgenticProcess") -> tuple[str, bool]:
    """A terminal worker just exited: ``(cause, just_cut)``. *just_cut*: its turn read as cut moments ago, by the
    worker going down and not by its person."""
    just_cut = _recent(_cut_at.pop(str(process.id), None))
    typed = _recent(_key_at.pop(str(process.shell_id), None))
    return (ss.CUT_BY_USER, False) if typed else (ss.CUT_BY_PROCESS, just_cut)

"""Permission prompts open in a terminal right now: ``waiting.permission``.

While a worker asks, its transcript reads as a command that runs. So its own signal says it: a hook (Claude,
OpenCode), its terminal (Codex), or a line of its record (Copilot, the driver's ``open_permission``).
In memory only: a prompt never outlives the worker that shows it, nor that worker this backend.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any, NamedTuple

from flow_sdk.builtin.agentic_process import session_status as ss
from flow_sdk.builtin.agentic_process import transcript_cache, turn_cut
from flow_sdk.builtin.agentic_process.status_predicates import _tail_predates_worker
from flow_sdk.transcript_analyzer.worker_status import WorkerStatus

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process import AgenticProcess

_TURN_OVER = frozenset({WorkerStatus.COMPLETE, WorkerStatus.INTERRUPTED, WorkerStatus.ERROR})


class _Ask(NamedTuple):
    shell_id: str
    worker: datetime | None  # when the worker that asks started
    tool_name: str
    input: dict[str, Any]
    offset: int  # how long the transcript was: what follows was written after it asked
    seen: int  # its length when it last showed no answer: read again only once it grew
    letters: tuple[bytes, ...]  # the worker's own shortcuts for an answer


_open: dict[str, _Ask] = {}  # process id -> the prompt on its screen


def note(process: AgenticProcess, tool_name: str, tool_input: dict[str, Any]) -> None:
    path = process.transcript_path
    offset = path.stat().st_size if path is not None and path.exists() else 0
    _open[str(process.id)] = _Ask(
        shell_id=str(process.shell_id),
        worker=process._worker_started_at(),
        tool_name=tool_name,
        input=tool_input,
        offset=offset,
        seen=offset,
        letters=getattr(process.driver, "pty_permission_letters", ()),
    )


def open_for(process: AgenticProcess) -> dict[str, Any] | None:
    """What this session asks permission for now, or None."""
    if not process.pty_mode or not ss.worker_up(process.status):
        return None
    ask = _open.get(str(process.id))
    if ask is None:
        found = _in_record(process)
    elif ask.worker != process._worker_started_at() or _moved_on(process, ask):
        forget(str(process.id))
        found = None
    else:
        found = {"tool_name": ask.tool_name, "input": ask.input}
    return {"kind": "permission", **found} if found else None


def _in_record(process: AgenticProcess) -> dict[str, Any] | None:
    read = getattr(process.driver, "open_permission", None)
    path = transcript_cache.transcript_path(process) if read and process._may_ask_permission() else None
    if path is None:
        return None
    found = transcript_cache.settled_read(path, "permission", lambda: read(path))
    return found if found and not _tail_predates_worker(process) else None


def _moved_on(process: AgenticProcess, ask: _Ask) -> bool:
    """Answered with no key seen (Claude refuses by itself after two minutes): the call has its result, or the
    turn ended. Another call's result says nothing: it may run beside the one that asks."""
    path = process.transcript_path
    size = path.stat().st_size if path is not None and path.exists() else 0
    if size <= ask.seen:
        return False
    answered = getattr(process.driver, "call_answered", None)
    if answered is not None and answered(path, ask.tool_name, ask.input, ask.offset):
        return True
    if process.driver.tail_status(path) in _TURN_OVER:
        return True
    _open[str(process.id)] = ask._replace(seen=size)
    return False


def answered_by(shell_id: str, data: bytes) -> str | None:
    """The process whose open prompt these keys answer, which is then no longer open."""
    for process_id, ask in _open.items():
        if ask.shell_id == shell_id and (turn_cut.decides(data) or data in ask.letters):
            forget(process_id)
            return process_id
    return None


def forget(process_id: str) -> None:
    _open.pop(process_id, None)

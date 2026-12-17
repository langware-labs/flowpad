"""A local agent deployment's process: a Python file, run in a shell.

A running local deployment IS ``python <file>`` typed into a terminal (a ``Shell``, the same PTY
``flow terminal`` opens) on this machine. The file is plain Python in the code-snippet format — by
default the agent loop itself (``builtin/deployment_loop``: imports hidden, the loop shown) and the
line that runs it, written once next to the instance's other per-deployment state; a deployment's
own ``snippet`` names another. Its stdio is
the terminal, so whoever watches the deployment sees the loop as it works, and can edit the file
and run it again.

**Who is running** is a lock, not a remembered pid: the loop holds ``<id>.lock`` for as long as it
runs and writes its pid into it (``hold``). So a second copy — typed twice, run by hand — sees the
lock and leaves at once; a crashed loop frees it; and asking whether a deployment runs never
mistakes a recycled pid for it. The typed command names the deployment (``python <file> <id>``), so
a loop still importing — before it takes the lock — is found by its command line. The shell stays when the loop ends: its output is the record of
what ran, and ↑ Enter runs it again.
"""

from __future__ import annotations

import asyncio
import os
import shlex
import sys
import time
from contextlib import asynccontextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import IO, NamedTuple, Optional

from flow_sdk.builtin.agentic_process.cli_drivers.cli_serialization import quote_powershell_literal

#: The environment variable that tells the loop which deployment it runs (the shell carries it).
DEPLOYMENT_ENV = "FLOW_DEPLOYMENT_ID"

#: ``provider_labels`` key → the deployment's shell (the terminal its process runs in).
SHELL_LABEL = "flowpad.process.shell"

#: The line each deployment's file ends with: the loop above, run as THIS deployment (its lock, its
#: terminal, started again when its channels change — ``agent_loop.main``).
RUN = """
# %% flowpad:init
from flow_sdk.builtin.agent_loop import main

main("{deployment_id}", loop=answer_every_message)
"""


def stock(deployment_id: str) -> str:
    """A new deployment's file: the stock loop's own source (``deployment_loop``, a snippet), then
    the line that runs it for *deployment_id* — what the app runs by default, as editable code."""
    from flow_sdk.builtin import deployment_loop  # noqa: PLC0415

    return (
        Path(deployment_loop.__file__).read_text(encoding="utf-8").rstrip("\n")
        + "\n"
        + RUN.format(deployment_id=deployment_id)
    )


def _home() -> Path:
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    return Path(get_instance_settings().logs_dir).parent / "deployments"


def file_of(deployment) -> Path:
    """The Python file *deployment* runs: its own ``snippet``, else its stock file (written now if new)."""
    own = str(getattr(deployment, "snippet", "") or "").strip()
    if own:
        return Path(own)
    path = _home() / f"{deployment.id}.py"
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(stock(str(deployment.id)), encoding="utf-8")
    return path


def _lock_path(deployment_id: str) -> Path:
    return _home() / f"{deployment_id}.lock"


# The lock byte sits far past the pid text: Windows locks are mandatory, and a reader of the pid must not trip on it.
_LOCK_OFFSET = 1 << 20


def _try_lock(fh: IO[str]) -> bool:
    """Take an exclusive, non-blocking lock on *fh*; ``False`` when another process holds it."""
    if sys.platform == "win32":
        import msvcrt  # noqa: PLC0415

        fh.seek(_LOCK_OFFSET)
        try:
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        finally:
            fh.seek(0)
        return True
    import fcntl  # noqa: PLC0415

    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _unlock(fh: IO[str]) -> None:
    if sys.platform == "win32":
        import msvcrt  # noqa: PLC0415

        fh.seek(_LOCK_OFFSET)
        try:
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        finally:
            fh.seek(0)
        return
    import fcntl  # noqa: PLC0415

    fcntl.flock(fh, fcntl.LOCK_UN)


def hold(deployment_id: str) -> Optional[IO[str]]:
    """Take *deployment_id*'s lock for this process's lifetime (keep the returned file open), with
    this pid written in it; ``None`` when another process holds it."""
    path = _lock_path(deployment_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(path, "a+", encoding="utf-8")  # noqa: SIM115 — held open on purpose: the lock is the fd
    if not _try_lock(fh):
        fh.close()
        return None
    fh.seek(0)
    fh.truncate()
    fh.write(str(os.getpid()))
    fh.flush()
    return fh


def pid_of(deployment) -> Optional[int]:
    """The pid of the process running *deployment* — the lock's holder, else one started for it and
    not yet holding it — or ``None`` when none runs."""
    path = _lock_path(str(deployment.id))
    if path.is_file():
        with open(path, "a+", encoding="utf-8") as fh:
            if _try_lock(fh):
                _unlock(fh)
            else:
                fh.seek(0)
                text = fh.read().strip()
                if text.isdigit():
                    return int(text)
    return _starting(deployment)


#: A standby nobody ended (whoever asked for it died) is over after this long, so an agent never stays silent.
STANDBY_SECONDS = 1800


def _standby_path(deployment_id: str) -> Path:
    return _home() / f"{deployment_id}.standby"


def enter_standby(deployment_id: str) -> None:
    """Have the deployment answer nobody while its code is changed: its loop ends after the answer it is giving and is
    not started again. Messages wait in their channels, and are answered once the standby ends."""
    path = _standby_path(deployment_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()


def leave_standby(deployment_id: str) -> None:
    _standby_path(deployment_id).unlink(missing_ok=True)


def in_standby(deployment_id: str) -> bool:
    try:
        return time.time() - _standby_path(deployment_id).stat().st_mtime < STANDBY_SECONDS
    except FileNotFoundError:
        return False


class ProcessKey(NamedTuple):
    """A process's last two argv words — ``<file> <deployment id>`` for a deployment's loop."""

    file: str
    deployment_id: str


def _starting(deployment) -> Optional[int]:
    """The process typed for *deployment* (``… <file> <id>``), still importing. Exactly that tail:
    anything else naming the id — a ``grep``, a script driving the deployment — is not it, and taking
    it for the loop left the deployment dead with nobody starting it."""
    active_pass = _table.get()
    table = active_pass.current() if active_pass is not None else None
    return (table if table is not None else _scan()).get(ProcessKey(str(file_of(deployment)), str(deployment.id)))


class _TablePass:
    """One ``process_table()`` snapshot, valid only while its pass is open and only for the task that opened it.
    A task spawned inside the pass inherits ``_table``, so without this it would reuse a pre-start snapshot."""

    __slots__ = ("table", "owner", "active")

    def __init__(self, table: dict[ProcessKey, int], owner: Optional[asyncio.Task]) -> None:
        self.table = table
        self.owner = owner
        self.active = True

    def current(self) -> Optional[dict[ProcessKey, int]]:
        if not self.active:
            return None
        try:
            task = asyncio.current_task()
        except RuntimeError:
            return self.table
        return self.table if task is self.owner else None


# Reading the process list asks the kernel for every process's command line: ~20ms for 750 processes
# on a calm Mac, seconds under swap. Done once per deployment on the loop, a reconcile over 124
# deployments held prod's loop 2.9s every 10s and every terminal froze with it.
_table: ContextVar[Optional[_TablePass]] = ContextVar("deployment_process_table", default=None)


def _scan() -> dict[ProcessKey, int]:
    """Every process's last two argv words → its pid (the first one wins), this process excluded."""
    import psutil  # noqa: PLC0415

    me, table = os.getpid(), {}
    for proc in psutil.process_iter(["pid", "cmdline"]):
        cmdline = proc.info.get("cmdline") or []
        if len(cmdline) >= 2 and proc.info["pid"] != me:
            table.setdefault(ProcessKey(cmdline[-2], cmdline[-1]), proc.info["pid"])
    return table


@asynccontextmanager
async def process_table():
    """One read of the process list, off the loop, for every ``alive``/``pid_of`` inside the block —
    a pass over many deployments. Nested blocks in the same task share the outer read."""
    existing = _table.get()
    if existing is not None and existing.current() is not None:
        yield
        return
    opened = _TablePass(await asyncio.to_thread(_scan), asyncio.current_task())
    token = _table.set(opened)
    try:
        yield
    finally:
        opened.active = False
        _table.reset(token)


def loop_state(deployment) -> tuple[str, str]:
    """The answering loop's health: ``alive`` while it holds its lock, ``starting`` while the process
    typed for it is still importing, else ``failing``. The lock is the truth — no heartbeat involved."""
    path = _lock_path(str(deployment.id))
    if path.is_file():
        with open(path, "a+", encoding="utf-8") as fh:
            if not _try_lock(fh):
                return "alive", ""
            _unlock(fh)
    if in_standby(str(deployment.id)):
        return "starting", "the agent is being upgraded"
    if _starting(deployment) is not None:
        return "starting", "the loop's process is starting"
    return "failing", "no process runs this deployment's loop"


def alive(deployment) -> bool:
    """Whether a process runs *deployment* now."""
    return pid_of(deployment) is not None


def shell_id_of(deployment) -> str:
    return str((getattr(deployment, "provider_labels", None) or {}).get(SHELL_LABEL) or "")


def command_of(deployment) -> str:
    """What is typed into the terminal: this interpreter, on the deployment's file, naming the deployment.
    On Windows the terminal is PowerShell, which runs a quoted path only behind its call operator ``&``
    (as ``flow_command``)."""
    exe, file = sys.executable, str(file_of(deployment))
    if sys.platform == "win32":
        quoted = " ".join(quote_powershell_literal(a) for a in (exe, file))
        return f"& {quoted} {deployment.id}"
    return f"{shlex.quote(exe)} {shlex.quote(file)} {deployment.id}"


async def _shell(deployment):
    """The deployment's terminal (``Shell.belonging_to``) — the one it had, else a new one — with a live PTY."""
    from flow_sdk.builtin.shell import Shell  # noqa: PLC0415

    what = f"deployment:{deployment.id}"
    legacy = await Shell.get_by_id(shell_id_of(deployment)) if shell_id_of(deployment) else None
    if legacy is not None and not legacy.belongs_to and legacy.status != "closed":
        legacy.belongs_to = what  # a row from before terminals named their owner: it keeps serving
        await legacy.save()
    shell = await Shell.belonging_to(
        what,
        name=f"{deployment.name or 'Deployment'} · process",
        workdir=str(file_of(deployment).parent),
        extra_env={DEPLOYMENT_ENV: str(deployment.id)},
    )
    _pin(shell)
    return shell


def _pin(shell) -> None:
    """The loop must outlive its viewers: its terminal is never reaped as an orphan or evicted."""
    from flow_sdk.compute.providers.desktop.pty_session_manager import pty_registry  # noqa: PLC0415

    pty_registry.pin(str(shell.id))


async def start(deployment) -> dict[str, str]:
    """Type the deployment's command into its terminal; the labels that record the terminal. A copy
    that finds the loop already running leaves at once (the lock), so a start is never a twin."""
    shell = await _shell(deployment)
    await shell.write(command_of(deployment))
    # The command is typed, not yet a process: until the shell has forked it, the next reconcile
    # would see nothing running and type it again — into the loop's stdin, to run the moment the loop
    # ends. So this start is over only once the process exists (or plainly never came up).
    # A pass's process table predates this process: read the live list instead.
    token = _table.set(None)
    try:
        for _ in range(100):
            if await asyncio.to_thread(pid_of, deployment) is not None:
                break
            await asyncio.sleep(0.05)
    finally:
        _table.reset(token)
    return {SHELL_LABEL: str(shell.id)}


def stop(deployment) -> bool:
    """Stop the process running *deployment* and everything under it (the terminal stays, showing
    how it ended); whether nothing of it is left running."""
    import psutil  # noqa: PLC0415

    from flow_sdk.instances.procs import terminate_tree  # noqa: PLC0415

    pid = pid_of(deployment)
    if pid is None:
        return True
    try:
        proc = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return True
    _killed, survivors, refused = terminate_tree([proc])
    # A refused (guard-protected) process is still running — not a successful stop.
    return not survivors and not refused


async def close_shell(deployment) -> None:
    """End the deployment's terminal (a deleted deployment has nothing left to show)."""
    from flow_sdk.builtin.shell import Shell  # noqa: PLC0415

    shell = await Shell.find_belonging_to(f"deployment:{deployment.id}")
    if shell is None and shell_id_of(deployment):
        shell = await Shell.get_by_id(shell_id_of(deployment))  # a row from before terminals named their owner
    if shell is not None:
        await shell.close()


__all__ = [
    "DEPLOYMENT_ENV",
    "SHELL_LABEL",
    "alive",
    "close_shell",
    "command_of",
    "file_of",
    "hold",
    "pid_of",
    "process_table",
    "shell_id_of",
    "start",
    "stop",
]

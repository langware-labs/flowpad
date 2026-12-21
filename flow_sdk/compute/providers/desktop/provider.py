"""Local machine compute provider for executing code locally.

Ported from FlowPad: flowpad/hub/core/faas/compute/providers/local_compute_provider.py
Import rewrites applied per MIGRATION_INSTRUCTIONS.md Section 5.
"""

import asyncio
import logging
import os
import platform
import re
import shutil
import sys
import tempfile
import threading
import time
import uuid
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any, AsyncIterator, Callable, Literal

if TYPE_CHECKING:
    from flow_sdk.builtin.faas.pty_session import Pty as PtySession

import anyio
import psutil

from flow_sdk import toplog
from flow_sdk.config import PLATFORM_DARWIN, PLATFORM_WIN32
from flow_sdk.flowpad_types import CLICommand, ExecutionEnvironmentStatus, RuntimeEnvironment, SendFileEntry
from flow_sdk.flowpad_types.machine_status import ComputeNodeInfo
from flow_sdk.flowpad_types.runtime_environment import ComputeNodeSize

from ..compute_provider import (
    ComputeProvider,
    ListDirItem,
    get_remote_paths_and_data_for_files,
)
from ..env_prefix import command_environment

logger = logging.getLogger(__name__)


def _pty_return_code(pty_process: Any) -> int | None:
    """Normalize PTY exit status, preserving signal termination as negative."""
    exit_status = getattr(pty_process, "exitstatus", None)
    if isinstance(exit_status, int):
        return exit_status
    signal_status = getattr(pty_process, "signalstatus", None)
    if isinstance(signal_status, int):
        return -signal_status
    return None


_INHERITED_NO_COLOR_ENV_VARS = (
    "NO_COLOR",
    "NODE_DISABLE_COLORS",
    # Set by Codex automation sessions; interactive Flowpad PTYs should not
    # inherit the parent automation contract.
    "CODEX_CI",
)

# The terminal the SERVER was launched from. A Flowpad PTY is its own xterm, not
# that app: inherited, ``TERM_PROGRAM=Apple_Terminal`` makes zsh load Apple's
# session save, whose exit chatter ("Saving session...") then lands in output.
_INHERITED_HOST_TERMINAL_ENV_VARS = ("TERM_PROGRAM", "TERM_PROGRAM_VERSION", "TERM_SESSION_ID")

_FALSEY_COLOR_ENV_VARS = (
    "CLICOLOR",
    "CLICOLOR_FORCE",
    "FORCE_COLOR",
)

_FALSEY_ENV_VALUES = {"0", "false", "no", "off"}

# Claude Code stamps every subprocess it spawns with session/IDE markers so the
# nested invocation does not persist its own session. The legacy marker was a
# bare ``CLAUDECODE``; modern Claude Code (2.x) uses underscored ``CLAUDE_CODE_*``
# vars (CLAUDE_CODE_CHILD_SESSION, CLAUDE_CODE_SESSION_ID, CLAUDE_CODE_SSE_PORT…)
# plus ``ENABLE_IDE_INTEGRATION``. When the Flowpad server is itself started from
# inside a Claude Code session these leak through and make the PTY's ``claude``
# run as a *child* of the parent session — critically, ``CLAUDE_CODE_CHILD_SESSION``
# makes interactive ``claude`` skip writing its ``~/.claude/projects/<cwd>/<id>.jsonl``
# transcript, so Flowpad's transcript-derived ``worker_status`` is stuck at
# INITIALIZING forever (Fork / Open-Transcript never enable). Scrub the whole
# family so each PTY worker is a clean top-level session — through
# ``claude_env.without_inherited_claude_session``, the one strip the headless spawns share.


def _build_interactive_pty_env(
    session_id: str,
    extra_env: dict[str, str] | None = None,
) -> dict[str, str]:
    """Build the environment for a visible, interactive PTY child process.

    The server may itself be launched from automation with color-suppressing
    variables (for example NO_COLOR or CODEX_CI). A Flowpad PTY is an
    interactive xterm, so inherited automation markers must not leak into
    Claude/Codex/plain shells by default. Explicit per-worker env still wins
    through ``extra_env``.
    """
    from flow_sdk.claude_env import without_inherited_claude_session  # noqa: PLC0415

    env = without_inherited_claude_session(os.environ)

    for key in (*_INHERITED_NO_COLOR_ENV_VARS, *_INHERITED_HOST_TERMINAL_ENV_VARS):
        env.pop(key, None)

    for key in _FALSEY_COLOR_ENV_VARS:
        if env.get(key, "").strip().lower() in _FALSEY_ENV_VALUES:
            env.pop(key, None)

    env["TERM"] = "xterm-256color"
    if not env.get("COLORTERM"):
        env["COLORTERM"] = "truecolor"
    env["FLOWPAD_PTY_SESSION_ID"] = session_id

    # Fallback Python for the in-app terminal: when the machine has no real
    # `python` on PATH, resolve it to THIS backend's venv (the uv-managed
    # interpreter). An installed Python is left in charge. On Windows the Store
    # "App Execution Alias" stub (…\Microsoft\WindowsApps\python.exe, which just
    # opens the Microsoft Store) does not count as installed and is sorted last.
    fallback = _python_fallback_path(env.get("PATH"))
    if fallback is not None:
        env["PATH"] = fallback

    if extra_env:
        env.update(extra_env)
    return env


def _is_store_alias_dir(entry: str) -> bool:
    """Windows "App Execution Alias" dir — its python.exe opens the Microsoft Store."""
    return sys.platform == "win32" and bool(re.search(r"[\\/]Microsoft[\\/]WindowsApps[\\/]?$", entry, re.I))


def _python_fallback_path(existing_path: str | None) -> str | None:
    """``existing_path`` with this venv's bin dir added as the Python FALLBACK.

    Returns None (leave PATH alone) when we are not running from the flowpad
    tool venv (no ``flow`` next to ``sys.executable``) or when a real
    ``python``/``python3`` already resolves on ``existing_path``. Otherwise the
    venv dir is placed after every real entry and before any Windows Store
    alias dirs, so an installed Python keeps winning, ours fills the gap, and
    the Store stub never does. Idempotent.
    """
    bin_dir = Path(sys.executable).parent
    exe = "flow.exe" if sys.platform == "win32" else "flow"
    if not (bin_dir / exe).exists():
        return None
    entries = [e for e in (existing_path or "").split(os.pathsep) if e]
    if str(bin_dir) in entries:
        return existing_path
    for name in ("python", "python3"):
        found = shutil.which(name, path=existing_path)
        if found and not _is_store_alias_dir(str(Path(found).parent)):
            return existing_path  # a real Python is installed — leave it in charge
    real = [e for e in entries if not _is_store_alias_dir(e)]
    store = [e for e in entries if _is_store_alias_dir(e)]
    return os.pathsep.join([*real, str(bin_dir), *store])


#: Defines `python3` for the interactive PTY session it opens — ONLY when it
#: does not already resolve. A stock Windows ships `python3` as the Store
#: alias stub (opens the Store, never runs code) even with a real Python
#: installed as `python`/`py`; every terminal this app opens goes through
#: `get_or_create_pty_session`, which is the one place that reaches all of
#: them.
#:
#: A real FILE on PATH, not a shell alias — proven the hard way (on a real
#: Windows 11 box) to be the only form that actually works here:
#:
#: * A PowerShell `Set-Alias` only resolves bare commands typed at THAT
#:   session's own prompt. It does nothing for a child process the session
#:   spawns (`npm run build` calling `python3` internally sees no alias at
#:   all) — an alias does not cross a process boundary; a PATH entry does.
#: * `cmd.exe`'s equivalent, a `doskey` macro, is worse: it expands ONLY for
#:   interactively typed input, never for a batch file — confirmed live: the
#:   exact `doskey python3=python $*` sequence, run then used inside one
#:   `.cmd` file, left `python3` "not recognized". A shim file has no such
#:   distinction; `/k <command>` vs. typing has never mattered to it.
#:
#: `_python3_shim_dir` builds this dir once and reuses it; the win32 spawn
#: path prepends it to `env["PATH"]` — nothing shell-specific left to inject.
_PYTHON3_SHIM_DIRNAME = "flowpad-python3-shim"


def _python3_shim_dir(
    path: str | None,
    *,
    platform: str = "",
    which: Callable[..., str | None] = shutil.which,
) -> str | None:
    """A directory holding a `python3.cmd` shim, or ``None`` when there is
    nothing to do — `python3` already resolves on *path*, or nothing does.

    *path* is the PTY's own spawn PATH, not this process's: resolve against
    what the child will actually see, the same rule `find_command` follows.
    Idempotent — the file is written once and reused by every later session.

    *platform* and *which* are injected seams, not knobs for production —
    the defaults ARE production. `shutil.which`'s own win32 branch calls into
    `_winapi`, a Windows-only extension module that is absent everywhere
    else, so a test proving this off Windows must inject both rather than
    monkeypatch `sys.platform` and crash on that exact line.
    """
    if (platform or sys.platform) != PLATFORM_WIN32:
        return None
    if which("python3", path=path):
        return None
    real_python = which("python", path=path)
    if real_python is None:
        return None
    shim_dir = Path(tempfile.gettempdir()) / _PYTHON3_SHIM_DIRNAME
    shim = shim_dir / "python3.cmd"
    try:
        shim_dir.mkdir(exist_ok=True)
        if not shim.exists():
            # `%*` forwards every argument verbatim; `@` suppresses cmd.exe's
            # own command-echo, so this shim is silent like the real thing.
            shim.write_text("@python %*\r\n")
    except OSError:
        return None  # a read-only or missing temp dir: no shim, no crash
    return str(shim_dir)


def find_command(command: str, path: str | None = None) -> str | None:
    """Cross-platform executable lookup for PTY spawns — ``None`` = not found.

    ``shutil.which`` handles absolute paths, PATH search, and Windows PATHEXT
    (.exe/.cmd/.bat) uniformly. ``path`` lets callers resolve against the
    PATH the child will actually see (the spawn env's, not the server's).
    Every PTY spawn checks its argv[0] through this so a missing binary
    fails fast with a clear "Command not found: 'x'" instead of a deep
    ptyprocess/winpty traceback (or an instantly-dead PTY).
    """
    return shutil.which(command, path=path)


# Cross-platform PTY support
PTY_AVAILABLE = False
PtyProcess = None
_pty_import_error = None

if sys.platform == PLATFORM_WIN32:
    # Windows: use winpty (pywinpty package provides winpty module)
    try:
        from winpty import PtyProcess  # type: ignore[assignment]

        PTY_AVAILABLE = True
    except ImportError as e:
        PTY_AVAILABLE = False
        PtyProcess = None
        _pty_import_error = f"winpty: {e}"
else:
    # Unix-like: use ptyprocess
    try:
        from ptyprocess import PtyProcess  # type: ignore[assignment]

        PTY_AVAILABLE = True
    except ImportError as e:
        PTY_AVAILABLE = False
        PtyProcess = None
        _pty_import_error = f"ptyprocess: {e}"

_ORIG_PTY_PROCESS = PtyProcess


def _load_libc_close_range():
    """Return ``libc.close_range(first, last, flags)`` on Linux 5.9+, else None.

    ``ptyprocess.PtyProcess.spawn`` calls ``os.closerange(3, RLIMIT_NOFILE)`` in
    the forked child, issuing up to 65,533 individual ``close()`` syscalls per
    spawn (50-170 ms under CPU load). ``close_range(2)`` closes the whole range
    in a single kernel syscall.
    """
    if sys.platform != "linux":
        return None
    try:
        import ctypes  # noqa: PLC0415

        libc = ctypes.CDLL(None, use_errno=True)
        fn = getattr(libc, "close_range", None)
        if fn is None:
            return None
        fn.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_uint]
        fn.restype = ctypes.c_int
        return fn
    except Exception:
        return None


_LIBC_CLOSE_RANGE = _load_libc_close_range()

_VFORK_PTY_WRAPPERS_UNSET = object()
_VFORK_PTY_WRAPPERS: tuple[str, str] | None | object = _VFORK_PTY_WRAPPERS_UNSET
_VFORK_PTY_PROBE_LOCK = threading.Lock()


def _probe_vfork_pty_wrappers() -> tuple[str, str] | None:
    """Return ``(env_bin, setsid_bin)`` on Linux when ``env --default-signal`` and
    ``setsid -c`` work on a PTY slave, else ``None``.

    Using ``subprocess.Popen([env, "--default-signal=INT,QUIT", setsid, "-c", "--", ...])``
    on Linux uses ``vfork(2)`` + ``close_range(2)`` inside Python's C ``_posixsubprocess``
    helper instead of ``pty.fork()``, avoiding both the parent's ~300 MB page-table copy
    and Python-side COW page faults (0.9 ms vs 25-90 ms under 20 live PTYs).
    """
    global _VFORK_PTY_WRAPPERS
    cached = _VFORK_PTY_WRAPPERS
    if cached is not _VFORK_PTY_WRAPPERS_UNSET:
        return cached  # type: ignore[return-value]
    with _VFORK_PTY_PROBE_LOCK:
        if _VFORK_PTY_WRAPPERS is not _VFORK_PTY_WRAPPERS_UNSET:
            return _VFORK_PTY_WRAPPERS  # type: ignore[return-value]
        result: tuple[str, str] | None = None
        if sys.platform == "linux":
            env_bin = shutil.which("env")
            setsid_bin = shutil.which("setsid")
            true_bin = shutil.which("true")
            if env_bin and setsid_bin and true_bin:
                import pty  # noqa: PLC0415
                import subprocess  # noqa: PLC0415

                master_fd = slave_fd = -1
                try:
                    master_fd, slave_fd = pty.openpty()
                    probe = subprocess.Popen(
                        [env_bin, "--default-signal=INT,QUIT", setsid_bin, "-c", "--", true_bin],
                        stdin=slave_fd,
                        stdout=slave_fd,
                        stderr=slave_fd,
                        close_fds=True,
                    )
                    os.close(slave_fd)
                    slave_fd = -1
                    if probe.wait() == 0:
                        result = (env_bin, setsid_bin)
                except Exception:
                    result = None
                finally:
                    if slave_fd >= 0:
                        try:
                            os.close(slave_fd)
                        except OSError:
                            pass
                    if master_fd >= 0:
                        try:
                            os.close(master_fd)
                        except OSError:
                            pass
        _VFORK_PTY_WRAPPERS = result
        return result


def _spawn_posix_pty_vfork(
    command: str,
    argv: list[str],
    *,
    cwd: str | None,
    env: dict[str, str] | None,
    reset_terminal_signals: bool,
    dimensions: tuple[int, int],
    wrappers: tuple[str, str],
) -> Any:
    """Spawn a POSIX PTY child via ``pty.openpty`` + ``subprocess.Popen`` (Linux ``vfork``)."""
    import errno  # noqa: PLC0415
    import pty  # noqa: PLC0415
    import subprocess  # noqa: PLC0415

    from ptyprocess.ptyprocess import _setwinsize  # noqa: PLC0415

    env_bin, setsid_bin = wrappers
    if reset_terminal_signals:
        spawn_argv = [env_bin, "--default-signal=INT,QUIT", setsid_bin, "-c", "--", command, *argv[1:]]
    else:
        spawn_argv = [setsid_bin, "-c", "--", command, *argv[1:]]

    master_fd, slave_fd = pty.openpty()
    try:
        try:
            _setwinsize(master_fd, *dimensions)
        except OSError as err:
            if err.errno not in (errno.EINVAL, errno.ENOTTY, errno.ENXIO):
                raise
        proc = subprocess.Popen(
            spawn_argv,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            cwd=cwd,
            env=env,
            close_fds=True,
        )
    except Exception:
        try:
            os.close(slave_fd)
        except OSError:
            pass
        try:
            os.close(master_fd)
        except OSError:
            pass
        raise
    os.close(slave_fd)

    # Transfer PID and master FD ownership exclusively to PtyProcess so Popen.__del__
    # neither emits a ResourceWarning nor races PtyProcess.waitpid().
    pid = proc.pid
    proc._child_created = False

    inst = PtyProcess(pid, master_fd)
    inst.argv = argv
    if env is not None:
        inst.env = env
    if cwd is not None:
        inst.launch_dir = cwd
    return inst


def _spawn_posix_pty_fast(
    argv: list[str],
    *,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
    preexec_fn: Callable[[], None] | None = None,
    dimensions: tuple[int, int] = (24, 80),
) -> Any:
    """Drop-in replacement for ``PtyProcess.spawn`` using Linux ``vfork`` / ``close_range(2)``."""
    import builtins  # noqa: PLC0415
    import errno  # noqa: PLC0415
    import pty  # noqa: PLC0415
    import resource  # noqa: PLC0415

    from ptyprocess.ptyprocess import _setwinsize, which  # noqa: PLC0415

    if not isinstance(argv, (list, tuple)):
        raise TypeError("Expected a list or tuple for argv, got %r" % argv)
    argv = list(argv)
    command_with_path = which(argv[0])
    if command_with_path is None:
        raise FileNotFoundError("The command was not found or was not executable: %s." % argv[0])
    command = command_with_path
    argv[0] = command

    if preexec_fn in (None, _default_terminal_signals):
        wrappers = _probe_vfork_pty_wrappers()
        if wrappers is not None:
            return _spawn_posix_pty_vfork(
                command,
                argv,
                cwd=cwd,
                env=env,
                reset_terminal_signals=(preexec_fn is _default_terminal_signals),
                dimensions=dimensions,
                wrappers=wrappers,
            )

    max_fd = min(1048576, resource.getrlimit(resource.RLIMIT_NOFILE)[0])
    exec_err_pipe_read, exec_err_pipe_write = os.pipe()
    pid, fd = pty.fork()

    if pid == 0:
        try:
            _setwinsize(0, *dimensions)
        except OSError as err:
            if err.errno not in (errno.EINVAL, errno.ENOTTY):
                raise

        os.close(exec_err_pipe_read)
        fcntl.fcntl(exec_err_pipe_write, fcntl.F_SETFD, fcntl.FD_CLOEXEC)

        closed_fast = False
        if _LIBC_CLOSE_RANGE is not None:
            ok = True
            if exec_err_pipe_write > 3:
                ok = _LIBC_CLOSE_RANGE(3, exec_err_pipe_write - 1, 0) == 0
            if ok:
                ok = _LIBC_CLOSE_RANGE(exec_err_pipe_write + 1, 0xFFFFFFFF, 0) == 0
            closed_fast = ok
        if not closed_fast:
            if exec_err_pipe_write > 3:
                os.closerange(3, exec_err_pipe_write)
            os.closerange(exec_err_pipe_write + 1, max_fd)

        try:
            if cwd is not None:
                os.chdir(cwd)
            if preexec_fn is not None:
                preexec_fn()
            if env is None:
                os.execv(command, argv)
            else:
                os.execvpe(command, argv, env)
        except OSError as err:
            tosend = f"OSError:{err.errno}:{err}".encode("utf-8")
            os.write(exec_err_pipe_write, tosend)
            os.close(exec_err_pipe_write)
            os._exit(os.EX_OSERR)
        except Exception as err:
            tosend = f"{type(err).__name__}:0:{err}".encode("utf-8")
            os.write(exec_err_pipe_write, tosend)
            os.close(exec_err_pipe_write)
            os._exit(1)

    inst = PtyProcess(pid, fd)
    inst.argv = argv
    if env is not None:
        inst.env = env
    if cwd is not None:
        inst.launch_dir = cwd

    os.close(exec_err_pipe_write)
    exec_err_data = os.read(exec_err_pipe_read, 4096)
    os.close(exec_err_pipe_read)

    if exec_err_data:
        try:
            errclass, errno_s, errmsg = exec_err_data.split(b":", 2)
            exctype = getattr(builtins, errclass.decode("ascii"), Exception)
            exception = exctype(errmsg.decode("utf-8", "replace"))
            if exctype is OSError:
                exception.errno = int(errno_s)
        except Exception:
            raise Exception(f"Subprocess failed, got bad error data: {exec_err_data!r}")
        raise exception

    try:
        inst.setwinsize(*dimensions)
    except OSError as err:
        if err.errno not in (errno.EINVAL, errno.ENOTTY, errno.ENXIO):
            raise

    return inst


def _default_terminal_signals() -> None:
    """Run in a PTY's child before it execs: Ctrl-C and Ctrl-\\ act on what the terminal runs.

    A backend started detached (``nohup``, a shell's ``&``) has both ignored, an ignored signal
    survives ``exec``, and bash cannot give it back to a command it starts -- so Ctrl-C in such a
    backend's terminal stopped nothing."""
    import signal  # noqa: PLC0415

    signal.signal(signal.SIGINT, signal.SIG_DFL)
    signal.signal(signal.SIGQUIT, signal.SIG_DFL)


#: ``PtyProcess.spawn`` keywords for the above; winpty has no such hook (and no such inheritance).
_TERMINAL_SIGNALS: dict[str, Any] = (
    {} if sys.platform == PLATFORM_WIN32 else {"preexec_fn": _default_terminal_signals}
)

# Unix-only imports (for fallback process management)
if sys.platform != PLATFORM_WIN32:
    import fcntl
    import termios
else:
    fcntl = None
    termios = None


def _ps_single_quote(value: str) -> str:
    """Quote a string as a PowerShell single-quoted literal.

    Single-quoted PowerShell strings are fully literal — no variable expansion,
    no escape sequences — so the only character needing escaping is the single
    quote itself, which is doubled. This makes any path safe to embed in a
    script regardless of its contents: quotes, ``$``, backticks, or non-ASCII
    (e.g. Hebrew) characters can neither break out of the literal nor inject
    code.
    """
    return "'" + value.replace("'", "''") + "'"


def get_shell_rc_file() -> str:
    """
    Detect the current shell and return the appropriate rc file path.

    Returns:
        Path to the shell's rc file (e.g., ~/.zshrc, ~/.bashrc)
    """
    shell = os.environ.get("SHELL", "")
    if "zsh" in shell:
        return "~/.zshrc"
    elif "fish" in shell:
        return "~/.config/fish/config.fish"
    else:
        return "~/.bashrc"



def default_terminal_shell() -> str:
    """The shell a terminal (a bare PTY) runs: PowerShell, else cmd.exe, on Windows; the user's
    ``$SHELL`` elsewhere, else zsh on macOS and bash (or sh) on Linux. ONE answer — the spawn uses it,
    and so does whatever types into the terminal and must speak its grammar (``Shell.sentinel_command``)."""
    if sys.platform == PLATFORM_WIN32:
        # Windows: prefer PowerShell, fallback to cmd.exe
        shell_cmd = None

        # Try to find PowerShell using PATH (works regardless of install location)
        for pwsh_name in ["pwsh", "powershell"]:
            found_pwsh = shutil.which(pwsh_name)
            if found_pwsh:
                shell_cmd = found_pwsh
                break

        # If PowerShell not found in PATH, try common locations
        if shell_cmd is None:
            system_root = os.environ.get("SystemRoot") or os.environ.get("WINDIR", "C:\\Windows")
            program_files = os.environ.get("ProgramFiles", "C:\\Program Files")

            pwsh_paths = [
                os.path.join(program_files, "PowerShell", "7", "pwsh.exe"),
                os.path.join(system_root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe"),
            ]
            for path in pwsh_paths:
                if os.path.exists(path):
                    shell_cmd = path
                    break

        # Fallback to cmd.exe
        if shell_cmd is None:
            shell_cmd = os.environ.get("COMSPEC")
            if not shell_cmd:
                system_root = os.environ.get("SystemRoot") or os.environ.get("WINDIR", "C:\\Windows")
                shell_cmd = os.path.join(system_root, "System32", "cmd.exe")
    else:
        # Unix-like: use user's default shell
        user_shell = os.environ.get("SHELL", "")
        if user_shell and os.path.exists(user_shell):
            shell_cmd = user_shell
        elif sys.platform == "darwin":
            # macOS defaults to zsh
            shell_cmd = "/bin/zsh"
        else:
            # Linux/Unix - try bash, fallback to sh
            shell_cmd = "/bin/bash" if os.path.exists("/bin/bash") else "/bin/sh"
    return shell_cmd


def get_set_env_cmd(name: str, value: str | None) -> str:
    """
    Generate a command to set or remove an environment variable persistently.

    Supports:
    - Windows: Uses PowerShell [Environment]::SetEnvironmentVariable
    - Unix-like systems (macOS, Linux): Always uses ~/.bashrc for consistency with E2B provider

    Note: We always use ~/.bashrc (not shell-specific rc files) to ensure consistent behavior
    across different shells and match the E2B provider's behavior for test compatibility.

    Args:
        name: The environment variable name
        value: The value to set, or None to remove the variable

    Returns:
        Shell command string to execute
    """
    if sys.platform == PLATFORM_WIN32:
        if value is None:
            return f"powershell -Command \"[Environment]::SetEnvironmentVariable('{name}', $null, 'User')\""
        else:
            escaped_value = value.replace("'", "''")
            return f"powershell -Command \"[Environment]::SetEnvironmentVariable('{name}', '{escaped_value}', 'User')\""

    # Unix-like systems (macOS, Linux) - always use ~/.bashrc for consistency
    rc_file = "~/.bashrc"

    # Bash/Zsh syntax (export VAR=value)
    if value is None:
        return f"touch {rc_file}; sed -i '' '/^export {name}=/d' {rc_file} 2>/dev/null || sed -i '/^export {name}=/d' {rc_file}"
    else:
        escaped_value = value.replace("'", "'\\''")
        return (
            f"touch {rc_file}; sed -i '' '/^export {name}=/d' {rc_file} 2>/dev/null || sed -i '/^export {name}=/d' {rc_file}; "
            f"echo \"export {name}='{escaped_value}'\" >> {rc_file}"
        )


async def _terminate_pty(process: Any) -> None:
    """Force-terminate a live PTY in a thread: terminate(force=True) sleeps between HUP/INT/KILL (~0.4s)."""

    def _terminate() -> None:
        if process.isalive():
            process.terminate(force=True)

    await asyncio.to_thread(_terminate)


class LocalComputeProvider(ComputeProvider):
    def __init__(self):
        super().__init__()
        self._node_dirs: dict[str, str] = {}
        self._commands_tasks: dict[str, list[asyncio.Task]] = {}
        self._stream_tasks: dict[str, list[asyncio.Task]] = {}  # Track stdout/stderr read tasks per node
        self._pty_processes: dict[tuple[str, str], dict[str, Any]] = {}  # (provider_node_id, session_id) -> pty info
        self._node_status: dict[str, ExecutionEnvironmentStatus] = {}

    @property
    def _default_working_dir(self) -> str:
        """Get default working directory, using the instance value."""
        return self.default_working_dir

    def get_temp_folder(self) -> str:
        """Get the system temp folder for local compute."""
        return tempfile.gettempdir()

    def get_home_path(self) -> str:
        """Get the sandbox home path for local compute."""
        return self._default_working_dir

    def get_node_info(self, size: ComputeNodeSize | str = None) -> ComputeNodeInfo:
        """Get actual machine specs for local provider (ignores size parameter)."""
        os_type = platform.system()
        if os_type == "Darwin":
            os_type = "macOS"

        cpu_count = psutil.cpu_count(logical=True) or 1
        memory_gb = round(psutil.virtual_memory().total / (1024**3), 2)

        return ComputeNodeInfo(
            size="local",  # Indicate this is local provider
            cpu_count=cpu_count,
            memory_gb=memory_gb,
            os_type=os_type,
        )

    async def create_node(
        self, name: str, runtime: RuntimeEnvironment, size: ComputeNodeSize = ComputeNodeSize.SMALL
    ) -> str:
        """Create a new local compute node (size parameter is ignored)."""
        node_id = f"local_{uuid.uuid4().hex[:8]}"
        node_dir = self._default_working_dir
        if not node_dir or node_dir == ".":
            node_dir = tempfile.mkdtemp(prefix=f"compute_node_{name}_")
        os.makedirs(node_dir, exist_ok=True)
        self._node_dirs[node_id] = node_dir
        self._node_status[node_id] = ExecutionEnvironmentStatus.NEW
        self.default_working_dir = node_dir
        logger.info(f"Creating new local compute node: {name}, working directory: {node_dir}")
        return node_id

    async def startup(self, provider_node_id: str, config: dict | None = None) -> bool:
        """Start the local compute node."""
        if provider_node_id not in self._node_status:
            self._node_status[provider_node_id] = ExecutionEnvironmentStatus.READY
        else:
            self._node_status[provider_node_id] = ExecutionEnvironmentStatus.READY
        return True

    async def shutdown(self, provider_node_id: str):
        """Shutdown the local compute node and cancel all associated tasks."""
        # Close PTY sessions
        keys_to_remove = [key for key in self._pty_processes.keys() if key[0] == provider_node_id]
        for key in keys_to_remove:
            await self.close_pty_session(provider_node_id, key[1])

        # Cancel all stream reading tasks for the node
        if provider_node_id in self._stream_tasks:
            for task in self._stream_tasks[provider_node_id]:
                if not task.done():
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass  # Expected when cancelling
                    except Exception as e:
                        logger.error(f"Error waiting for stream task cancellation: {str(e)}")
            del self._stream_tasks[provider_node_id]

        # Cancel all command tasks for the node
        if provider_node_id in self._commands_tasks:
            for task in self._commands_tasks[provider_node_id]:
                if not task.done():
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass  # Expected when cancelling
                    except Exception as e:
                        logger.error(f"Error waiting for command task cancellation: {str(e)}")
            del self._commands_tasks[provider_node_id]

        # Clean up node dir tracking (don't delete working dir for local provider)
        if provider_node_id in self._node_dirs:
            del self._node_dirs[provider_node_id]

        if provider_node_id in self._node_status:
            del self._node_status[provider_node_id]

    async def pause(self, provider_node_id: str, immediate: bool = False):
        """Pause the local compute node (no-op for local provider)."""
        return True

    async def pause_all(self):
        """Pause all local compute nodes."""
        pass

    async def resume(self, provider_node_id: str):
        """Resume the local compute node."""
        pass

    async def get_node_status(self, provider_node_id: str) -> ExecutionEnvironmentStatus:
        """Get the status of the local compute node."""
        return self._node_status.get(provider_node_id, ExecutionEnvironmentStatus.READY)

    async def set_node_status(self, provider_node_id: str, status: ExecutionEnvironmentStatus):
        """Set the status of the local compute node."""
        self._node_status[provider_node_id] = status

    def get_host(self, provider_node_id: str, port: int) -> str:
        """Get the host address to connect to the local compute node."""
        return f"http://localhost:{port}"

    async def exists(self, provider_node_id: str, remote_paths: str | list[str]) -> bool:
        """Check if a file exists on the local compute node."""
        if isinstance(remote_paths, str):
            remote_paths = [remote_paths]
        return all(await asyncio.gather(*(anyio.Path(path).exists() for path in remote_paths)))

    async def write_files(
        self,
        provider_node_id: str,
        remote_path_or_files: str | list[SendFileEntry],
        data_or_local_path: str | bytes | BytesIO | None = None,
    ) -> list[str]:
        """Write files to the local compute node."""
        remote_paths, remote_data = get_remote_paths_and_data_for_files(remote_path_or_files, data_or_local_path)
        for path, data in zip(remote_paths, remote_data):
            await anyio.Path(path).parent.mkdir(parents=True, exist_ok=True)
            async with await anyio.open_file(path, "wb") as f:
                await f.write(data)
        return remote_paths

    async def read_files(
        self,
        provider_node_id: str,
        remote_paths: str | list[str],
        file_format: Literal["text", "stream"] = "text",
    ) -> dict[str, str] | dict[str, AsyncIterator[bytes]]:
        """Read files from the local compute node."""
        if isinstance(remote_paths, str):
            remote_paths = [remote_paths]

        if file_format == "text":
            result = {}
            for path in remote_paths:
                try:
                    async with await anyio.open_file(path, "r") as f:
                        result[path] = await f.read()
                except Exception as e:
                    result[path] = f"Error reading file: {str(e)}"
            return result
        else:

            async def iter_file_content(file_path: str):
                try:
                    async with await anyio.open_file(file_path, "rb") as f:
                        content = await f.read()
                    for i in range(0, len(content), 8192):
                        yield content[i : i + 8192]
                except Exception as e:
                    yield f"Error reading file: {str(e)}".encode()

            return {path: iter_file_content(path) for path in remote_paths}

    async def list_dir(self, provider_node_id: str, remote_paths: str | list[str]):
        """List the contents of a directory on the local compute node."""

        async def list_dir_item(remote_path: str):
            paths = [path async for path in anyio.Path(remote_path).iterdir()]
            is_dirs = await asyncio.gather(*(path.is_dir() for path in paths))
            return [
                ListDirItem(name=path.name, remote_path=str(path), is_dir=is_dir)
                for path, is_dir in zip(paths, is_dirs)
            ]

        if isinstance(remote_paths, str):
            remote_paths = [remote_paths]

        items = await asyncio.gather(*(list_dir_item(path) for path in remote_paths))
        return {path: items[i] for i, path in enumerate(remote_paths)}

    async def delete_files(self, provider_node_id: str, remote_paths: str | list[str]) -> None:
        """Delete files from the local compute node."""
        if isinstance(remote_paths, str):
            remote_paths = [remote_paths]

        async def delete_path(path: anyio.Path):
            if await path.is_dir():
                shutil.rmtree(str(path))
            else:
                await path.unlink(missing_ok=True)

        await asyncio.gather(*(delete_path(anyio.Path(path)) for path in remote_paths))

    async def create_folders(self, provider_node_id: str, remote_paths: str | list[str]) -> None:
        """Create folders on the local compute node."""
        if isinstance(remote_paths, str):
            remote_paths = [remote_paths]
        await asyncio.gather(*(anyio.Path(path).mkdir(parents=True, exist_ok=True) for path in remote_paths))

    async def set_env(self, provider_node_id: str, name: str, value: str | None) -> None:
        """Set or remove an environment variable on the local compute node.

        Uses get_set_env_cmd() to generate the appropriate command for the platform.

        Args:
            provider_node_id: The ID of the compute node
            name: The environment variable name
            value: The value to set, or None to remove the variable
        """
        cmd = get_set_env_cmd(name, value)
        result = await self.run_command(provider_node_id, cmd, background=False)
        if result.exit_code != 0:
            logger.warning(
                f"set_env command returned non-zero exit code: {result.exit_code}, stderr: {result.all_stderr}"
            )

    async def get_machine_status(self, provider_node_id: str) -> dict:
        """Get machine status (CPU, memory, processes, network).

        Args:
            provider_node_id: Provider-specific node ID

        Returns:
            Dict with machine status information
        """
        try:
            result = {
                "processes": [],
                "network": [],
                "cpu_percent": 0.0,
                "memory_percent": 0.0,
                "memory_total_gb": 0.0,
                "memory_available_gb": 0.0,
            }

            result["cpu_percent"] = psutil.cpu_percent(interval=0.1)
            mem = psutil.virtual_memory()
            result["memory_percent"] = mem.percent
            result["memory_total_gb"] = round(mem.total / (1024**3), 2)
            result["memory_available_gb"] = round(mem.available / (1024**3), 2)

            processes = []
            for proc in psutil.process_iter(["pid", "name", "memory_info", "exe", "status"]):
                try:
                    cpu_percent = proc.cpu_percent()
                    info = proc.info
                    processes.append(
                        {
                            "pid": info["pid"],
                            "name": info["name"] or "unknown",
                            "cpu_percent": cpu_percent,
                            "memory_mb": round((info["memory_info"].rss if info["memory_info"] else 0) / (1024**2), 2),
                            "path": info["exe"] or "",
                            "status": info["status"] or "unknown",
                        }
                    )
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    pass

            processes.sort(key=lambda x: x["cpu_percent"], reverse=True)
            result["processes"] = processes[:100]

            connections = []
            try:
                net_conns = psutil.net_connections(kind="inet")
                for conn in net_conns:
                    if conn.laddr and conn.laddr.port:
                        connections.append(
                            {
                                "port": conn.laddr.port,
                                "pid": conn.pid or 0,
                                "process_name": "",
                                "process_path": "",
                                "status": conn.status,
                                "type": "TCP" if conn.type == 1 else "UDP",
                            }
                        )
            except (psutil.AccessDenied, PermissionError, OSError):
                pass

            result["network"] = connections
            return result
        except Exception:
            return {
                "processes": [],
                "network": [],
                "cpu_percent": 0.0,
                "memory_percent": 0.0,
                "memory_total_gb": 0.0,
                "memory_available_gb": 0.0,
            }

    async def run_command(
        self,
        provider_node_id: str,
        command: str,
        session_id: str | None = None,
        background: bool = True,
        env: list | None = None,
    ) -> CLICommand:
        """Run a command in the local compute node."""
        logger.info(f"Running command in local working directory: {command}")
        message_id = str(uuid.uuid4())
        cmd = CLICommand(command, message_id=message_id)

        try:
            process = await asyncio.create_subprocess_shell(
                command,
                env={**os.environ, **command_environment(env)},
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self._node_dirs.get(provider_node_id, self._default_working_dir),
                # Increase buffer limit to 10MB to handle large outputs (e.g., system profile JSON)
                limit=10 * 1024 * 1024,
            )

            if not background:
                # Foreground mode: use communicate() to avoid line-length buffer issues
                try:
                    stdout_data, stderr_data = await process.communicate()
                    if stdout_data:
                        cmd.append_stdout(stdout_data.decode(errors="replace"))
                    if stderr_data:
                        cmd.append_stderr(stderr_data.decode(errors="replace"))
                    cmd.mark_complete(process.returncode)
                except Exception as e:
                    logger.error(f"Error running foreground command: {str(e)}")
                    cmd.mark_complete(None)
                return cmd

            # Background mode: stream output line by line
            async def read_stream(stream, append_func):
                """Read from a stream and append to command output."""
                if stream is not None:
                    async for line in stream:
                        append_func(line.decode(errors="replace"))

            # Read stdout and stderr concurrently
            stdout_task = asyncio.create_task(
                read_stream(process.stdout, cmd.append_stdout),
                name=f"local_compute_stdout_{provider_node_id}_{process.pid}",
            )
            stderr_task = asyncio.create_task(
                read_stream(process.stderr, cmd.append_stderr),
                name=f"local_compute_stderr_{provider_node_id}_{process.pid}",
            )

            # Track stream tasks for proper cleanup
            if provider_node_id not in self._stream_tasks:
                self._stream_tasks[provider_node_id] = []
            self._stream_tasks[provider_node_id].extend([stdout_task, stderr_task])

            async def handle_output(stdout_task, stderr_task):
                try:
                    # Wait for process completion and output reading
                    return_code = await process.wait()
                    await asyncio.gather(stdout_task, stderr_task)
                    cmd.mark_complete(return_code)
                except Exception as e:
                    logger.error(f"Error handling command output on local compute: {str(e)}")
                    cmd.mark_complete(None)
                finally:
                    # Clean up completed stream tasks
                    if provider_node_id in self._stream_tasks:
                        self._stream_tasks[provider_node_id] = [
                            t for t in self._stream_tasks[provider_node_id] if t not in [stdout_task, stderr_task]
                        ]
                    # ...and this command's own task, same rule. Rebind rather
                    # than mutate in place: shutdown() may be iterating the list.
                    if provider_node_id in self._commands_tasks:
                        me = asyncio.current_task()
                        self._commands_tasks[provider_node_id] = [
                            t for t in self._commands_tasks[provider_node_id] if t is not me
                        ]

            # Background mode: start async task to wait for completion
            task = asyncio.create_task(
                handle_output(stdout_task, stderr_task),
                name=f"local_compute_handle_output_{provider_node_id}_{process.pid}",
            )

            # Keep track of the command tasks for the node
            if provider_node_id not in self._commands_tasks:
                self._commands_tasks[provider_node_id] = []
            self._commands_tasks[provider_node_id].append(task)

            return cmd
        except Exception as e:
            logger.error(f"Error running command: {str(e)}")
            cmd.mark_complete(None)
            return cmd

    async def get_or_create_pty_session(
        self,
        provider_node_id: str,
        session_id: str,
        on_output: Callable[[bytes], None],
        rows: int = 24,
        cols: int = 80,
        working_dir: str | None = None,
        on_exit: Callable[[int | None], None] | None = None,
        spawn_args: list[str] | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Get or create a PTY session for the given provider node and session ID.

        Args:
            provider_node_id: The ID of the local compute node
            session_id: The session ID for the PTY
            on_output: Callback function to handle PTY output (data: bytes) -> None
            rows: Number of rows for the PTY
            cols: Number of columns for the PTY
            working_dir: Optional working directory for the PTY session.
                        If not provided, uses self.default_working_dir.
            on_exit: Optional callback fired when the PTY process exits.
                     Receives the exit code (int or None). Called from the daemon
                     read thread — use asyncio.run_coroutine_threadsafe if you
                     need to run async code.

        Returns:
            Dictionary containing PTY session information
        """
        if not PTY_AVAILABLE:
            if sys.platform == PLATFORM_WIN32:
                error_msg = "PTY support not available - pywinpty not installed. Install with: pip install pywinpty"
            else:
                error_msg = "PTY support not available - ptyprocess not installed. Install with: pip install ptyprocess"
            if _pty_import_error:
                error_msg += f" ({_pty_import_error})"
            raise RuntimeError(error_msg)

        pty_key = (provider_node_id, session_id)

        if pty_key not in self._pty_processes:
            env = _build_interactive_pty_env(session_id, extra_env)

            # python3 aliased in for every PTY this reaches — shell or a
            # direct CLI spawn alike, since PATH (unlike a shell alias)
            # reaches a spawned child's own children too. See
            # `_python3_shim_dir`.
            shim_dir = _python3_shim_dir(env.get("PATH"))
            if shim_dir:
                env["PATH"] = shim_dir + os.pathsep + (env.get("PATH") or "")

            if spawn_args is not None:
                # Direct spawn: caller provides exact argv (e.g. Claude CLI directly)
                final_spawn_args = spawn_args
            else:
                # Shell spawn: the user's default shell (``default_terminal_shell``)
                shell_cmd = default_terminal_shell()

                # Configure spawn arguments (command + flags) based on shell type
                if sys.platform == PLATFORM_WIN32:
                    # Windows: PowerShell or cmd.exe. python3 is aliased in via
                    # `env["PATH"]` above (a shim dir), not a shell flag here —
                    # neither shell needs to know.
                    if shell_cmd and ("powershell" in shell_cmd.lower() or "pwsh" in shell_cmd.lower()):
                        final_spawn_args = [shell_cmd, "-NoProfile", "-NoLogo"]
                    else:
                        final_spawn_args = [shell_cmd]
                else:
                    # Unix: configure based on shell type
                    if shell_cmd.endswith("zsh"):
                        # zsh: interactive shell (no -l to avoid .zprofile/.zlogin blocking)
                        # The parent env already carries PATH and user settings.
                        final_spawn_args = [shell_cmd]
                        env["ZSH_DISABLE_COMPFIX"] = "true"
                        env["ZDOTDIR"] = os.path.expanduser("~")
                    elif shell_cmd.endswith("bash"):
                        # bash: skip profile files to avoid system messages
                        final_spawn_args = [shell_cmd, "--norc", "--noprofile"]
                    else:
                        final_spawn_args = [shell_cmd]

            # Spawn PTY using ptyprocess/winpty (cross-platform)
            pty_working_dir = (
                working_dir if working_dir else self._node_dirs.get(provider_node_id, self._default_working_dir)
            )

            # Validate in the parent before ptyprocess forks. On POSIX,
            # os.execvpe raises ValueError for an embedded NUL, while
            # ptyprocess's child-side error path only catches OSError. The
            # child then leaves its exec-error pipe open and the parent blocks
            # forever waiting for a result. Reject malformed argv/env/cwd here
            # so the normal AgenticProcess failure rollback can run.
            if not isinstance(pty_working_dir, str):
                raise TypeError("PTY working directory must be a string")
            if "\x00" in pty_working_dir:
                raise ValueError("PTY working directory contains an embedded NUL")
            for index, arg in enumerate(final_spawn_args):
                if not isinstance(arg, str):
                    raise TypeError(f"PTY argv[{index}] must be a string")
                if "\x00" in arg:
                    raise ValueError(f"PTY argv[{index}] contains an embedded NUL")
            for key, value in env.items():
                if not isinstance(key, str) or not isinstance(value, str):
                    raise TypeError("PTY environment keys and values must be strings")
                if "\x00" in key or "=" in key:
                    raise ValueError("PTY environment key is invalid")
                if "\x00" in value:
                    raise ValueError(f"PTY environment value for {key!r} contains an embedded NUL")

            # The PATH scan (find_command), the makedirs, and PtyProcess.spawn
            # (a fork+exec whose cost scales with the parent process image and
            # the child's own bootstrap — seconds for a Claude worker) are all
            # blocking. Run them together in ONE worker thread so the event
            # loop keeps serving every other request while a worker boots.
            # Spawning on the loop is what froze the whole backend for ~15s on
            # every "Start Claude".
            def _resolve_and_spawn() -> Any:
                nonlocal final_spawn_args
                # Fail fast when the command doesn't exist — generic for every
                # PTY spawn (worker CLIs and shells alike). Resolve against the
                # PATH the child will see; ptyprocess/winpty otherwise surface
                # this as a deep traceback whose message gets swallowed upstream.
                if final_spawn_args:
                    resolved_cmd = find_command(final_spawn_args[0], env.get("PATH"))
                    if resolved_cmd is None:
                        raise RuntimeError(f"Command not found: '{final_spawn_args[0]}'")
                    # ptyprocess/winpty resolve argv[0] against the PARENT's
                    # os.environ PATH, not the spawn env's — substitute the
                    # absolute path so the env PATH (e.g. a discovered harness
                    # capability folder) actually takes effect.
                    final_spawn_args = [resolved_cmd, *final_spawn_args[1:]]

                # Ensure working directory exists (required on Windows for winpty).
                # A working dir that arrives already corrupted — e.g. a non-ASCII
                # path mojibake'd into a literal '?' by a cp1252 decode upstream —
                # makes os.makedirs raise a bare [WinError 123] that names neither
                # the cause nor that the path itself is the problem (the original
                # Hebrew-folder incident). Surface it as an actionable error
                # instead. This does NOT police paths: a valid dir is created
                # exactly as before; we only re-frame the failure of an
                # already-invalid one.
                try:
                    os.makedirs(pty_working_dir, exist_ok=True)
                except OSError as mkdir_exc:
                    raise RuntimeError(
                        f"Invalid PTY working directory {pty_working_dir!r}: "
                        f"{mkdir_exc}. The path may have been corrupted upstream "
                        f"(e.g. a non-ASCII folder name mangled to '?' by a "
                        f"non-UTF-8 decode)."
                    ) from mkdir_exc

                # Spawn with the cwd EXACTLY as given — never rewrite it.
                # Session-keyed CLIs (claude/codex/copilot) derive their
                # transcript-store key from the exact cwd string, so any
                # rewrite (e.g. the 8.3 short name a since-removed workaround
                # substituted here) makes ``--resume`` look up the wrong key
                # and exit immediately — the "Flowpad workspace" crash-loop.
                # Non-ASCII (e.g. Hebrew) cwds are fine as-is: pywinpty ≥ 3
                # spawns them correctly on both the ConPTY and winpty backends
                # (covered by a real-PTY test in test_desktop_path_unicode.py).
                logger.info(f"Spawning PTY (session={session_id}, cwd={pty_working_dir!r}, argv={final_spawn_args!r})")
                try:
                    if (
                        sys.platform != PLATFORM_WIN32
                        and _LIBC_CLOSE_RANGE is not None
                        and PtyProcess is _ORIG_PTY_PROCESS
                    ):
                        return _spawn_posix_pty_fast(
                            final_spawn_args,
                            cwd=pty_working_dir,
                            env=env,
                            dimensions=(rows, cols),
                            **_TERMINAL_SIGNALS,
                        )
                    return PtyProcess.spawn(  # type: ignore[union-attr]
                        final_spawn_args,
                        cwd=pty_working_dir,
                        env=env,
                        dimensions=(rows, cols),
                        **_TERMINAL_SIGNALS,
                    )
                except Exception as spawn_exc:
                    # Don't let the spawn failure reach the caller as a bare
                    # message — the OS error (e.g. [WinError 123]) names neither
                    # which input was rejected nor the full traceback, which is
                    # exactly how the Hebrew-cwd diagnosis went unverified. Log
                    # every spawn input so the NEXT failure is self-diagnosing.
                    logger.error(
                        "PTY spawn failed (session=%s): %r\n  argv = %r\n  cwd  = %r\n  PATH = %r",
                        session_id,
                        spawn_exc,
                        final_spawn_args,
                        pty_working_dir,
                        env.get("PATH"),
                        exc_info=True,
                    )
                    raise

            try:
                spawn_t0 = time.monotonic()
                # When the POSIX vfork wrapper path is already probed and ready,
                # ``_resolve_and_spawn`` uses ``openpty`` + ``vfork`` + ``execve``
                # (~1ms, no parent page-table copy). Running it inline avoids a
                # ThreadPoolExecutor wakeup hop that stalls 30–60ms under CPU
                # contention from many concurrently booting PTY children.
                _vfork_inline = (
                    sys.platform != PLATFORM_WIN32
                    and _LIBC_CLOSE_RANGE is not None
                    and PtyProcess is _ORIG_PTY_PROCESS
                    and _VFORK_PTY_WRAPPERS is not _VFORK_PTY_WRAPPERS_UNSET
                    and _VFORK_PTY_WRAPPERS is not None
                )
                if _vfork_inline:
                    pty_process = _resolve_and_spawn()
                else:
                    pty_process = await asyncio.to_thread(_resolve_and_spawn)
                toplog.log(
                    "pty",
                    "spawn session=%s pid=%s backend_pid=%s argv0=%s size=%sx%s cwd=%s spawn_ms=%.0f",
                    session_id,
                    pty_process.pid,
                    os.getpid(),
                    final_spawn_args[0] if final_spawn_args else None,
                    cols,
                    rows,
                    pty_working_dir,
                    (time.monotonic() - spawn_t0) * 1000,
                )

                pty_session_running = {"value": True}

                def read_pty_output():
                    """Read from PTY and call on_output callback."""
                    exit_code: int | None = None
                    try:
                        while pty_session_running["value"]:
                            try:
                                # Read available data (non-blocking; returns immediately with ready bytes)
                                if pty_process.isalive():
                                    data = pty_process.read(16384)
                                    if data:
                                        try:
                                            # winpty returns str, ptyprocess returns bytes
                                            # Convert to bytes for consistent callback interface
                                            if isinstance(data, str):
                                                data_bytes = data.encode("utf-8")
                                            else:
                                                data_bytes = data
                                            on_output(data_bytes)
                                        except Exception as e:
                                            logger.warning(f"Error in PTY output callback: {str(e)}")
                                else:
                                    # Process died
                                    try:
                                        exit_code = _pty_return_code(pty_process)
                                    except Exception:
                                        pass
                                    logger.info(
                                        f"PTY process exited (session={session_id}, "
                                        f"argv={final_spawn_args!r}, exit_code={exit_code})"
                                    )
                                    break
                            except EOFError:
                                # PTY closed
                                break
                            except Exception as read_exc:
                                if not pty_session_running["value"]:
                                    break
                                logger.warning(
                                    f"PTY read error (session={session_id}, argv={final_spawn_args!r}): {read_exc!r}"
                                )
                                break
                    except Exception:
                        pass
                    finally:
                        # EOF may arrive before the loop takes its explicit
                        # `isalive() == false` branch. Reap non-blockingly once
                        # more so signal deaths retain their negative status.
                        try:
                            if not pty_process.isalive():
                                exit_code = _pty_return_code(pty_process)
                        except Exception:
                            pass
                        toplog.log(
                            "pty",
                            "reader_exit session=%s pid=%s exit_code=%s stopped=%s",
                            session_id,
                            pty_process.pid,
                            exit_code,
                            not pty_session_running["value"],
                        )
                        if on_exit is not None:
                            try:
                                on_exit(exit_code)
                            except Exception as e:
                                logger.warning(f"Error in PTY on_exit callback: {e}")

                read_thread = threading.Thread(target=read_pty_output, daemon=True)
                read_thread.start()

                self._pty_processes[pty_key] = {
                    "pid": pty_process.pid,
                    "process": pty_process,  # Store the PtyProcess object
                    "running": pty_session_running,
                    "read_thread": read_thread,
                    "on_output": on_output,  # Store callback for potential restart
                }

            except Exception as e:
                logger.error(f"Failed to create PTY: {e}", exc_info=True)
                raise RuntimeError(f"Failed to create PTY session: {e}") from e

        return self._pty_processes[pty_key]

    def get_pty_shell_pid(self, provider_node_id: str, session_id: str) -> int | None:
        """Return the OS PID of the shell process for this PTY session, or None."""
        session = self._pty_processes.get((provider_node_id, session_id))
        return session["pid"] if session else None

    def get_pty_foreground_pgid(self, provider_node_id: str, session_id: str) -> int | None:
        """The PTY's foreground process group (``tcgetpgrp`` on its master): the shell's own at the
        prompt, a command's job while one runs — never a background helper the prompt spawns.
        ``None`` without a POSIX PTY (Windows)."""
        session = self._pty_processes.get((provider_node_id, session_id))
        fd = getattr(session["process"], "fd", None) if session else None
        if not isinstance(fd, int):
            return None
        try:
            return os.tcgetpgrp(fd)
        except OSError:
            return None

    def get_pty_cwd(self, provider_node_id: str, session_id: str) -> str | None:
        """Return the live working directory of this PTY session's shell, or None."""
        pid = self.get_pty_shell_pid(provider_node_id, session_id)
        try:
            return psutil.Process(pid).cwd() if pid else None
        except (psutil.Error, OSError):
            return None

    @staticmethod
    def _is_process_alive(pid: int) -> bool:
        """Check if a process is alive (cross-platform)."""
        try:
            if sys.platform == PLATFORM_WIN32:
                return psutil.pid_exists(pid)
            else:
                os.kill(pid, 0)
                return True
        except (OSError, ImportError):
            return False

    async def _cleanup_dead_pty_session(self, pty_key: tuple[str, str], reason: str = "process died") -> None:
        """Clean up a dead PTY session."""
        if pty_key in self._pty_processes:
            logger.info(f"[LOCAL] Cleaning up dead PTY session: {pty_key}, reason: {reason}")
            pty_info = self._pty_processes[pty_key]
            pty_info["running"]["value"] = False

            process = pty_info.get("process")  # type: ignore[assignment]
            if process:
                try:
                    await _terminate_pty(process)
                except Exception:
                    pass

            self._pty_processes.pop(pty_key, None)

    async def _fail_dead_pty(
        self, pty_key: tuple[str, str], log_msg: str, reason: str, raise_msg: str, *, warn: bool = False
    ) -> None:
        """Log, clean up a dead PTY session, and raise. A dead PTY is always
        surfaced (raise) here — never retried/respawned (interface invariant #7)."""
        (logger.warning if warn else logger.info)(log_msg)
        await self._cleanup_dead_pty_session(pty_key, reason)
        raise RuntimeError(raise_msg)

    async def send_pty_input(self, provider_node_id: str, session_id: str, data: bytes, cols: int, rows: int) -> None:
        """Send input to a PTY session.

        Args:
            provider_node_id: The ID of the local compute node
            session_id: The session ID for the PTY
            data: Bytes to send to the PTY
            cols: Number of columns for the PTY
            rows: Number of rows for the PTY
        """
        pty_key = (provider_node_id, session_id)
        if pty_key not in self._pty_processes:
            raise RuntimeError(f"PTY session not found for {provider_node_id}:{session_id}")

        pty_info = self._pty_processes[pty_key]
        process = pty_info["process"]  # type: ignore[assignment]

        # Validate process is still alive. A dead PTY is surfaced (raise), NOT
        # respawned here: recreating via get_or_create_pty_session would spawn a
        # default $SHELL WITHOUT the worker's spawn_args (a bare shell over the
        # agent's session). Respawn is owned solely by _perform_open / start_pty /
        # pty_recovery (interface invariant #7) — they hold spawn_args + the
        # per-shell open lock.
        if not process.isalive():
            await self._fail_dead_pty(
                pty_key,
                f"[LOCAL] PTY process died (PID {process.pid}), cleaning up: {session_id}",
                "process died before sending input",
                f"PTY process died (PID {process.pid}). Session cleaned up: {provider_node_id}:{session_id}",
            )

        try:
            # Write to PTY
            # winpty expects str, ptyprocess expects bytes
            if sys.platform == PLATFORM_WIN32:
                # Windows: winpty.write() expects str
                if isinstance(data, bytes):
                    process.write(data.decode("utf-8", errors="replace"))
                else:
                    process.write(data)
            else:
                # Unix: ptyprocess.write() expects bytes
                if isinstance(data, str):
                    process.write(data.encode("utf-8"))
                else:
                    process.write(data)
        except Exception as e:
            # Process or FD became invalid — surface it (see the isalive() note
            # above); respawn is not this method's job.
            await self._fail_dead_pty(
                pty_key,
                f"[LOCAL] Write to PTY failed: {str(e)}",
                f"write failed: {str(e)}",
                f"Failed to write to PTY (process may have died): {str(e)}",
                warn=True,
            )

    async def resize_pty(self, provider_node_id: str, session_id: str, cols: int, rows: int) -> None:
        """Resize a PTY session.

        Args:
            provider_node_id: The ID of the local compute node
            session_id: The session ID for the PTY
            cols: Number of columns
            rows: Number of rows
        """
        pty_key = (provider_node_id, session_id)
        if pty_key not in self._pty_processes:
            raise RuntimeError(f"PTY session not found for {provider_node_id}:{session_id}")

        pty_info = self._pty_processes[pty_key]
        process = pty_info["process"]  # type: ignore[assignment]

        # Validate process is still alive. Dead PTY surfaces (raise), never a bare
        # respawn here — see the note in send_pty_input; respawn is owned by
        # _perform_open / start_pty / pty_recovery (interface invariant #7).
        if not process.isalive():
            await self._fail_dead_pty(
                pty_key,
                f"[LOCAL] PTY process died (PID {process.pid}), cleaning up: {session_id}",
                "process died before resize",
                f"PTY process died (PID {process.pid}). Session cleaned up: {provider_node_id}:{session_id}",
            )

        # Resize PTY (ptyprocess/winpty both use setwinsize(rows, cols))
        try:
            process.setwinsize(rows, cols)
        except Exception as e:
            # FD became invalid — surface it; respawn is not this method's job.
            await self._fail_dead_pty(
                pty_key,
                f"[LOCAL] Resize PTY failed: {str(e)}",
                f"resize failed: {str(e)}",
                f"Failed to resize PTY (process may have died): {str(e)}",
                warn=True,
            )

    def is_pty_alive(self, provider_node_id: str, session_id: str) -> bool:
        """Cross-platform check whether a PTY session's process is still running."""
        pty_key = (provider_node_id, session_id)
        if pty_key not in self._pty_processes:
            return False
        pid = self._pty_processes[pty_key].get("pid")
        return self._is_process_alive(pid) if pid else False

    async def pick_folder(
        self, provider_node_id: str, initial_dir: str | None = None, mode: str = "folder"
    ) -> str | None:
        """Open a native OS path-picker dialog on the local machine.

        Args:
            provider_node_id: The local compute node provider ID.
            initial_dir: Optional path to open the dialog at initially. The frontend
                sends VFS-relative paths (no leading slash) — we rewrite those to
                absolute OS paths here so the native dialogs can consume them.
            mode: ``"folder"`` (default) or ``"file"`` — which picker to show.

        The dialog stays open until the person answers it, so it runs in a worker thread:
        on the event loop it froze every other request of this backend for as long as it was up.
        """
        return await asyncio.to_thread(self._pick_path_blocking, initial_dir, mode)

    @staticmethod
    def _pick_path_blocking(initial_dir: str | None, mode: str) -> str | None:
        """``pick_folder``'s native dialog — blocks until it is answered; never call it on the event loop."""
        import subprocess

        from flow_sdk.config import get_os_root_path

        # Normalize VFS-relative → absolute OS path. Drop the hint if it doesn't
        # resolve to an existing directory, so a stale/bogus suggestion never
        # fails the whole dialog.
        if initial_dir:
            if sys.platform == PLATFORM_WIN32:
                has_drive = len(initial_dir) >= 2 and initial_dir[1] == ":"
                if not has_drive:
                    initial_dir = os.path.join(get_os_root_path(), initial_dir.replace("/", os.sep).lstrip(os.sep))
            elif not initial_dir.startswith("/"):
                initial_dir = "/" + initial_dir
            if not os.path.isdir(initial_dir):
                initial_dir = None

        pick_file = mode == "file"

        if sys.platform == PLATFORM_DARWIN:
            # The dialog belongs to `osascript` itself — never drive Finder.
            # Scripting another app is an Apple event, which the hardened,
            # signed desktop app can't send (no `com.apple.security.automation
            # .apple-events` entitlement), so a `tell application "Finder"`
            # block aborts the whole script and NO picker ever appears. A bare
            # `choose folder` needs no permission and opens in the floating
            # window layer, above every normal window including ours. The
            # prompt names us so a user hunting for it knows what asked.
            if initial_dir:
                escaped_dir = initial_dir.replace("\\", "\\\\").replace('"', '\\"')
                default_location = f'default location POSIX file "{escaped_dir}"'
            else:
                default_location = ""
            chooser = "choose file" if pick_file else "choose folder"
            what = "file" if pick_file else "folder"
            apple_script = (
                "tell me to activate\n"
                f'set thePath to {chooser} with prompt "Flowpad — select a {what}" {default_location}\n'
                "return POSIX path of thePath"
            )
            result = subprocess.run(
                ["osascript", "-e", apple_script],
                capture_output=True,
                text=True,
                timeout=120,
            )
            if result.returncode == 0 and result.stdout.strip():
                return result.stdout.strip().rstrip("/")
            return None

        elif sys.platform == PLATFORM_WIN32:
            # Embed initial_dir as a single-quoted PowerShell literal (no
            # variable expansion) and escape any embedded quote by doubling it,
            # so a path with quotes/`$`/backticks — or Hebrew characters — can't
            # break the script. Force UTF-8 on the dialog's stdout (and decode
            # it as UTF-8) so a returned non-ASCII path survives intact instead
            # of being mangled by the console's cp1252 default.
            #
            # An OWNERLESS dialog inherits the z-order of the background
            # PowerShell process, and Windows' foreground lock forbids a
            # background process from raising itself — so the picker opened
            # BEHIND the Flowpad window and all the user got was a taskbar
            # blink. Give it a hidden, centered, topmost owner form: an owned
            # window always sits above its owner, and an owner in the topmost
            # band puts the dialog there too — visible over every normal
            # window no matter who holds the foreground.
            owner_lines = (
                "$owner = New-Object System.Windows.Forms.Form; "
                "$owner.FormBorderStyle = 'None'; $owner.Opacity = 0; "
                "$owner.Width = 1; $owner.Height = 1; "
                "$owner.ShowInTaskbar = $false; $owner.TopMost = $true; "
                "$owner.StartPosition = 'CenterScreen'; "
                "$owner.Show(); $owner.Activate(); "
            )
            if pick_file:
                initial_line = f"$d.InitialDirectory = {_ps_single_quote(initial_dir)}; " if initial_dir else ""
                ps_script = (
                    "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
                    "Add-Type -AssemblyName System.Windows.Forms; "
                    f"{owner_lines}"
                    "$d = New-Object System.Windows.Forms.OpenFileDialog; "
                    f"{initial_line}"
                    "$r = $d.ShowDialog($owner); $owner.Close(); "
                    "if ($r -eq 'OK') { $d.FileName } else { '' }"
                )
            else:
                selected_path_line = f"$d.SelectedPath = {_ps_single_quote(initial_dir)}; " if initial_dir else ""
                ps_script = (
                    "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
                    "Add-Type -AssemblyName System.Windows.Forms; "
                    f"{owner_lines}"
                    "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
                    f"{selected_path_line}"
                    "$r = $d.ShowDialog($owner); $owner.Close(); "
                    "if ($r -eq 'OK') { $d.SelectedPath } else { '' }"
                )
            result = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_script],
                capture_output=True,
                encoding="utf-8",
                timeout=120,
            )
            output = (result.stdout or "").strip()
            return output or None

        else:
            # Linux — try zenity, then kdialog
            zenity_args = ["zenity", "--file-selection"] + ([] if pick_file else ["--directory"])
            kdialog_start = initial_dir or "."
            kdialog_cmd = "--getopenfilename" if pick_file else "--getexistingdirectory"
            if initial_dir:
                zenity_args += ["--filename", initial_dir.rstrip("/") + "/"]
            for args in (
                zenity_args,
                ["kdialog", kdialog_cmd, kdialog_start],
            ):
                try:
                    result = subprocess.run(args, capture_output=True, text=True, timeout=120)
                    if result.returncode == 0 and result.stdout.strip():
                        return result.stdout.strip()
                    return None  # dialog ran but user cancelled
                except FileNotFoundError:
                    continue

            raise RuntimeError("No supported file dialog found (install zenity or kdialog)")

    async def close_pty_session(self, provider_node_id: str, session_id: str) -> None:
        """Close a PTY session.

        Args:
            provider_node_id: The ID of the local compute node
            session_id: The session ID for the PTY
        """
        pty_key = (provider_node_id, session_id)
        if pty_key in self._pty_processes:
            pty_info = self._pty_processes[pty_key]
            pty_info["running"]["value"] = False

            process = pty_info.get("process")  # type: ignore[assignment]
            if process:
                try:
                    await _terminate_pty(process)
                except Exception as e:
                    message = str(e)
                    if "there was no child process" not in message and "waitpid" not in message:
                        logger.warning(f"Error terminating PTY process: {message}")

            self._pty_processes.pop(pty_key, None)

    def list_pty_sessions(self, cn_id: str) -> list[dict]:
        """Return [{shell_id, connection_id, name}] for all active sessions on this node."""
        from .pty_session_manager import pty_registry

        result = []
        for (compute_node_id, _pn_id, shell_id), state in pty_registry.states.items():
            if compute_node_id == cn_id:
                result.append(
                    {
                        "shell_id": shell_id,
                        "connection_id": state.connection_id,
                        "compute_node_id": compute_node_id,
                        "name": state.name or shell_id,
                    }
                )
        return result

    def reset_all_sessions(self, cn_id: str, pn_id: str | None = None) -> int:
        """Clear all in-memory PTY state for a node. Returns count of sessions cleared."""
        from .pty_session_manager import pty_registry

        node_keys = [k for k in pty_registry.states if k[0] == cn_id]
        for key in node_keys:
            del pty_registry.states[key]
        if pn_id:
            provider_keys = [k for k in self._pty_processes if k[0] == pn_id]
            for key in provider_keys:
                del self._pty_processes[key]
        return len(node_keys)

    def get_pty_session(self, cn_id: str, shell_id: str) -> "PtySession | None":
        """Return a LocalPtySession handle if an active session exists."""
        from .local_pty_session import LocalPtySession
        from .pty_session_manager import pty_registry

        for key in pty_registry.states:
            if key[0] == cn_id and key[2] == shell_id:
                return LocalPtySession(key[0], key[1], key[2], self, pty_registry)
        return None

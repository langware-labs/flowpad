"""Killing a timed-out child AND everything it forked.

A leaf module on purpose: `core/wizard/exec.py` is deliberately entity-free
(that is what lets the wizard runner test in milliseconds) and `hook_models`
imports entities, so neither can import the other. They had a byte-identical
copy of this each.

One owner matters here because the lesson is specific and was learned the hard
way: `proc.kill()` alone reaps the script's own process only. Its children
inherit the stdout/stderr pipes, so they keep the write end open and the
follow-up `communicate()` blocks for as long as they run — a 1s timeout on a
script that forks a 10s `sleep` returned after 10s. Killing the whole group is
what makes `timeout_seconds` a real bound rather than a suggestion. A second
copy is a second chance to lose that.
"""

from __future__ import annotations

import errno
import os
import signal
import sys
import time
from collections.abc import Iterable
from typing import TYPE_CHECKING

from flow_sdk import toplog

if TYPE_CHECKING:
    import psutil

#: POSIX-only; on Windows the command is spawned and killed as a lone child.
CAN_KILLPG = hasattr(os, "killpg")


def kill_process_tree(proc) -> None:
    """SIGKILL the process and its whole group, falling back to the process."""
    if CAN_KILLPG:
        try:
            pgid = os.getpgid(proc.pid)
            os.killpg(pgid, signal.SIGKILL)
            toplog.log("shell_exec", "killpg pid=%s pgid=%s sent", proc.pid, pgid)
            return
        except OSError as exc:
            toplog.log("shell_exec", "killpg pid=%s failed: %s", proc.pid, exc)
            # Group already gone, or we never got one — fall through.
            pass
    try:
        proc.kill()
    except ProcessLookupError:
        pass


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _TH32CS_SNAPPROCESS = 0x00000002
    _ERROR_NO_MORE_FILES = 18
    _INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value

    class _ProcessEntry(ctypes.Structure):
        """Win32 ``PROCESSENTRY32W``."""

        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * wintypes.MAX_PATH),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    _kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _kernel32.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ProcessEntry))
    _kernel32.Process32FirstW.restype = wintypes.BOOL
    _kernel32.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ProcessEntry))
    _kernel32.Process32NextW.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _kernel32.CloseHandle.restype = wintypes.BOOL

    def _read_windows_parent_pids() -> dict[int, int]:
        """The parent map from one Toolhelp snapshot. Raises ``OSError`` when the table cannot be read to its end."""
        snapshot = _kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
        if snapshot == _INVALID_HANDLE_VALUE:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            parents: dict[int, int] = {}
            entry = _ProcessEntry(dwSize=ctypes.sizeof(_ProcessEntry))
            more = _kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
            while more:
                parents[entry.th32ProcessID] = entry.th32ParentProcessID
                more = _kernel32.Process32NextW(snapshot, ctypes.byref(entry))
            error = ctypes.get_last_error()
            if error != _ERROR_NO_MORE_FILES:
                raise ctypes.WinError(error)
        finally:
            _kernel32.CloseHandle(snapshot)
        return parents


def parent_pids() -> dict[int, int]:
    """``pid -> parent pid`` for every process; one that cannot be read is left out.

    On Windows this is ONE read of the process table: asking each process for its parent re-reads the whole table
    per question. The numbers are as recorded: Windows gives a dead parent's pid out again, so check that a parent
    started before its child.
    """
    if sys.platform == "win32":
        parents = _read_windows_parent_pids()
    else:
        import psutil

        # Read off the process, never ``p.info``: psutil shares it with every scan running at the same time.
        parents = {}
        for p in psutil.process_iter():
            try:
                parents[p.pid] = p.ppid()
            except psutil.Error:
                continue
    return parents


def wait_procs(
    procs: Iterable[psutil.Process],
    timeout: float | None = None,
) -> tuple[list[psutil.Process], list[psutil.Process]]:
    """``psutil.wait_procs`` that tolerates Linux ``pidfd_open`` ``EINVAL`` mid-reap.

    On Linux >= 5.3, ``psutil.wait_procs`` calls ``os.pidfd_open(pid, 0)`` for
    non-child processes. When a process is concurrently reaped by its own parent
    (in ``release_task()`` after ``detach_pid(TGID)`` and before ``free_pid()``,
    or after a process-group leader is reaped while a descendant still holds its
    PGID), ``pidfd_open`` returns ``EINVAL`` instead of ``ESRCH`` and ``psutil``
    7.2.2 re-raises it unhandled.

    On ``OSError(errno.EINVAL)``, any remaining process with ``not is_running()``
    is moved to ``gone`` and waiting continues on the remaining live processes
    within the same original deadline. If every remaining process is still
    running, ``EINVAL`` is re-raised.
    """
    import psutil

    if timeout is not None and timeout < 0:
        raise ValueError("timeout must be a positive integer")

    remaining = list(dict.fromkeys(procs))
    if not remaining:
        return [], []

    deadline = None if timeout is None else time.monotonic() + timeout
    gone: list[psutil.Process] = []

    while remaining:
        slice_timeout = None if deadline is None else max(0.0, deadline - time.monotonic())
        try:
            batch_gone, alive = psutil.wait_procs(remaining, timeout=slice_timeout)
            return gone + batch_gone, alive
        except OSError as exc:
            if exc.errno != errno.EINVAL:
                raise
            exited = [proc for proc in remaining if not proc.is_running()]
            if not exited:
                raise
            for proc in exited:
                proc.returncode = getattr(proc, "returncode", None)
            gone.extend(exited)
            remaining = [proc for proc in remaining if proc not in exited]
            if deadline is not None and time.monotonic() >= deadline:
                return gone, remaining

    return gone, []

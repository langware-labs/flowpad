"""One-line system memory probe, for recording what the machine looked like at
the moment something went wrong.

The watchdog used to log only the server process's own RSS, once every ten
minutes. That number cannot show the condition that actually stalls a box — the
MACHINE running out of memory while other processes (npm, agent CLIs) eat it —
so a stall investigated after the fact had no measurement to consult and the
cause stayed a hypothesis. This probe is that missing measurement.

Two properties matter at the call sites:

* **It never raises.** Every caller is already handling a degraded system; a
  probe that throws would turn a diagnosable stall into a crash.
* **It is cheap when it needs to be.** ``top_n=0`` skips the process walk, so
  the periodic heartbeat line can carry the totals without paying for a full
  scan every ten minutes.
"""

from __future__ import annotations

import ctypes
import sys
from collections.abc import Sequence

_MB = 1024 * 1024
_libc = ctypes.CDLL(None) if sys.platform == "darwin" else None


class _RusageV4(ctypes.Structure):
    _fields_ = [("uuid", ctypes.c_uint8 * 16), ("v", ctypes.c_uint64 * 64)]


def mac_usage(pid: int) -> Sequence[int] | None:
    """What macOS counts for a process (``rusage_info_v4`` of ``<sys/resource.h>``): 0 and 1 user and system time,
    7 footprint, 34 time running or ready to run. None for one that is gone or not ours, and on other systems."""
    usage = _RusageV4()
    return None if _libc is None or _libc.proc_pid_rusage(pid, 4, ctypes.byref(usage)) else usage.v


def process_footprint(pid: int) -> int:
    """The bytes a process really holds. The resident size leaves out what is compressed or swapped, which on a
    machine short of memory is most of it: a server of 1.2 GB showed as 300 MB. Raises ``psutil.Error``."""
    import psutil

    if sys.platform == "darwin":
        usage = mac_usage(pid)
        if usage is None:
            raise psutil.NoSuchProcess(pid)
        return usage[7]
    if sys.platform == "win32":
        return psutil.Process(pid).memory_info().private
    memory = psutil.Process(pid).memory_full_info()
    return memory.rss + memory.swap


def memory_snapshot(top_n: int = 5) -> str:
    """Return a compact one-line system memory summary. Never raises.

    Example::

        mem 450MB avail / 1982MB (77% used) | swap 0MB free / 0MB |
        top: claude=377MB claude=349MB python3.10=275MB

    Args:
        top_n: How many processes to name, largest first: by footprint on macOS, by
               resident set where the footprint of each costs a scan of its pages.
               Pass 0 to report only the totals and skip the process walk.
    """
    try:
        import psutil
    except ImportError:
        return "mem unavailable (psutil missing)"

    try:
        mem = psutil.virtual_memory()
        swap = psutil.swap_memory()
        parts = [
            f"mem {mem.available // _MB}MB avail / {mem.total // _MB}MB ({mem.percent:.0f}% used)",
            f"swap {swap.free // _MB}MB free / {swap.total // _MB}MB",
        ]
    except Exception:  # noqa: BLE001 - a forensic probe must never break its caller
        return "mem unavailable (probe failed)"

    if top_n > 0:
        try:
            procs: list[tuple[int, str]] = []
            for proc in psutil.process_iter(["name", "memory_info"]):
                usage = mac_usage(proc.pid)
                held = usage[7] if usage else getattr(proc.info.get("memory_info"), "rss", 0)
                if held:
                    procs.append((held, proc.info.get("name") or "?"))
            procs.sort(reverse=True)
            if procs:
                top = " ".join(f"{name}={held // _MB}MB" for held, name in procs[:top_n])
                parts.append(f"top: {top}")
        except Exception:  # noqa: BLE001
            parts.append("top: unavailable")

    return " | ".join(parts)

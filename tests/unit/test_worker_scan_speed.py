"""The recovery watchdog's worker scan takes 500 ms at most, however many processes run (FLOWPAD-2448).

It asked every process on the machine for its parent, and on Windows each answer reads the whole process table: the
first scan took 13-18 s of CPU with 506 processes, holding the GIL the event loop needs.
"""

import subprocess
import sys
import time

import psutil

from flow_sdk.builtin.agentic_process import worker_identity

BUDGET_S = 0.5


def test_the_first_worker_scan_takes_500_ms_at_most(monkeypatch) -> None:
    worker = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        noted = worker_identity.NotedWorker(worker_identity.identify(worker.pid, "p1"), {})
        monkeypatch.setattr(worker_identity, "_SEEN", {"p1": noted})
        psutil.process_iter.cache_clear()  # a backend that just started has looked at no process yet

        started = time.perf_counter()
        worker_identity.note_descendants()
        took = time.perf_counter() - started
    finally:
        worker.kill()
        worker.wait()

    assert took <= BUDGET_S, f"{len(psutil.pids())} processes took {took:.2f}s"

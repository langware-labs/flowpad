"""The recovery watchdog's worker scan takes 500 ms at most, however many processes run (FLOWPAD-2448).

It asked every process on the machine for its parent, and on Windows each answer reads the whole process table: the
first scan took 13-18 s of CPU with 506 processes, holding the GIL the event loop needs.
"""

import subprocess
import sys
import time

import psutil

from flow_sdk.builtin.agentic_process import worker_identity
from flow_sdk.instances.procs import terminate_tree

BUDGET_S = 0.5
#: Several, so that a cost paid per new tool shows.
TOOLS = 15
#: Starts the tools, and says their pids.
_WORKER = f"""
import subprocess, sys, time
print(*[subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]).pid for _ in range({TOOLS})], flush=True)
time.sleep(60)
"""


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.worker_scan_one_table_read.rules: FAILING? read this tag's rules before editing -
#       one read of the process table per scan; never raise the limit
# flowpad:endcapsule tag
def test_the_first_worker_scan_takes_500_ms_at_most(monkeypatch) -> None:
    worker = subprocess.Popen([sys.executable, "-c", _WORKER], stdout=subprocess.PIPE, text=True)
    try:
        tools = {int(pid) for pid in worker.stdout.readline().split()}
        noted = worker_identity.NotedWorker(worker_identity.identify(worker.pid, "p1"), {})
        monkeypatch.setattr(worker_identity, "_SEEN", {"p1": noted})
        psutil.process_iter.cache_clear()  # a backend that just started has looked at no process yet

        started = time.perf_counter()
        worker_identity.note_descendants()
        took = time.perf_counter() - started
    finally:
        terminate_tree([psutil.Process(worker.pid)])
        worker.wait()

    assert len(tools) == TOOLS and tools <= noted.seen.keys()
    assert took <= BUDGET_S, f"{len(psutil.pids())} processes took {took:.2f}s"

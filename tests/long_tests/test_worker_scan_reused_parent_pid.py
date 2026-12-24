"""A tool that gets the pid Windows still records as its worker's parent must not loop the worker scan (FLOWPAD-2428).

Windows keeps a dead parent's pid on its child and later gives that pid to a new process. When that process is one of
the worker's own tools, the recorded parents close a circle. Linux reparents an orphan, so the circle cannot form
there: this runs on Windows only, which is why CI and QA (Linux) never run it.
"""

import contextlib
import subprocess
import sys
import time

import psutil
import pytest

from flow_sdk.builtin.agentic_process import worker_identity
from tests.test_settings import test_service_config

pytestmark = [
    pytest.mark.skipif(
        not test_service_config.deep_testing,
        reason="Skipping long tests when DEEP_TESTING is disabled",
    ),
    pytest.mark.skipif(sys.platform != "win32", reason="only Windows keeps a dead parent's pid and gives it out again"),
]

#: Starts the worker (argv[1], with argv[2]) and exits at once, so the worker's recorded parent is a dead pid.
_LAUNCHER = """
import subprocess, sys
worker = subprocess.Popen([sys.executable, "-c", sys.argv[1], sys.argv[2]], stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000)
print(worker.pid)
"""

#: The worker: starts tools (suspended, so each keeps its pid) until one gets the dead launcher's pid, keeps that one,
#: and writes its pid (0 when Windows did not give it out in time) to the file argv[1].
_WORKER = """
import os, pathlib, subprocess, sys, time
time.sleep(1)  # the launcher exits
dead_parent, held, kept, deadline = os.getppid(), [], None, time.time() + 15
while kept is None and time.time() < deadline:
    tool = subprocess.Popen(["hostname"], creationflags=0x4 | 0x08000000)
    if tool.pid == dead_parent:
        kept = tool
    else:
        held.append(tool)
    if len(held) >= 60 or kept is not None:
        for other in held:
            other.kill()
            other.wait()
        held.clear()
status = pathlib.Path(sys.argv[1])
status.with_suffix(".tmp").write_text(str(kept.pid if kept else 0))
status.with_suffix(".tmp").replace(status)
time.sleep(60)
"""


class _CountedSeen(dict):
    """A worker's ``seen``, failing the test once the walk has asked it more often than any real tree needs."""

    asks = 0

    def __contains__(self, pid: object) -> bool:
        self.asks += 1
        if self.asks > 10_000:
            pytest.fail("the walk went round a circle of parents")
        return super().__contains__(pid)


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.reused_parent_pid.rules: FAILING? read this tag's rules before
#       editing - never follow a raw ppid without the start check; keep the circle real
#       (no mocked psutil)
# flowpad:endcapsule tag
def test_a_tool_holding_its_workers_dead_parent_pid_does_not_loop_the_scan(tmp_path, monkeypatch) -> None:
    status = tmp_path / "reused_pid.txt"
    python = getattr(sys, "_base_executable", sys.executable)  # no venv redirector between launcher and worker
    launched = subprocess.run(
        [python, "-c", _LAUNCHER, _WORKER, str(status)], capture_output=True, text=True, timeout=10, check=True
    )
    worker = psutil.Process(int(launched.stdout))
    try:
        list(psutil.process_iter(["ppid", "create_time"]))  # psutil's first look at a process is slow; the tick's is not
        deadline = time.monotonic() + 20
        while not status.exists() and time.monotonic() < deadline:
            time.sleep(0.2)
        tool_pid = int(status.read_text()) if status.exists() else 0
        if not tool_pid:
            pytest.skip("Windows did not give the dead launcher's pid out again in time")
        assert worker.ppid() == tool_pid  # the circle: the worker's recorded parent is its own tool
        seen = _CountedSeen()
        noted = worker_identity.NotedWorker(worker_identity.identify(worker.pid, "p1"), seen)
        monkeypatch.setattr(worker_identity, "_SEEN", {"p1": noted})

        worker_identity.note_descendants()

        assert tool_pid in seen
        assert worker.pid not in seen  # the worker is not its own tool's child
    finally:
        procs = [worker]
        with contextlib.suppress(psutil.NoSuchProcess):
            procs += worker.children(recursive=True)
        for proc in procs:
            with contextlib.suppress(psutil.NoSuchProcess):
                proc.kill()

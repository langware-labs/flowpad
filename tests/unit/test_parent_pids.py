"""The parent map comes from public calls only, and one unreadable process does not empty it (FLOWPAD-2448)."""

import os
import subprocess
import sys

import psutil
import pytest

from flow_sdk.utils.process_tree import parent_pids


def test_the_map_has_this_process_and_its_child(monkeypatch) -> None:
    monkeypatch.delattr(psutil, "_ppid_map", raising=False)  # psutil's private map is not used
    child = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    try:
        parents = parent_pids()
        # a Windows venv's python.exe is a launcher, but the process started here is still our direct child
        assert parents[child.pid] == os.getpid()
        assert parents[os.getpid()] == os.getppid()
    finally:
        child.kill()
        child.communicate()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows reads one snapshot and opens no process")
def test_a_process_that_cannot_be_read_is_left_out(monkeypatch) -> None:
    unreadable = psutil.Process(os.getppid())
    unreadable.info = {"ppid": None}  # what process_iter gives for a denied attribute
    readable = psutil.Process(os.getpid())
    readable.info = {"ppid": os.getppid()}
    monkeypatch.setattr(psutil, "process_iter", lambda attrs: [unreadable, readable])

    assert parent_pids() == {os.getpid(): os.getppid()}

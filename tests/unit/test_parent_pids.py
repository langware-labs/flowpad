"""One process that may not be read does not hide every other process's parent (FLOWPAD-2448)."""

import os

import psutil
import pytest

from flow_sdk.utils.process_tree import parent_pids


class _Unreadable:
    pid = 999_999_999

    def ppid(self) -> int:
        raise psutil.AccessDenied(self.pid)


def _denied() -> dict[int, int]:
    raise psutil.AccessDenied(_Unreadable.pid)


@pytest.mark.parametrize("map_is_there", [True, False])
def test_a_process_that_cannot_be_read_is_left_out(monkeypatch, map_is_there: bool) -> None:
    if map_is_there:
        monkeypatch.setattr(psutil, "_ppid_map", _denied)
    else:
        monkeypatch.delattr(psutil, "_ppid_map")
    # two processes only: on Windows each answer reads the whole table
    monkeypatch.setattr(psutil, "process_iter", lambda: [_Unreadable(), psutil.Process(os.getpid())])

    assert parent_pids() == {os.getpid(): os.getppid()}

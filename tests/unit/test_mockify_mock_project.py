"""The mockify mock project (skill script `mock_project.py`): `ensure` reads the rows only to carry them across a move."""

import importlib.util
import sys
from pathlib import Path

import pytest

from flow_sdk import local_client

_SCRIPTS = Path(__file__).parents[2] / "flow_sdk/system_projects/flowpad_assistant/.claude/skills/mockify/scripts"
sys.path.insert(0, str(_SCRIPTS))
_spec = importlib.util.spec_from_file_location("mockify_mock_project", _SCRIPTS / "mock_project.py")
mp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mp)
sys.path.remove(str(_SCRIPTS))


def test_no_rows_are_read_when_the_namespace_did_not_move(tmp_path):
    """Every `ensure` read all three datasets whole -- 222 MB of screenshots from mock-build -- to carry nothing.
    No instance runs here, so a read raises ``NotRunning``."""
    assert mp.carry_rows(tmp_path, {}, "mocks_a", "mocks_a") == 0
    with pytest.raises(local_client.NotRunning):                      # a move still reads what is there now
        mp.carry_rows(tmp_path, {"mocks": [{"key": "m", "input": {}}]}, "mocks_a", "mocks_b")

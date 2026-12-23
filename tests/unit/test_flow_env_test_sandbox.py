"""A process Flowpad spawns under the ``test`` instance shares the parent's sandbox.

Without it the child mints ``flowpad-test-<its pid>``, and what a worker writes there
(the markdown_index file summaries) is never seen by the process that spawned it.
"""

import os
import subprocess
import sys

from flow_sdk.core.compute.exec import flow_env
from flow_sdk.fs_store.operations.markdown_index import file_summaries_dir
from flow_sdk.instance_settings import reset_instance_settings


def test_a_spawned_child_resolves_the_parents_file_summaries_dir(monkeypatch):
    monkeypatch.setenv("FLOW_INSTANCE", "test")
    monkeypatch.delenv("FLOWPAD_TEST_SANDBOX", raising=False)
    reset_instance_settings()
    env = {**os.environ, **flow_env()}
    env.pop("PYTEST_CURRENT_TEST", None)  # a worker is not a pytest process
    code = (
        "from flow_sdk.fs_store.operations.markdown_index import file_summaries_dir;"
        "print(file_summaries_dir('an-entity'))"
    )

    child = subprocess.check_output([sys.executable, "-c", code], env=env, text=True)

    assert child.strip().splitlines()[-1] == str(file_summaries_dir("an-entity"))

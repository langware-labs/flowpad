#!/usr/bin/env python3
"""A disposable backend whose ``claude`` is ``bin/fake_claude.py``. Runs in the foreground.

    python start_backend.py --flow-home <empty dir> --be-port 6111

Capability discovery reads the machine's PATH, where a real ``claude`` comes first, so the harness
value is pinned to the fake one before the server starts. The cookie gate is off, as in CI's e2e run.
"""

from __future__ import annotations

import argparse
import os
import runpy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[3]


def pin_fake_claude() -> None:
    from flow_sdk.core.capabilities import discovery
    from flow_sdk.core.capabilities.registry import CliCapabilityRunner, get_capability_registry

    fake = str(HERE / "bin" / ("claude.cmd" if sys.platform == "win32" else "claude"))
    store = discovery.set_capability_value

    def store_pinned(value: discovery.CapabilityValue) -> None:
        runner = get_capability_registry().get(value.kind)
        if isinstance(runner, CliCapabilityRunner) and runner.executable == "claude":
            value = runner.value_from_executable_path(fake, source="the e2e fake")
        store(value)

    discovery.set_capability_value = store_pinned


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--flow-home", required=True)
    parser.add_argument("--be-port", type=int, required=True)
    args = parser.parse_args()
    home = Path(args.flow_home).resolve()
    home.mkdir(parents=True, exist_ok=True)

    from cryptography.fernet import Fernet

    os.environ.update(
        FLOW_INSTANCE="e2e-subagents",
        FLOW_HOME=str(home),
        CLAUDE_CONFIG_DIR=str(home / "claude"),
        SOD_ENC_KEY=Fernet.generate_key().decode(),
        LOCAL_SERVER_PORT=str(args.be_port),
        MINIHUB_RELOAD="False",
        FLOWPAD_SKIP_DOTENV="true",
        FLOWPAD_SKIP_LOCK="true",
        FLOWPAD_SKIP_FIRST_RUN_SETUP="true",
        FLOWPAD_COOKIE_GATE="off",
        FAKE_CLAUDE_PYTHON=sys.executable,
    )
    sys.path.insert(0, str(REPO_ROOT))
    os.chdir(REPO_ROOT)
    pin_fake_claude()
    runpy.run_module("flow_sdk.server.run", run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main()

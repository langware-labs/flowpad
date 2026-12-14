#!/usr/bin/env python3
"""A disposable backend that runs the machine's real ``claude`` CLI. Runs in the foreground.

    python start_backend.py --flow-home <empty dir> --be-port 6111

``claude`` is the one on PATH, signed in with the machine's own Claude login (``~/.claude``).
The cookie gate is off, as in CI's e2e run.
"""

from __future__ import annotations

import argparse
import os
import runpy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[3]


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
        SOD_ENC_KEY=Fernet.generate_key().decode(),
        LOCAL_SERVER_PORT=str(args.be_port),
        MINIHUB_RELOAD="False",
        FLOWPAD_SKIP_DOTENV="true",
        FLOWPAD_SKIP_LOCK="true",
        FLOWPAD_SKIP_FIRST_RUN_SETUP="true",
        FLOWPAD_COOKIE_GATE="off",
    )
    sys.path.insert(0, str(REPO_ROOT))
    os.chdir(REPO_ROOT)
    runpy.run_module("flow_sdk.server.run", run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main()

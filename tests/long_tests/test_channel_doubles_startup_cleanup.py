"""Regression test: ``tests/e2e/channel_doubles.py`` exits cleanly on startup failure.

When ``Doubles.start()`` fails after entering a channel ``Double`` (for example,
``credentials/save`` returns HTTP 400 because the vault is not enabled), ``doubles.stop()``
must still run so ``local_http_server`` shuts down before interpreter finalization.
Otherwise Python deadlocks in ``ThreadingHTTPServer.shutdown()`` during ``Py_FinalizeEx()``
until the caller kills the process (SIGTERM / exit 143).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from flow_sdk.sources.testing.http import local_http_server

REPO_ROOT = Path(__file__).resolve().parents[2]


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.channel_doubles_cleanup.rules: FAILING? read this tag's rules
#       before editing
# flowpad:endcapsule tag
def test_channel_doubles_exits_promptly_when_credentials_save_fails() -> None:
    def respond(path: str, headers) -> tuple[int, bytes, dict]:
        if path.endswith("/credentials/status"):
            return 200, json.dumps({"data": {"credentials": []}}).encode(), {"Content-Type": "application/json"}
        if path.endswith("/credentials/save"):
            payload = {"status": "FAIL", "message": "The encrypted vault is not enabled on this machine."}
            return 400, json.dumps(payload).encode(), {"Content-Type": "application/json"}
        return 404, b"{}", {"Content-Type": "application/json"}

    with local_http_server(respond) as backend_url:
        proc = subprocess.Popen(
            [
                sys.executable,
                str(REPO_ROOT / "tests/e2e/channel_doubles.py"),
                "--backend",
                backend_url,
                "--channels",
                "slack",
            ],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            _stdout, stderr = proc.communicate(timeout=15)
        except subprocess.TimeoutExpired as exc:
            proc.terminate()
            try:
                _stdout, stderr = proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                _stdout, stderr = proc.communicate()
            raise AssertionError(
                f"channel_doubles.py hung after startup failure instead of shutting down its doubles:\n{stderr}"
            ) from exc

    assert proc.returncode != 0
    assert "400 Bad Request" in stderr

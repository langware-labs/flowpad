"""Cold boot of ``flow_sdk.server.run`` stays under the health-check budget
without stalling the event loop.

Spawning ``python -m flow_sdk.server.run`` is wall-clock-bound by design, so
this test lives in ``tests/long_tests/``. It drives the real server entrypoint
with no mocks and verifies both halves of the cold-boot contract:

1. ``GET /health/status`` answers 200 within 10s with zero ``[loop_stall]``
   warnings in the boot log (pre-bind lifespan must not block on synchronous
   schema generation or crowd the loop with background warmers before bind).
2. ``GET /api/v1/graph/bootstrap`` lazily initializes and returns populated
   ``types`` on first request, also without stalling the event loop.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.server_cold_boot.rules: FAILING? keep flow_sdk.server.run cold
#       boot under 10s with zero loop_stall before editing
# flowpad:endcapsule tag
def test_cold_boot_reaches_health_under_budget_without_loop_stall(tmp_path: Path):
    """Real ``python -m flow_sdk.server.run`` answers /health/status within 10s,
    emits zero [loop_stall] warnings during startup, and lazily serves
    /api/v1/graph/bootstrap with populated types without stalling the loop."""
    port = _free_port()
    env = {
        **os.environ,
        "FLOW_INSTANCE": f"cold-boot-{uuid.uuid4().hex[:8]}",
        "FLOW_HOME": str(tmp_path / "flow-home"),
        "LOCAL_SERVER_PORT": str(port),
        "MINIHUB_HOST": "127.0.0.1",
        "MINIHUB_RELOAD": "False",
        "FLOWPAD_SKIP_DOTENV": "true",
        "FLOWPAD_NO_OPEN_BROWSER": "1",
    }
    log = tmp_path / "server.log"
    t0 = time.monotonic()
    with log.open("ab") as sink:
        proc = subprocess.Popen(
            [sys.executable, "-u", "-m", "flow_sdk.server.run"],
            env=env,
            stdout=sink,
            stderr=sink,
        )

    ready_s: float | None = None
    boot_text = ""
    bootstrap_types_count = 0
    try:
        # Poll up to 25s so a slow boot still records the actual boot time and
        # startup log (including any [loop_stall] warnings) for the assertion.
        deadline = t0 + 25.0
        while time.monotonic() < deadline and proc.poll() is None:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health/status", timeout=1) as resp:
                    if resp.status == 200:
                        ready_s = time.monotonic() - t0
                        boot_text = log.read_text(encoding="utf-8", errors="replace")
                        break
            except OSError:
                time.sleep(0.1)

        if ready_s is not None:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/graph/bootstrap", timeout=15) as resp:
                assert resp.status == 200
                payload = json.loads(resp.read().decode("utf-8"))
                data = payload.get("data", payload)
                bootstrap_types_count = len(data.get("types") or [])
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)

    text = log.read_text(encoding="utf-8", errors="replace")
    boot_stalls = [line for line in (boot_text or text).splitlines() if "[loop_stall]" in line]

    assert ready_s is not None, f"backend never answered /health/status within 25s:\n{text[-2000:]}"
    assert ready_s < 10.0, (
        f"cold boot took {ready_s:.2f}s (>= 10.0s budget); boot_stalls={len(boot_stalls)}"
    )
    assert not boot_stalls, "event loop stalled during cold boot:\n" + "\n".join(boot_stalls[:5])
    assert bootstrap_types_count > 50, f"lazy /api/v1/graph/bootstrap returned only {bootstrap_types_count} types"

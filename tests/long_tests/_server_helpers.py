"""Shared helpers for long tests that drive a backend over HTTP: a subprocess
server's environment and readiness wait, and the print-mode process a
dedicated instance creates for a headless turn."""
from __future__ import annotations

import asyncio
import os
import time

import httpx
import pytest

from flow_sdk.builtin.agentic_process.model_tiers import ModelTier

# No hardcoded default: a long/e2e test must NEVER silently target the main
# dev backend (its loaded DB makes createProcess pathologically slow and the
# port is environment-specific). Require an explicit dedicated-instance URL;
# the fixture skips with a clear message when it is unset.
HUB_URL = os.environ.get("FLOWPAD_HUB_URL")


def server_env(port: int, db_path: str) -> dict:
    """Build an environment dict for the server subprocess."""
    env = os.environ.copy()
    env["SQLITE_DATABASE_PATH"] = db_path
    env["MINIHUB_HOST"] = "127.0.0.1"
    env["LOCAL_SERVER_PORT"] = str(port)
    env["FLOWPAD_SKIP_LOCK"] = "true"  # bypass singleton guard when dev server is running
    env["FLOWPAD_SKIP_DOTENV"] = "true"  # .env.local must not override the Popen-set port and DB path
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    env["PYTHONPATH"] = f"{repo_root}{os.pathsep}{env.get('PYTHONPATH', '')}"
    return env


async def wait_for_server(base_url: str, timeout: float = 30.0) -> None:
    """Poll GET /health/status until 200 or timeout."""
    deadline = time.monotonic() + timeout
    async with httpx.AsyncClient() as client:
        while time.monotonic() < deadline:
            try:
                resp = await client.get(f"{base_url}/health/status")
                if resp.status_code == 200:
                    return
            except httpx.ConnectError:
                pass
            await asyncio.sleep(0.2)
    raise TimeoutError(f"Server at {base_url} did not become ready within {timeout}s")


@pytest.fixture
async def hub_and_node():
    """Yields (httpx.AsyncClient, compute_node_id). Skips if hub isn't reachable."""
    if not HUB_URL:
        pytest.skip(
            "FLOWPAD_HUB_URL not set — point this e2e test at a DEDICATED instance "
            "(scripts/instance_ctl.sh launch <name>), never the main dev backend."
        )
    client = httpx.AsyncClient(base_url=HUB_URL, timeout=httpx.Timeout(10.0, read=120.0))
    try:
        try:
            r = await client.get("/api/v1/graph/bootstrap", params={"domain": "localhost"})
        except httpx.ConnectError:
            await client.aclose()
            pytest.skip(f"hub not reachable at {HUB_URL}")
        if r.status_code != 200:
            await client.aclose()
            pytest.skip(f"hub bootstrap {r.status_code}")
        data = r.json().get("data") or {}
        node = data.get("default_compute_node") or {}
        cnid = node.get("id")
        if not cnid:
            await client.aclose()
            pytest.skip("no default compute node in bootstrap")
        yield client, cnid
    finally:
        await client.aclose()


async def create_print_mode_process(hub_client, compute_node_id: str, workdir: str) -> str:
    body = {
        "context": {
            "workdir": workdir,
            "output_format": "stream-json",
            "permission_mode": "bypassPermissions",
            "model": ModelTier.SM.value,
        },
        "visible": False,
        # Headless print-mode transport — the vibe chat's exact configuration
        # (`useStartVibeSession` passes pty_mode=False).
        "pty_mode": False,
    }
    r = await hub_client.post(
        f"/api/v1/graph/compute_node/{compute_node_id}/createProcess",
        json=body,
    )
    assert r.status_code == 200, f"createProcess {r.status_code}: {r.text[:500]}"
    payload = r.json()
    proc = payload.get("data") or payload
    pid = proc.get("id")
    assert pid, f"no process id in payload: {payload}"
    return pid

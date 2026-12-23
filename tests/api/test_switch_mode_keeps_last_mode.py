"""Switching a live terminal session to chat must not undo the mode the user picked.

A revision-checked layout transition updates last_mode while the worker
exits the PTY. Its stale process snapshot must not overwrite that choice.
"""

import asyncio
import json

import pytest

from flow_sdk.responses.response import ApiResponse
from flow_sdk.tags.bus import on_tag

pytestmark = pytest.mark.usefixtures("usable_claude_source")


async def _live_process(client) -> str:
    bootstrap = await client.get("/api/v1/graph/bootstrap")
    node_id = bootstrap.json()["data"]["default_compute_node"]["id"]
    resp = await client.post(
        f"/api/v1/graph/compute_node/{node_id}/createProcess",
        json={"context": {"compute_node_id": f"compute_node-{node_id}"}, "visible": True},
    )
    assert resp.status_code == 200, resp.text
    return ApiResponse(**resp.json()).data["id"]


async def _entity(client, base: str) -> dict:
    resp = await client.get(base)
    assert resp.status_code == 200, resp.text
    return ApiResponse(**resp.json()).data


@pytest.mark.asyncio
async def test_switch_to_chat_keeps_the_mode_the_user_picked(bootstrapped_client):
    client = bootstrapped_client
    pid = await _live_process(client)
    base = f"/api/v1/graph/agentic_process/{pid}"
    resp = await client.post("/api/v1/graph/tab/new_tab", json={
        "pointer": json.dumps({"viewType": "shell", "pointer": f"agentic_process-{pid}"}),
        "session_mode": "advanced", "target_type": "agentic_process", "target_id": pid,
    })
    assert resp.status_code == 200, resp.text
    entity = await _entity(client, base)
    assert entity["status"] == "ready" and entity["pty_mode"] is True, entity

    tab = next(row for row in resp.json()["data"]["tabs"] if row["target_id"] == pid)

    updates: asyncio.Queue[None] = asyncio.Queue()
    off = on_tag("entity.updated", lambda _e: updates.put_nowait(None), target=f"agentic_process:{pid}")
    try:
        switch = asyncio.create_task(client.post(f"{base}/switch-mode", json={"mode": "cli"}))
        while (await _entity(client, base))["status"] != "closing":
            await updates.get()
        resp = await client.post(f"/api/v1/graph/tab/{tab['id']}/transition", json={
            "mode": "standard", "intent": "switch", "expected_revision": tab["workspace_revision"],
        })
        assert resp.status_code == 200, resp.text
        saved = next(row for row in resp.json()["data"]["tabs"] if row["id"] == tab["id"])
        assert saved["session_mode"] == "standard" and saved["workspace_revision"] == tab["workspace_revision"] + 1
        assert (await switch).status_code == 200
    finally:
        off()

    stale = await client.post(f"/api/v1/graph/tab/{tab['id']}/transition", json={
        "mode": "vibe", "intent": "switch", "expected_revision": tab["workspace_revision"],
    })
    assert stale.status_code == 409, stale.text
    after = await _entity(client, base)
    assert after["pty_mode"] is False, after
    assert after["last_mode"] == "standard", f"switch-mode clobbered the user's mode: {after['last_mode']!r}"

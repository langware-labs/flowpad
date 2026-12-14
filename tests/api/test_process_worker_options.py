"""Verify createProcess persists launch settings before either transport starts."""

import pytest

from flow_sdk.flowpad_types.vendors import vendor_for
from tests.api.conftest import _seed_usable_worker_source, default_compute_node_id, get_agentic_process
from tests.utils.harness_installed import declare_harnesses_installed


@pytest.fixture(params=["codex", "claude_code", "copilot"])
async def worker(request, monkeypatch):
    declare_harnesses_installed(monkeypatch)
    capability, previous = await _seed_usable_worker_source(vendor_for(request.param).key)
    try:
        yield request.param
    finally:
        capability.login_state, capability.login_message = previous
        await capability.save(notify=False)


@pytest.mark.parametrize("pty_mode", [False, True])
@pytest.mark.parametrize("effort", [None, "high"])
async def test_create_process_keeps_effort(client, bootstrap_payload, worker, pty_mode, effort):
    context = {"worker_type": worker, "model": "md"}
    if effort:
        context["effort"] = effort
    node = default_compute_node_id(bootstrap_payload)
    response = await client.post(
        f"/api/v1/graph/compute_node/{node}/createProcess",
        json={"context": context, "visible": False, "pty_mode": pty_mode},
    )
    assert response.status_code == 200, response.text
    saved = await get_agentic_process(client, response.json()["data"]["id"])
    assert saved["cli_config"]["model"] == "md"
    assert saved["cli_config"].get("effort") == effort
    if worker == "codex" and effort is None:
        assert "effort" not in saved["cli_config"]
    assert "effort" not in saved["context_data"]

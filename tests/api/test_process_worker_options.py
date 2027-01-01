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


async def test_create_process_stamps_what_a_link_is_for(client, bootstrap_payload, worker):
    """The link's data is saved with the row: a later share-context is lost to the starting worker's own save."""
    message = "flow_message-6f1f0c0e-5d0b-4c55-9f0e-3a1f6f0d2b11"
    response = await client.post(
        f"/api/v1/graph/compute_node/{default_compute_node_id(bootstrap_payload)}/createProcess",
        json={
            "context": {
                "worker_type": worker,
                "shared_context_entities": [message],
                "shared_context_entity_data": {message: {"role": "automate"}},
            },
            "visible": False,
            "pty_mode": False,
        },
    )
    assert response.status_code == 200, response.text
    saved = await get_agentic_process(client, response.json()["data"]["id"])
    assert message in saved["shared_context_entities"]
    assert saved["shared_context_entity_data"][message]["role"] == "automate"

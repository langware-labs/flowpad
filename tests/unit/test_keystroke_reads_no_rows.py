"""A terminal keystroke does not pay for database reads.

A key is the one message sent dozens of times a second. It used to read its compute
node's row twice — once to decide "hub or here" (an answer the row could not change),
once to load the target — 1.4ms of a 1.6ms message, so eight busy terminals queued
behind each other and a fast burst fell a second behind.
"""

import uuid

import pytest

from flow_sdk.builtin.faas.compute_node import ComputeNode
from flow_sdk.server.routes import ws_rest
from flow_sdk.server.routes._hub_reflect import Route, decide

pytestmark = pytest.mark.timeout(10)

NODE = str(uuid.uuid4())


def _message(sub_path: str, shell: str = "shell-1") -> dict:
    return {
        "message_type": "rest_api_msg",
        "message_id": str(uuid.uuid4()),
        "method": "POST",
        "target_typeid": {"type": "compute_node", "id": NODE},
        "action": "terminal-command",
        "sub_path": sub_path,
        "body": {"shell_id": shell, "data": "a"},
    }


@pytest.fixture()
def reads(monkeypatch):
    """How many times the node's row was read."""
    seen: list[str] = []
    node = ComputeNode(id=NODE, name="n")

    async def get_by_id(cls, entity_id, *a, **k):
        seen.append(entity_id)
        return node

    monkeypatch.setattr(ComputeNode, "get_by_id", classmethod(get_by_id))
    return seen


async def test_a_call_answered_here_whatever_the_row_says_does_not_read_it(reads):
    route, _, entity = await decide("POST", f"/api/v1/graph/compute_node/{NODE}/terminal-command/input", False)
    assert (route, entity, reads) == (Route.LOCAL, None, [])
    # An fs call still reads it: a git-backed remote asset's files are the hub's.
    await decide("GET", f"/api/v1/graph/compute_node/{NODE}/fs/x", False)
    assert len(reads) == 1


async def test_a_terminal_reads_its_node_once_for_all_its_keys(reads):
    for _ in range(3):
        await ws_rest.setup_rest_context("conn-1", _message("input"))
    assert len(reads) == 1
    await ws_rest.setup_rest_context("conn-1", _message("resize"))
    assert len(reads) == 2, "only keystrokes reuse the node"
    ws_rest.forget_keystroke_nodes("conn-1")  # the connection ended (a failed key drops it the same way)
    await ws_rest.setup_rest_context("conn-1", _message("input"))
    assert len(reads) == 3

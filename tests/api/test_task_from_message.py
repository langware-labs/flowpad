""" "Task it" — a conversation message made a task (``Task.fromMessage`` in the TS SDK).

The UI creates a plain task whose shared context names its conversation and the message it was made
from. Each entry is mirrored as a context edge, and the conversation finds its tasks with ONE edge query.
"""

from __future__ import annotations

import json
import uuid

import pytest

from flow_sdk.builtin.task import Task
from flow_sdk.db.drivers.query import EdgeTest, QueryFilter
from tests.unit._project_names import unique_project_name

pytestmark = pytest.mark.asyncio

GRAPH = "/api/v1/graph"


async def test_a_message_task_keeps_its_message_and_is_found_by_its_conversation(bootstrapped_client):
    conv, message = str(uuid.uuid4()), str(uuid.uuid4())
    resp = await bootstrapped_client.post(
        f"{GRAPH}/task",
        json={
            "type": "task",
            "title": "Render HTML in machine output",
            "assignee": "owner@x.com",
            "shared_context_entities": [f"conversation-{conv}", f"flow_message-{message}"],
        },
    )
    assert resp.status_code == 200, resp.text
    task_id = resp.json()["data"]["id"]

    row = await Task.get_one({"id": task_id})
    assert (row.conversation_id, row.message_id) == (conv, message)

    found = await Task.of_conversation(conv)
    assert [(t.id, t.message_id) for t in found] == [(task_id, message)], "the bubble's one query"
    assert await Task.of_conversation(str(uuid.uuid4())) == []

    # The same query over the wire, as the UI sends it.
    edge = {"op": "$EDGE", "operands": ["context", "shared", "out", f"conversation-{conv}"]}
    listed = await bootstrapped_client.get(f"{GRAPH}/task", params={"filter": json.dumps({"match": edge})})
    assert listed.status_code == 200, listed.text
    assert [t["id"] for t in listed.json()["data"]] == [task_id]
    bad = await bootstrapped_client.get(
        f"{GRAPH}/task", params={"filter": json.dumps({"match": {"op": "$EDGE", "operands": ["context", "x' OR 1=1", "out", f"conversation-{conv}"]}})}
    )
    assert bad.status_code >= 400 or bad.json().get("status") != "success", bad.text


async def test_a_message_makes_one_task_however_often_it_is_asked(bootstrapped_client, tmp_path):
    """One message, at most one task — on the server, not only in the bubble: a second create for
    the same message (a double click, a second tab, Send racing the bubble) answers with the first
    task, whether the create is standalone or addressed under a project."""
    project = await bootstrapped_client.post(
        "/api/v1/graph/project",
        json={"name": unique_project_name("task-it"), "fs_storage_mount_path": str(tmp_path)},
    )
    assert project.status_code == 200, project.text
    pid = project.json()["data"]["id"]

    message = str(uuid.uuid4())
    ask = {"type": "task", "title": "Ship it", "shared_context_entities": [f"conversation-{uuid.uuid4()}", f"flow_message-{message}"]}
    ids = []
    for url in (f"{GRAPH}/project/{pid}/task", f"{GRAPH}/project/{pid}/task", f"{GRAPH}/task"):
        resp = await bootstrapped_client.post(url, json=ask)
        assert resp.status_code == 200, resp.text
        ids.append(resp.json()["data"]["id"])

    assert len(set(ids)) == 1, ids
    assert len(await Task.get_all(QueryFilter(match=EdgeTest.match(f"flow_message-{message}")))) == 1

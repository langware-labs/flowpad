"""Journey engine — guided_step park/resume lifecycle on the GraphWorkflowManager.

A guided_step parks the run (keeps it alive via `suspended`) instead of spawning
a worker; the frontend injects the node's `done` to release + route it onward.
No LLM, no frontend — just the engine contract the User Journey feature rides on.
"""
import asyncio
import json
from pathlib import Path

from flow_sdk.builtin.graph_workflow_run import GraphWorkflowRun, RunStatus
from flow_sdk.builtin.journey import Journey
from flow_sdk.graph_workflow_manager import GraphWorkflowManager
from tests.pytest_plugin import async_context

REPO = Path(__file__).resolve().parents[2]


async def _until(cond, what="condition"):
    for _ in range(600):
        if cond():
            return
        await asyncio.sleep(0.005)
    raise AssertionError(f"never reached: {what}")


def _step(node_id, name=""):
    return {
        "id": node_id, "node_type": "guided_step", "name": name or node_id,
        "node_data": {
            "status_line": f"Waiting at {node_id}",
            "present": {"dock": {"kind": "asset_editor", "vfs": f"{node_id}.html"}},
            "waitFor": [{"event": {"tag": "app.route.loaded"}}],
        },
    }


def _edge(eid, src, event, dst):
    return {"id": eid, "from": {"node": src, "event": event}, "to": {"node": dst}}


async def _make_journey(tmp_path, nodes, edges):
    journey = Journey(name="test-journey", asset_ref=str(tmp_path / "test-journey"))
    await journey.save()
    doc = {"version": 1, "id": journey.id, "name": "t", "enabled": True,
           "nodes": nodes, "edges": edges}
    (tmp_path / "test-journey" / "graph.json").write_text(json.dumps(doc), encoding="utf-8")
    return journey


@async_context
async def test_guided_step_parks_and_advances(tmp_path):
    journey = await _make_journey(
        tmp_path,
        [_step("s1"), _step("s2")],
        [_edge("e1", "s1", "done", "s2")],
    )
    fm = GraphWorkflowManager()

    # Arm: deliver directly to s1 → the run PARKS (alive, suspended, not sunk).
    fe = await fm.inject(journey.id, "start", target_node="s1")
    assert fe is not None
    run_id = fe.execution_id
    await _until(lambda: run_id in fm._runs and fm._runs[run_id].suspended == 1, "parked at s1")
    assert fm._runs[run_id].suspended_nodes == {"s1"}
    assert run_id in fm.live_run_ids()  # a parked run stays alive

    # Advance s1: inject its `done` → releases s1, routes to s2 → parks at s2.
    await fm.inject(journey.id, "done", execution_id=run_id, source_node="s1")
    await _until(lambda: fm._runs.get(run_id) and fm._runs[run_id].suspended_nodes == {"s2"},
                 "parked at s2")
    assert run_id in fm.live_run_ids()

    # Advance s2 (terminal): no onward edge → run finalizes cleanly.
    await fm.inject(journey.id, "done", execution_id=run_id, source_node="s2")
    await _until(lambda: not fm.live_run_ids(), "run finalized")
    row = await GraphWorkflowRun.get_by_id(run_id)
    assert row is not None and row.status == RunStatus.COMPLETE.value


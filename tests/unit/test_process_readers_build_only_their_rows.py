"""A busy machine has thousands of processes: a reader of a few of them builds those few, not all."""
from __future__ import annotations

import uuid

import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process import agentic_process as ap_module
from flow_sdk.builtin.faas import compute_node as compute_node_module
from flow_sdk.builtin.faas.compute_node import ComputeNode
from flow_sdk.builtin.project import Project

# do not increase timeout without approval
pytestmark = pytest.mark.timeout(30)


async def _process(**fields) -> AgenticProcess:
    process = AgenticProcess(id=str(uuid.uuid4()), **fields)
    await process.save(notify=False)
    return process


async def _session_to_resume(monkeypatch, _tmp_path):
    """A fork of a fork: up the chain to the one session with a transcript."""
    root, middle, leaf = (str(uuid.uuid4()) for _ in range(3))
    await _process(session_id=middle, context_data={"resume_session_id": root})
    last = await _process(session_id=leaf, context_data={"resume_session_id": middle})
    monkeypatch.setattr(ap_module, "get_claude_session", lambda sid, **_: object() if sid == root else None)
    return lambda: last._find_resumable_session(leaf), root


async def _orphans_of_a_project(monkeypatch, tmp_path):
    """The process of a deleted project gets the project its folder is recovered as."""
    gone, folder = str(uuid.uuid4()), tmp_path / "orphaned"
    folder.mkdir()
    orphan = await _process(project_id=gone, workdir=str(folder))

    class Request:
        async def get_post_data(self):
            return {"dangling_id": gone}

    monkeypatch.setattr(compute_node_module, "get_current_request_info", Request)

    async def read():
        answer = await ComputeNode(id=str(uuid.uuid4()), name="here")._recover_orphaned_project()
        kept = await Project.get_by_id((await AgenticProcess.get_by_id(orphan.id)).project_id)
        return answer.data["rebound"], str(kept.id) == answer.data["project"]["id"]

    return read, (1, True)


@pytest.mark.asyncio
@pytest.mark.parametrize("caller", [_session_to_resume, _orphans_of_a_project])
async def test_a_reader_builds_only_the_processes_it_is_about(initialize_test_db, monkeypatch, tmp_path, caller) -> None:
    others = {(await _process(session_id=str(uuid.uuid4()), status="closed")).id for _ in range(5)}
    read, expected = await caller(monkeypatch, tmp_path)
    built, get_all = set(), AgenticProcess.get_all

    async def counted(*args, **kwargs):
        rows = await get_all(*args, **kwargs)
        built.update(row.id for row in rows)
        return rows

    monkeypatch.setattr(AgenticProcess, "get_all", counted)
    assert await read() == expected
    assert built and not built & others

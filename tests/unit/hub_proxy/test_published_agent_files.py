"""A published agent's files on this desk, through the real desktop server and a real echo hub.

Both seen on staging with a published agent (2026-12-07/08):
- opening its page sent ``fs/watch`` to the hub, which refuses it (500) — a watch names THIS
  desk's socket, which the hub has never seen;
- the page's agent list (``GET agent`` with Hub-Reflect) folded the hub's older row into the
  desk's and rewrote ``agent.json`` from it, dropping a requirement the author had added.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import httpx
import pytest

from tests.unit.agent._seed import seed_agent, seed_project

REFLECT = {"Hub-Reflect": "true"}
GCP_KEY = {"kind": "variable", "name": "GCP_MONITOR_SA_KEY"}
GCLOUD = {"kind": "tool", "name": "gcloud"}


async def _published_agent(tmp_path: Path, requirements: list):
    from flow_sdk.fs_store.origin.hub_repo_origin import HubRepoOrigin

    project = await seed_project(tmp_path / f"p-{uuid.uuid4().hex[:8]}")
    agent = await seed_agent(Path(project.fs_storage_mount_path), "cloud-monitor", project_id=project.id,
                             requirements=requirements)  # fmt: skip
    agent.remote = True
    agent.origin = HubRepoOrigin(rel_path="agentic-assets/agent/cloud-monitor", repo=f"git_repo-{uuid.uuid4()}")
    await agent.save()
    return agent


async def test_watching_a_published_agents_file_stays_on_this_desk(desktop, echo_hub, tmp_path):
    agent = await _published_agent(tmp_path, [GCP_KEY])
    path = f"/api/v1/graph/agent/{agent.id}/fs/watch/agent.json"
    async with httpx.AsyncClient(base_url=desktop, timeout=20) as c:
        r = await c.post(path, json={"connection_id": str(uuid.uuid4())})
    assert r.status_code == 200, r.text  # watched here, where the file is
    assert [x.raw_path for x in echo_hub.received if "/fs/watch" in x.raw_path] == []


async def test_an_older_hub_row_in_an_agent_list_does_not_rewrite_the_authors_file(desktop, echo_hub, tmp_path):
    """The desk's row and file both carry the new requirement; the hub's row does not have it yet."""
    agent = await _published_agent(tmp_path, [GCP_KEY, GCLOUD])
    main = Path(agent.asset_ref) / "agent.json"

    hub_row = {"id": agent.id, "type": "agent", "name": agent.name, "title": "Cloud monitor (hub)",
               "requirements": [GCP_KEY]}  # fmt: skip
    async with httpx.AsyncClient(base_url=desktop, timeout=20) as c:
        r = await c.get("/api/v1/graph/agent", params={"expand": "permissions"},
                        headers={**REFLECT, "x-echo-mode": "answer", "x-echo-answer": json.dumps([hub_row])})  # fmt: skip
    assert r.status_code == 200
    assert GCLOUD in [{k: q.get(k) for k in ("kind", "name")} for q in json.loads(main.read_text())["requirements"]]


async def test_saving_a_published_agent_still_writes_its_file(desktop, echo_hub, tmp_path):
    """The save goes to the hub, and its answer is what lands here — unlike a read, it must reach ``agent.json``."""
    agent = await _published_agent(tmp_path, [GCP_KEY])
    answer = {"id": agent.id, "type": "agent", "name": agent.name, "description": "Edited"}
    async with httpx.AsyncClient(base_url=desktop, timeout=20) as c:
        r = await c.put(f"/api/v1/graph/agent/{agent.id}", json={"description": "Edited"},
                        headers={**REFLECT, "x-echo-mode": "answer", "x-echo-answer": json.dumps(answer)})  # fmt: skip
    assert r.status_code == 200
    assert json.loads((Path(agent.asset_ref) / "agent.json").read_text())["description"] == "Edited"


pytestmark = pytest.mark.timeout(60)

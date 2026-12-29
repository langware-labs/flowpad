import json
from pathlib import Path

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.app.actions.membership_sync import MEMBERSHIP_MIRROR_TYPES
from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.project import Project
from flow_sdk.cloud_client.hub_bridge import HubWsBridge
from flow_sdk.schema.type_info import register_all
from flow_sdk.server.routes._hub_reflect import mirror_answer, parse_graph_path
from tests.unit.agent._seed import seed_agent, seed_project

register_all()


@pytest.mark.asyncio
@pytest.mark.parametrize("entity_type", sorted(MEMBERSHIP_MIRROR_TYPES))
async def test_bridge_routes_every_membership_container_assignment(monkeypatch, entity_type):
    bridge = HubWsBridge()
    entity_id = mint_uuid()
    observed = []

    async def capture(op, routed_type, routed_id, data):
        observed.append((op, routed_type, routed_id, data))

    monkeypatch.setattr(bridge, "_handle_membership_container_op", capture)

    payload = {"id": entity_id, "name": "Assigned container"}
    await bridge._on_data_op(
        {
            "op": "create",
            "to_entity": f"{entity_type}-{entity_id}",
            "data": payload,
        }
    )

    assert observed == [("create", entity_type, entity_id, payload)]


@pytest.mark.asyncio
async def test_project_assignment_materializes_and_delete_removes():
    bridge = HubWsBridge()
    project_id = mint_uuid()

    await bridge._on_data_op(
        {
            "op": "create",
            "to_entity": f"project-{project_id}",
            "data": {"id": project_id, "name": "Assigned project"},
        }
    )

    project = await Project.get_one({"id": project_id})
    assert project is not None
    assert project.remote is True

    await bridge._on_data_op(
        {
            "op": "delete",
            "to_entity": f"project-{project_id}",
            "data": {"id": project_id},
        }
    )
    assert await Project.get_one({"id": project_id}) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("entity_type", sorted(MEMBERSHIP_MIRROR_TYPES))
async def test_hub_row_delete_without_payload_removes_the_mirror(entity_type):
    """The hub's row delete sends ``data: null``; the mirror must still go."""
    from flow_sdk.fs_store.schema_registry import SchemaRegistry

    bridge = HubWsBridge()
    entity_id = mint_uuid()
    cls = SchemaRegistry.get_entity_cls(entity_type)

    await bridge._on_data_op(
        {"op": "create", "to_entity": f"{entity_type}-{entity_id}", "data": {"id": entity_id, "name": "Doomed"}}
    )
    assert await cls.get_one({"id": entity_id}) is not None

    await bridge._on_data_op({"op": "delete", "to_entity": f"{entity_type}-{entity_id}", "data": None})
    assert await cls.get_one({"id": entity_id}) is None


async def test_an_agent_a_member_published_brings_its_projects_files(monkeypatch):
    project, agent = mint_uuid(), mint_uuid()
    updated = []
    monkeypatch.setattr(
        Project, "schedule_files_update", classmethod(lambda _cls, project_id: updated.append(project_id))
    )
    row = {"id": agent, "type": "agent", "name": "monitoring", "parent_type_id": f"project-{project}"}

    async def announced(**fields):
        frame = {"op": "child_updated", "to_entity": f"project-{project}", "from_entity": f"agent-{agent}"}
        await HubWsBridge()._on_data_op({**frame, "data": {**row, **fields}})

    await announced()
    assert updated == [], "its files are in no hub repository"
    await announced(git_origin={"kind": "hub_repo", "repo": f"git_repo-{mint_uuid()}", "rel_path": "agent"})
    assert updated == [project]


async def test_an_agent_of_a_project_kept_here_is_never_written_from_its_hub_row(tmp_path, monkeypatch):
    """The hub's row carries the hub's defaults: written here it changed the member's file, or made a second copy
    of a new agent outside the project. Its files bring both."""
    updated = []
    monkeypatch.setattr(Project, "schedule_files_update", classmethod(lambda _cls, _id: updated.append(_id)))
    project = await seed_project(tmp_path / "shared", remote=True)
    agent = await seed_agent(Path(project.fs_storage_mount_path), "monitoring", project_id=project.id)
    document = Path(agent.asset_ref) / "agent.json"
    before = document.read_bytes()

    async def announced(op, agent_id, name):
        origin = {"kind": "hub_repo", "repo": f"git_repo-{mint_uuid()}", "rel_path": f"agentic-assets/agent/{name}"}
        row = {"id": agent_id, "type": "agent", "name": name, "machine_size": "sm", "git_origin": origin}
        frame = {"op": op, "to_entity": str(project.typeid), "from_entity": f"agent-{agent_id}"}
        await HubWsBridge()._on_data_op({**frame, "data": {**row, "parent_type_id": str(project.typeid)}})

    await announced("child_updated", agent.id, "monitoring")
    assert document.read_bytes() == before
    await announced("child_created", new := mint_uuid(), "reporter")
    assert await Agent.get_one({"id": new}) is None
    assert updated == [project.id, project.id]


async def test_reading_an_agent_of_a_project_kept_here_never_writes_the_hubs_older_values(tmp_path):
    """A member's computer published nothing, so only the hub's row says the agent's files come by the repo."""
    project = await seed_project(tmp_path / "shared", remote=True)
    agent = await seed_agent(Path(project.fs_storage_mount_path), "monitoring", project_id=project.id)
    document = Path(agent.asset_ref) / "agent.json"
    before = document.read_bytes()

    origin = {"kind": "hub_repo", "repo": f"git_repo-{mint_uuid()}", "rel_path": "agentic-assets/agent/monitoring"}
    row = {"id": agent.id, "type": "agent", "name": "monitoring", "description": "older", "git_origin": origin}
    path = parse_graph_path(f"/api/v1/graph/agent/{agent.id}")
    await mirror_answer("GET", path, agent, json.dumps({"status": "SUCCESS", "data": row}).encode())

    assert document.read_bytes() == before
    assert (await Agent.get_one({"id": agent.id})).description != "older"

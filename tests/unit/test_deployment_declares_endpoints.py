"""A deployment declares the services it exposes (``Deployment.exposes``); its endpoints serve that.

The declaration is the deployment's own: name, what for (``subkind``), what it speaks, how to tell it is
alive, and — when it is known — how it is served. A declared service no row serves is failing in the
node's health report.
"""

import uuid

import pytest

from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.deployment import Deployment
from flow_sdk.builtin.faas.compute_node import ComputeNode
from flow_sdk.schema.data_spec.service_endpoint_spec import EndpointDeclaration

pytestmark = pytest.mark.asyncio


def declared(name, subkind="service", backend=None, **over):
    return EndpointDeclaration(name=name, subkind=subkind, protocol={"spec_kind": "api.rest"}, backend=backend, **over)


async def _project_id() -> str:
    """A project for the agent: a deployment places a project, its agent the main one."""
    import tempfile
    from pathlib import Path

    from tests.unit.agent._seed import seed_project

    return str((await seed_project(Path(tempfile.mkdtemp()) / "proj")).id)


async def _local_deployment() -> Deployment:
    row = Deployment(name=f"d-{uuid.uuid4().hex[:6]}", parent_type_id=f"project-{uuid.uuid4()}",
                     target={"provider": "local", "scope": "m"})
    await row.save()
    return row


async def test_an_agent_deployment_declares_its_chat():
    agent = await Agent(name=f"decl-{uuid.uuid4().hex[:6]}", worker_type="claude", project_id=await _project_id()).save()

    deployment = await agent.deploy("local")

    assert [(d.name, d.subkind, d.protocol.kind) for d in deployment.exposes] == [("chat", "agent", "api.chat.openai")]


async def test_a_declared_service_nothing_serves_is_failing_in_the_node_report():
    await ComputeNode.get_local()
    deployment = await _local_deployment()
    deployment.exposes = [*deployment.exposes, declared("db", backend=None)]
    await deployment.save()

    report = await (await ComputeNode.get_local()).health_check()

    db = [e for e in report.endpoints if e.name == "db"]
    assert db and db[0].state == "failing" and "not served" in db[0].detail


async def test_a_paused_agent_placement_promises_nothing():
    await ComputeNode.get_local()
    agent = await Agent(name=f"paused-{uuid.uuid4().hex[:6]}", worker_type="claude", project_id=await _project_id()).save()
    deployment = await agent.deploy("local")  # declared chat; not serving

    report = await (await ComputeNode.get_local()).health_check()

    assert deployment.serving is False
    assert not [e for e in report.endpoints if e.name == "chat" and deployment.name in e.detail]

"""An agent's phone number reaches its sessions as ``AGENT_PHONE`` (``apply_worker_secret_env``)."""

from types import SimpleNamespace

import pytest

from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import _agent_phone
from flow_sdk.builtin.deployment import Deployment

AGENT_ID = "11111111-1111-4111-8111-111111111111"


@pytest.mark.parametrize(
    ("target", "deployment_id", "phone", "expected"),
    [
        (f"agent-{AGENT_ID}", None, {"country_code": "+972", "number": "050-000-0000"}, "+972500000000"),
        ("conversation-1", "d1", {"country_code": "972", "number": "500000000"}, "+972500000000"),
        (f"agent-{AGENT_ID}", None, None, None),
        ("project-1", None, {"country_code": "972", "number": "500000000"}, None),
    ],
)
async def test_the_session_of_an_agent_knows_its_phone(monkeypatch, target, deployment_id, phone, expected):
    agent = Agent(id=AGENT_ID, name="desk", phone=phone)

    async def read_agent(_id):
        return agent

    async def read_deployment(_id):
        return SimpleNamespace(main_agent=lambda: read_agent(None))

    monkeypatch.setattr(Agent, "get_by_id", read_agent)
    monkeypatch.setattr(Deployment, "get_by_id", read_deployment)
    process = SimpleNamespace(target_typeid_str=target, deployment_id=deployment_id)
    assert await _agent_phone(process) == expected

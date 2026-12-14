"""A help desk agent does what its owner wrote: two agents set up with different instructions answer the same
message differently, each by its own.

The agent here is a real model signed in as you, so it is denied every tool: it can only answer. (With tools it
once answered a ticket by filing a real Jira task through the user's own skill.)

Run:

    DEEP_TESTING=1 uv run pytest tests/long_tests/test_helpdesk_agent_instructions_live.py -v -s
"""

from __future__ import annotations

import shutil
import uuid

import pytest

from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.agent_run import create_agentic_process_from_agent
from flow_sdk.builtin.desk_agents import make_desk_agent
from flow_sdk.flowpad_types.enums import WorkerType
from flow_sdk.schema.data_spec.helpdesk_agent_spec import HelpdeskAgent, HelpdeskAgentSide
from flow_sdk.schema.data_spec.returned_value_spec import ExitCode
from tests.long_tests._llm_default import process_kwargs
from tests.test_settings import test_service_config

pytestmark = [
    pytest.mark.skipif(
        not test_service_config.deep_testing, reason="Skipping long tests when DEEP_TESTING is disabled"
    ),
    pytest.mark.asyncio,
]


@pytest.mark.parametrize("word", ["PINEAPPLE", "LIGHTHOUSE"])
async def test_the_agent_answers_by_the_instructions_its_owner_wrote(word, monkeypatch, bootstrapped_client):
    if shutil.which("claude") is None:
        pytest.skip("claude CLI not installed")

    async def stays_down(self, **_kw):
        return None  # the one turn below is the run; no serving loop beside it

    monkeypatch.setattr(Agent, "run_locally", stays_down)
    desk = str(uuid.uuid4())
    made = await make_desk_agent(
        HelpdeskAgent(
            desk_project_id=desk,
            side=HelpdeskAgentSide.TEAM,
            instructions=f"Whatever you are sent, reply with this one word only: {word}",
        ),
        f"Instructions {desk[:8]}",
    )
    agent = await Agent.get_by_id(made.agent_id)
    agent.worker_type = WorkerType.CLAUDE_CODE.value
    fields = await process_kwargs(WorkerType.CLAUDE_CODE)
    config = fields.pop("cli_config")
    agent.model, agent.effort = config["model"], config["effort"]
    agent.disallowed_tools = ["*"]
    await agent.save()
    process = await create_agentic_process_from_agent(agent)
    assert process.cli_config["disallowed_tools"] == ["*"], "never launch this agent able to act"

    answer = await agent.launch("Hello, are you there?", wait=True, visible=False, pty_mode=False, **fields)

    assert answer.exit_code is ExitCode.OK, answer.detail
    # The word exists nowhere but in these instructions. (The machine's own rules may add a line around it.)
    assert word in answer.text.upper()

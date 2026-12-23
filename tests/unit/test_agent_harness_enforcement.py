"""An agent's harness settings (worker, model, provider): enforced ones hold everywhere, recommended ones only start
a run. The funding fixtures are the ones in tests/unit/test_llm_source_resolution.py.
"""

from __future__ import annotations

import pytest

from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.agent_places import PlaceError, set_place_override
from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import LLMSourceError
from flow_sdk.schema.data_spec.agent_spec import HarnessField
from tests.unit.test_llm_source_resolution import (  # noqa: F401 — fixtures
    EP1,
    _bind,
    _clean,
    _resolve_source,
    _signed_in,
    _status_facts,
    env,
    harness_installed,
)

pytestmark = pytest.mark.usefixtures("harness_installed", "env")

ALL = list(HarnessField)


async def _agent(name: str, **fields) -> Agent:
    agent = Agent(name=name, system_prompt="Answer.", **fields)
    await agent.save()
    return agent


@pytest.mark.parametrize("enforced", [True, False])
async def test_a_deployment_and_a_run_change_only_what_the_agent_recommends(enforced):
    agent = await _agent(
        f"harness-run-{enforced}", worker_type="claude", model="md", enforced=ALL if enforced else None
    )
    place = await agent.local_deployment()
    place.main_agent_overrides = {"model": "sm"}

    process = await place.create_process("", worker_type="codex")
    process.cli_config = {**process.cli_config, "model": "lg"}  # the person picks another size in the session
    await process.save()

    assert process.worker_type == ("claude_code" if enforced else "codex")
    assert process.cli_config["model"] == ("md" if enforced else "lg")


async def test_a_deployment_cannot_override_what_the_agent_enforces():
    agent = await _agent("harness-place", worker_type="claude", model="md", enforced=["model"])
    place = await agent.deploy("local")
    with pytest.raises(PlaceError, match="enforces its model"):
        await set_place_override(agent, place.id, "model", "sm")
    await set_place_override(agent, place.id, "effort", "low")  # not enforced: still the deployment's to set


async def test_a_worker_that_cannot_call_the_provider_is_refused_on_save():
    with pytest.raises(ValueError, match="codex cannot run on anthropic models"):
        await _agent("harness-pair", worker_type="codex", provider="anthropic")


def _run_as(provider: str, *, enforced: bool, worker: str = "claude_code") -> AgenticProcess:
    held = {"agent_provider": provider, **({"agent_enforced": ["provider"]} if enforced else {})}
    return AgenticProcess(worker_type=worker, context_data=held)


async def test_an_enforced_provider_is_the_only_one_that_pays(monkeypatch):
    """A Claude login runs on Anthropic, a hub budget on whoever its root really is."""
    await _signed_in("claude")
    _bind(monkeypatch)  # a hub budget paid by OpenRouter
    login = await _resolve_source(_run_as("anthropic", enforced=True))
    assert "device login" in login.name
    budget = await _resolve_source(_run_as("openrouter", enforced=True))
    assert budget.endpoint_typeid == EP1

    pinned = _run_as("anthropic", enforced=True)
    pinned.llm_endpoint_typeid = EP1  # a pin does not get around it
    with pytest.raises(LLMSourceError, match="this agent runs only on anthropic"):
        await _resolve_source(pinned)


async def test_a_recommended_provider_goes_first_and_never_blocks(monkeypatch):
    await _signed_in("claude")
    _bind(monkeypatch)
    first = await _resolve_source(_run_as("openrouter", enforced=False))
    assert first.endpoint_typeid == EP1 and first.origin == "agent"
    other = await _resolve_source(_run_as("vertex", enforced=False))  # nothing here pays for it
    assert "device login" in other.name

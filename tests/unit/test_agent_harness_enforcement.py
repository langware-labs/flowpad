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


async def test_an_enforced_provider_outranks_what_the_computer_is_set_to():
    """Claude is set to use a stored key here; the agent runs only on Anthropic, so its login pays."""
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.capability import Capability

    await _signed_in("claude")
    cap = await Capability.get_by_kind(worker_capability_kind("claude"))
    cap.auth_mode, cap.api_provider = "api", "openrouter"
    await cap.save(notify=False)

    assert "device login" in (await _resolve_source(_run_as("anthropic", enforced=True))).name


async def test_a_deploy_is_told_that_nothing_pays_for_the_enforced_provider(monkeypatch):
    from types import SimpleNamespace

    from flow_sdk.builtin.readiness import _funding_item, _local_funding_item
    from flow_sdk.instance_settings import llm_endpoint

    await _signed_in("claude")
    _bind(monkeypatch)  # a hub budget paid by OpenRouter
    agent = Agent(name="paid", worker_type="claude", provider="vertex", enforced=["provider"])

    here = await _local_funding_item(agent, None)
    assert here.status == "missing" and "runs only on vertex: add a vertex key or login" in here.fix

    async def budgets(**_):
        return [SimpleNamespace(typeid=EP1, kind="hub", provider="openrouter")]

    async def funding():
        return {"kind": "default", "endpoint_typeid": EP1, "name": "mine", "exhausted": ""}

    monkeypatch.setattr(llm_endpoint, "fetch_hub_llm_endpoints", budgets)
    cloud = await _funding_item(agent, SimpleNamespace(funding=funding))
    assert cloud.status == "missing" and "this budget pays openrouter" in cloud.fix


@pytest.mark.parametrize(("model", "runs"), [("haiku", None), ("md", "md")])
async def test_another_worker_does_not_get_a_model_named_for_the_agents_own(model, runs):
    agent = await _agent(f"harness-switch-{model}", worker_type="claude", model=model)
    process = await (await agent.local_deployment()).create_process("", worker_type="codex")
    assert (process.worker_type, process.cli_config["model"]) == ("codex", runs)


def test_a_machine_checks_the_worker_the_agent_enforces():
    from flow_sdk.builtin.agent_places import _worker_there

    record = {"main_agent_overrides": {"worker_type": "codex"}}
    assert _worker_there(Agent(name="w", worker_type="claude"), record) == "codex"
    assert _worker_there(Agent(name="w", worker_type="claude", enforced=["worker_type"]), record) == "claude"


async def _held(process_id: str) -> tuple:
    from flow_sdk.schema.data_spec.llm_source_spec import LLMScope

    process = await AgenticProcess.get_by_id(process_id)
    process.cli_config = {**(process.cli_config or {}), "model": "lg"}  # the person picks another size in it
    await process.save()
    scope = LLMScope.of_process(process)
    return process.cli_config["model"], scope.agent_provider, scope.agent_provider_enforced


async def test_a_forked_session_and_a_task_run_keep_what_the_agent_enforces(monkeypatch):
    from types import SimpleNamespace

    from flow_sdk.api.api_types.identifier import mint_uuid
    from flow_sdk.builtin.task import Task
    from flow_sdk.cli.commands.process_monitor_cmd import _try_fork_agentic_process
    from flow_sdk.migrations import runner
    from flow_sdk.tasks import dispatch

    async def booted():
        return None

    monkeypatch.setattr(runner, "_bootstrap_local", booted)
    agent = await _agent("harness-fork", worker_type="claude", model="md", provider="anthropic", enforced=ALL)
    session = await (await agent.local_deployment()).create_process("")
    session.session_id = mint_uuid()
    await session.save()
    task = Task(title="count", creator=f"agent:{agent.id}")

    made = [
        str((await session.forked()).id),
        await _try_fork_agentic_process(str(session.id), "is it done"),
        str((await dispatch._run_for(task, "helper", SimpleNamespace(data={}, prompt_text="Count."))).id),
    ]

    assert [await _held(process_id) for process_id in made] == [("md", "anthropic", True)] * 3

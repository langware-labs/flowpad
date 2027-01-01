"""An automation's agent works in the message's project, and hands back its declared output or says how it went.

Real automation entry (``run_then``), real step launch (``launch_step_process``), the worker
doubled by the mock driver. An agent that declares ``output`` in its own document answers with a
value file a viewer opens; one that declares none reports done or not done.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from flow_sdk.automations.then import AGENT_STEP, run_then
from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process.process_io import OUTPUT_VALUE_KEY
from tests.unit._project_deps import link_context_dirs
from tests.unit._project_names import unique_project_name
from tests.unit.agent._seed import seed_project

pytestmark = [pytest.mark.timeout(10), pytest.mark.usefixtures("tmp_records_root", "home")]  # do not increase timeout without approval


def _writes(doc: dict):
    """The worker's turn: leave *doc* as the declared output's document."""
    def turn(t):
        t.write(t.output_dir / t.main_document, json.dumps(doc))
        return "done"
    return turn


async def _reviewer():
    from flow_sdk.builtin.agent import Agent

    for other in await Agent.get_all({"name": "pr-reviewer"}):
        await other.delete()
    agent = Agent(name="pr-reviewer", system_prompt="You review PRs.", output={"verdict": "string", "summary": "string"})
    await agent.save()
    return agent


def _rule(agent_id: str) -> SimpleNamespace:
    return SimpleNamespace(id="", name="review new PRs", parent_type_id="", project_id="", typeid="",
                           then={"run_agent": {"agent": agent_id, "prompt": "Review it."}})


async def test_the_automation_gets_the_agents_value_and_its_file(initialize_test_db, mock_driver):
    mock_driver(_writes({"verdict": "request changes", "summary": "retry can resend"}))
    agent = await _reviewer()

    result = await run_then(_rule(str(agent.id)), inputs={})

    step = result.steps[AGENT_STEP]
    assert step.ok, step.detail
    assert step.value is not None and step.value.verdict == "request changes"
    process = await AgenticProcess.get_by_typeid(step.executor)
    kept = Path(process.context_data[OUTPUT_VALUE_KEY])
    assert kept.name.endswith(".value.json")
    written = json.loads(kept.read_text())
    assert written["spec_kind"]
    assert written["summary"] == "retry can resend"


async def test_an_invalid_output_is_not_yet_and_keeps_no_value(initialize_test_db, mock_driver):
    mock_driver(_writes({"summary": "no verdict"}))
    agent = await _reviewer()

    result = await run_then(_rule(str(agent.id)), inputs={})

    step = result.steps[AGENT_STEP]
    assert not step.ok and "not a valid" in step.detail
    process = await AgenticProcess.get_by_typeid(step.executor)
    assert OUTPUT_VALUE_KEY not in (process.context_data or {})


def _as_step(rule: SimpleNamespace) -> SimpleNamespace:
    """The same rule as a sequence of one named step, the way a person writes several."""
    named = {"name": "own-name", "subkind": "agent", "exe_data": rule.then["run_agent"]}
    rule.then = {"steps": [{"id": AGENT_STEP, "ref": "review"}], "ops": {"review": named}}
    return rule


async def _runner(**fields):
    from flow_sdk.builtin.agent import Agent

    agent = Agent(name=unique_project_name("runner"), system_prompt="Run it.", **fields)
    await agent.save()
    return agent


@pytest.mark.parametrize("turn, said", [
    (lambda t: t.report("Reviewed it."), ""),
    (lambda t: t.report(error="There is no /pr here."), "There is no /pr here."),
    (lambda t: None, "Missing result"),
])
async def test_an_agent_with_no_output_says_whether_it_did_the_work(initialize_test_db, mock_driver, turn, said):
    mock_driver(lambda t: turn(t) or "My full answer.")
    agent = str((await _runner()).id)

    for rule in (_rule(agent), _as_step(_rule(agent))):
        result = await run_then(rule, inputs={})
        step = result.steps[AGENT_STEP]
        assert step.ok is not bool(said) and said in step.detail
        assert result.ok is step.ok


async def test_the_session_belongs_to_the_messages_project_and_has_its_packages(initialize_test_db, mock_driver, tmp_path):
    package = tmp_path / "team-skills"
    (package / ".claude/skills/pr").mkdir(parents=True)
    (package / ".claude/skills/pr/SKILL.md").write_text("---\nname: pr\ndescription: x\n---\n")
    repository = await seed_project(tmp_path / "repository")
    await link_context_dirs(repository, [package])
    agent = await _runner(project_id=str((await seed_project(tmp_path / "assistant")).id))
    mock_driver(lambda t: t.report() or "done")

    runner, there = str(agent.id), str(repository.id)
    for rule, given, mounted in ((_rule(runner), there, True), (_as_step(_rule(runner)), there, True), (_rule(runner), "", False)):
        step = (await run_then(rule, inputs={}, project_id=given)).steps[AGENT_STEP]
        process = await AgenticProcess.get_by_typeid(step.executor)
        assert process.project_id == (given or agent.project_id)
        await process.get_project()
        assert (package.resolve() in [Path(d).resolve() for d in process.resolved_add_dirs]) is mounted
    # In the project's own folder too.
    started = await AgenticProcess.get_all({"project_id": there})
    assert [Path(p.workdir) for p in started] == [Path(repository.fs_storage_mount_path)] * 2

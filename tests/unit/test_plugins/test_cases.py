"""The test cases of a plugin: their files, and what a run makes of the agents' answers."""
from types import SimpleNamespace

import pytest

from flow_sdk.plugins import cases
from flow_sdk.plugins.parts import PluginHome, parts_of
from flow_sdk.plugins.session import QUIET, TRYING
from flow_sdk.schema.data_spec.agent_plugin_spec import (
    CaseVerdictSpec,
    CaseVerdictsSpec,
    PluginCaseSpec,
    PluginCasesSpec,
    PluginTarget,
)
from flow_sdk.schema.data_spec.returned_value_spec import PromptResult
from tests.utils import support_kit

TRIAGE = PluginCaseSpec(name="triage-ticket", prompt="Harbor Foods cannot sign in. How urgent is it?", skill="triage-ticket", expect="It says high.")
REPLY = PluginCaseSpec(name="draft-reply", prompt="Answer Dana, who asks for a refund.", skill="draft-reply", expect="It is polite.")


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(cases, "try_folder", lambda plugin_id: tmp_path)
    return PluginHome.at(support_kit.write_plugin(support_kit.write_project(tmp_path / "kit")))


@pytest.fixture
def agents(monkeypatch):
    """The agents' stand-in: ``picks`` maps (worker, prompt) to the skills used; every launch is kept."""
    said = SimpleNamespace(launches=[], picks={}, unfit=set(), drafted=[], broken=set())

    async def ask(instruction, **run):
        said.launches.append((instruction, run))
        if run.get("output_spec") is PluginCasesSpec:
            return PromptResult.satisfied(value=PluginCasesSpec(cases=said.drafted))
        if run.get("output_spec") is CaseVerdictsSpec:
            names = [c.name for c in (TRIAGE, REPLY) if c.prompt in instruction]
            return PromptResult.satisfied(value=CaseVerdictsSpec(verdicts=[CaseVerdictSpec(name=n, fits=n not in said.unfit, why="too short") for n in names]))
        if run["worker_type"] in said.broken:
            return PromptResult.not_yet("No credit left.")
        return PromptResult.satisfied(value=None).model_copy(update={"text": "An answer.", "executor": f"{run['worker_type']}|{instruction}"})

    async def used(executor):
        return said.picks.get(executor, {TRIAGE.name, REPLY.name})

    async def ready(targets):
        return [t for t in targets if t in (PluginTarget.CLAUDE, PluginTarget.CODEX)]

    for name, stand_in in (("_ask", ask), ("_used", used), ("ready", ready)):
        monkeypatch.setattr(cases, name, stand_in)
    return said


async def _run(home):
    results = {}

    async def keep(result):
        results[result.target] = result

    await cases.run(support_kit.ID, home, parts_of(home), keep)
    return results


def test_a_case_is_read_back_as_it_was_written(home):
    cases.write(home, TRIAGE)
    assert cases.read(home) == [TRIAGE]


async def test_a_plugin_with_no_cases_gets_one_for_each_skill_first(home, agents):
    agents.drafted = [TRIAGE, REPLY, REPLY.model_copy(update={"skill": "somebody-elses"})]
    results = await _run(home)
    assert [c.name for c in cases.read(home)] == ["draft-reply", "triage-ticket"]
    assert {t.value: (r.passed, r.without, r.cases) for t, r in results.items()} == {"claude": (2, 2, 2), "codex": (2, 2, 2)}


async def test_a_run_says_which_case_an_agent_missed_and_why(home, agents):
    for case in (TRIAGE, REPLY):
        cases.write(home, case)
    agents.picks[f"codex|{TRIAGE.prompt}"] = set()
    agents.unfit.add(REPLY.name)
    results = await _run(home)
    assert [(m.skill, m.picked) for m in results[PluginTarget.CLAUDE].missed] == [("draft-reply", True)]
    assert [(m.skill, m.picked) for m in results[PluginTarget.CODEX].missed] == [("draft-reply", True), ("triage-ticket", False)]


async def test_a_test_can_only_read(home, agents):
    """No server, no hook, no tool that writes: a case about a customer never reaches one."""
    cases.write(home, TRIAGE)
    await _run(home)
    asked = [run for prompt, run in agents.launches if prompt == TRIAGE.prompt]
    assert len(asked) == 4
    for run in asked:
        assert run["cli_config"] == {"permission_mode": "dontAsk", "allowed_tools": ["Read", "Glob", "Grep", "Skill"], "ignore_user_mcp_servers": True}
        assert run["context_data"] in ({}, {TRYING: {"id": support_kit.ID, "name": "support-kit", QUIET: True}})


async def test_an_agent_that_cannot_run_does_not_stop_the_others(home, agents):
    cases.write(home, TRIAGE)
    agents.broken.add("codex")
    results = await _run(home)
    assert results[PluginTarget.CODEX].error == "No credit left." and results[PluginTarget.CLAUDE].passed == 1

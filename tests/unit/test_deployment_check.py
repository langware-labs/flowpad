"""A deployment is checked before its upgrade and after: the agent answers a trial question, its channels work."""

from types import SimpleNamespace

import pytest

from flow_sdk.builtin import agent_serve, deployment_check
from flow_sdk.schema.data_spec.deployment_check_spec import DeploymentFactsSpec, DeploymentVerdictSpec
from flow_sdk.schema.data_spec.returned_value_spec import PromptResult, ReturnedValue

pytestmark = pytest.mark.timeout(5)  # do not increase timeout without approval

WORKED = DeploymentFactsSpec(agent="helper", answered=True, reply="I help.", problems={"tool git": "old"})


def _now(**changes):
    return WORKED.model_copy(update=changes)


@pytest.fixture
def deployer(monkeypatch):
    """The verdict block, answering ``said``; ``asked`` is what it was given."""
    state = SimpleNamespace(said=None, asked=[])

    async def call(*, input):
        state.asked.append(input)
        return state.said

    async def block(_name):
        return SimpleNamespace(call=call)

    monkeypatch.setattr(deployment_check, "block", block)
    return state


async def test_the_deployer_decides_from_both_reports(deployer):
    verdict = DeploymentVerdictSpec(works=False, reason="The reply is a billing error.")
    deployer.said = ReturnedValue.satisfied(value=verdict)
    after = _now(reply="Credit balance is too low")
    assert await deployment_check.judge(WORKED, after) == verdict
    assert deployer.asked == [{"before": WORKED, "after": after}]


async def test_an_agent_that_stopped_answering_never_passes(deployer):
    deployer.said = ReturnedValue.satisfied(value=DeploymentVerdictSpec(works=True, reason="fine"))
    said = await deployment_check.judge(WORKED, _now(answered=False, reply="no such model"))
    assert not said.works and "no such model" in said.reason and deployer.asked == []


@pytest.mark.parametrize(
    "before, after, works",
    [
        (WORKED, _now(), True),  # what was broken before is not the upgrade's
        (WORKED, _now(problems={"channel mail": "refused"}), False),
        (_now(answered=False), _now(answered=False), True),  # going back would not help anyone
    ],
)
async def test_the_facts_decide_where_the_deployer_cannot_run(deployer, before, after, works):
    deployer.said = ReturnedValue.not_yet("no LLM source")
    assert (await deployment_check.judge(before, after)).works is works


@pytest.mark.parametrize(
    "answer, expected",
    [
        (PromptResult.satisfied(text="I help with orders."), (True, "I help with orders.")),
        (PromptResult.not_yet("no such model"), (False, "no such model")),
    ],
)
async def test_the_trial_leaves_no_session_behind(monkeypatch, answer, expected):
    forgotten = []

    class Engine:
        def __init__(self, *_):
            pass

        async def run(self, turn):
            return answer

        async def processes_of(self, _session):
            return [SimpleNamespace(typeid="agentic_process-1")]

    async def forget(executor):
        forgotten.append(executor)

    monkeypatch.setattr(agent_serve, "TurnEngine", Engine)
    monkeypatch.setattr("flow_sdk.builtin.agentic_process.recap_run.forget_agent", forget)
    assert await deployment_check._trial(None, None) == expected
    assert forgotten == ["agentic_process-1"]


async def test_a_channel_is_a_problem_when_its_provider_refuses_it(monkeypatch):
    def channel(name, said, status="active"):
        async def verify():
            assert status != "disabled", "asking a paused channel would resume it"
            return said

        return SimpleNamespace(name=name, status=status, provider="slack", verify=verify)

    async def sources(_agent, _deployment):
        return [
            channel("ok", {"ready": True}),
            channel("refused", {"ready": False, "detail": "token revoked"}),
            channel("unreachable", {"ready": False, "transient": True, "detail": "timeout"}),
            channel("paused", None, status="disabled"),
        ]

    monkeypatch.setattr(agent_serve, "answered_sources", sources)
    assert await deployment_check._channel_problems(None, None) == {"channel refused": "token revoked"}

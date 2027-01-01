"""Does a deployment work on this machine: what the hub asks before it upgrades one, and again after.

Code collects the facts (:func:`facts_of`): the agent answers a trial question nobody reads, its channels answer, and
the keys and tools it needs are here. The same facts from before the upgrade are the yardstick, so what was already
broken is never blamed on the new version. The shipped ``deployer`` agent then judges (:func:`judge`), with two
limits: an agent that answered before and does not answer now never passes, and a machine where the deployer itself
cannot run is judged by the facts alone.

It is the shipped ``deployment-check`` block, started and read by call id: a check outlives one request.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Optional

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.schema.data_spec.deployment_check_spec import (
    DeploymentCheckSpec,
    DeploymentFactsSpec,
    DeploymentVerdictSpec,
)

if TYPE_CHECKING:  # pragma: no cover
    from flow_sdk.builtin.compute_op import ComputeOp
    from flow_sdk.builtin.deployment import Deployment

logger = logging.getLogger(__name__)

CHECK_BLOCK = "deployment-check"
VERDICT_BLOCK = "deployment-verdict"

TRIAL_QUESTION = (
    "This is an automatic check that you are up and running, not a message from a person, and nobody will read your "
    "answer. Do not use any tool, do not send or change anything. Answer in one sentence: what can you help with?"
)
#: How much of the agent's answer is kept.
REPLY_CHARS = 600


async def block(name: str) -> "ComputeOp":
    """One of the two shipped blocks. Off disk when it is not indexed yet: a machine whose Flowpad was just updated
    for an upgrade is checked right away."""
    from flow_sdk.builtin.compute_op import ComputeOp  # noqa: PLC0415
    from flow_sdk.builtin.shipped_lookup import shipped_from_disk  # noqa: PLC0415

    return await ComputeOp.by_name(name) or shipped_from_disk(ComputeOp, name)


async def check(deployment: "Deployment", before: Optional[DeploymentFactsSpec] = None) -> DeploymentCheckSpec:
    """The facts now and, given the facts from *before* an upgrade, whether the new version works."""
    facts = await facts_of(deployment)
    return DeploymentCheckSpec(facts=facts, verdict=await judge(before, facts) if before is not None else None)


async def facts_of(deployment: "Deployment") -> DeploymentFactsSpec:
    agent = await deployment.main_agent()
    if agent is None:
        gone = {"agent": "the agent it runs is not on this machine"} if deployment.main_agent_id else {}
        return DeploymentFactsSpec(problems={**gone, **await _machine_problems(None, deployment)})
    (answered, reply), machine, channels = await asyncio.gather(
        _trial(agent, deployment), _machine_problems(agent, deployment), _channel_problems(agent, deployment)
    )
    return DeploymentFactsSpec(
        agent=" — ".join(part for part in (agent.name, agent.description) if part),
        answered=answered,
        reply=reply[:REPLY_CHARS],
        problems={**machine, **channels},
    )


async def _trial(agent, deployment: "Deployment") -> tuple[bool, str]:
    """Ask the agent :data:`TRIAL_QUESTION` in a session of its own, which is deleted: it is no conversation."""
    from flow_sdk.builtin.agent_serve import Turn, TurnEngine  # noqa: PLC0415
    from flow_sdk.builtin.agentic_process.recap_run import forget_agent  # noqa: PLC0415

    engine, session = TurnEngine(agent, deployment), f"deployment-check-{mint_uuid()}"
    try:
        answer = await engine.run(Turn(session=session, key=session, body=TRIAL_QUESTION, name="Deployment check"))
    finally:
        for process in await engine.processes_of(session):
            await forget_agent(str(process.typeid))
    text = (answer.text or "").strip()
    return (True, text) if answer.ok and text else (False, answer.detail or "it ended its turn without an answer")


async def _machine_problems(agent, deployment: "Deployment") -> dict[str, str]:
    """The keys, vaults and tools it needs and this machine lacks."""
    from flow_sdk.builtin.readiness import readiness  # noqa: PLC0415

    lacks = await deployment.machine_problems()
    ready = await readiness(agent, deployment)
    return {
        **{
            f"{item.requirement.kind} {item.requirement.name}": item.fix or "missing"
            for item in ready.items
            if item.blocks
        },
        **{f"tool {name}": why for name, why in lacks.tool_problems.items()},
        **{f"key {name}": str(getattr(why, "value", why)) for name, why in lacks.vault_problems.items()},
    }


async def _channel_problems(agent, deployment: "Deployment") -> dict[str, str]:
    """Each channel it answers whose provider, asked now, refuses it. One that could not be asked is no problem."""
    from flow_sdk.builtin.agent_serve import answered_sources  # noqa: PLC0415
    from flow_sdk.builtin.data_source import SourceStatus  # noqa: PLC0415

    problems = {}
    for source in await answered_sources(agent, deployment):
        if source.status == SourceStatus.DISABLED.value:  # a person paused it, and asking would resume it
            continue
        said = await source.verify()
        if said is None:
            problems[f"channel {source.name}"] = f"no {source.provider} driver on this machine"
        elif not said["ready"] and not said.get("transient"):
            problems[f"channel {source.name}"] = said.get("detail") or "not set up"
    return problems


# ── the verdict ──────────────────────────────────────────────────────────────


async def judge(before: DeploymentFactsSpec, after: DeploymentFactsSpec) -> DeploymentVerdictSpec:
    if before.answered and not after.answered:
        why = after.reply or after.problems.get("agent") or "no answer"
        return DeploymentVerdictSpec(works=False, reason=f"The agent no longer answers: {why}")
    said = await (await block(VERDICT_BLOCK)).call(input={"before": before, "after": after})
    if said.ok and isinstance(said.value, DeploymentVerdictSpec):
        return said.value
    logger.warning("the deployer gave no verdict, judged by the facts alone: %s", said.detail)
    return _by_the_facts(before, after)


def _by_the_facts(before: DeploymentFactsSpec, after: DeploymentFactsSpec) -> DeploymentVerdictSpec:
    new = {what: why for what, why in after.problems.items() if what not in before.problems}
    if new:
        listed = "; ".join(f"{what}: {why}" for what, why in new.items())
        return DeploymentVerdictSpec(works=False, reason=f"Broken since the upgrade: {listed}")
    if after.agent and not after.answered:
        return DeploymentVerdictSpec(works=True, reason=f"The agent did not answer before either: {after.reply}")
    return DeploymentVerdictSpec(works=True, reason="Everything that worked before the upgrade still works.")


__all__ = ["CHECK_BLOCK", "block", "check", "facts_of", "judge"]

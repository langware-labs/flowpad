"""``deployment.facts`` / ``deployment.verdict`` / ``deployment.check`` — does a deployment work on its machine.

The facts are collected by code (``builtin/deployment_check``), once before an upgrade and once after it; the verdict
compares the two, and is the ``deployer`` agent's declared output.
"""

from typing import ClassVar, Optional

from flow_sdk.schema.data_spec.spec import DataSpec


class DeploymentFactsSpec(DataSpec):
    """What was found on the machine at one moment. Names and reasons only, never a secret's value."""

    spec_kind: ClassVar[str] = "deployment.facts"

    #: The deployed agent and what it is for; empty for a deployment that runs no agent.
    agent: str = ""
    #: Whether it answered the trial question, and what it said (or why it did not answer).
    answered: bool = False
    reply: str = ""
    #: ``{what: why}`` — each channel, key or tool that does not work.
    problems: dict[str, str] = {}


class DeploymentVerdictSpec(DataSpec):
    """Whether people can go on using the new version."""

    spec_kind: ClassVar[str] = "deployment.verdict"

    works: bool
    #: One sentence for the person who asked for the upgrade.
    reason: str


class DeploymentCheckSpec(DataSpec):
    """One check. It carries a verdict only when it was given what was found before the upgrade."""

    spec_kind: ClassVar[str] = "deployment.check"

    facts: DeploymentFactsSpec
    verdict: Optional[DeploymentVerdictSpec] = None

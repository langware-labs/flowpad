"""What an agent needs to run somewhere, and whether a deployment has it — names only.

An agent's **requirements** ship with it (``agent.json``): the credentials its data sources read, the
permissions they need, and any variable nothing declares — derived from what it owns, plus entries a
person authored (a command-line tool is always authored). **Readiness** answers one question per requirement: does THIS deployment satisfy it?
"""

from __future__ import annotations

from typing import ClassVar

from pydantic import ConfigDict, Field, field_validator, model_validator

from flow_sdk.schema.data_spec.credential_spec import CredentialSpec
from flow_sdk.schema.data_spec.permission_spec import STATUS_MISSING
from flow_sdk.schema.data_spec.spec import DataSpec

#: A credential by name, and the variables of it that are read.
REQUIREMENT_CREDENTIAL = "credential"
#: A ``permission.*`` need.
REQUIREMENT_PERMISSION = "permission"
#: A connection with raw scopes, from a driver that declares no permission for it.
REQUIREMENT_CONNECTION = "connection"
#: A variable read by name that no credential declares.
REQUIREMENT_VARIABLE = "variable"
#: Model turns paid for — a cloud deployment's token allocation or its owner's default. Asked at readiness only,
#: never written into an agent's requirements.
REQUIREMENT_FUNDING = "funding"
#: A command-line tool by name: Flowpad's shipped ``<name>-on-path`` op checks and installs it, and nothing else does.
REQUIREMENT_TOOL = "tool"
REQUIREMENT_KINDS = (
    REQUIREMENT_CREDENTIAL,
    REQUIREMENT_PERMISSION,
    REQUIREMENT_CONNECTION,
    REQUIREMENT_VARIABLE,
    REQUIREMENT_FUNDING,
    REQUIREMENT_TOOL,
)
#: Kinds a deployment may start without: a missing one is reported, never a reason to refuse it. Funding is
#: one — a placement whose budget is used up still deploys; its turns are refused until the limit moves.
#: Credentials and variables are too: a value set later in the project store reaches the machine then.
#: Tools are too: a machine installs them when it starts.
ADVISORY_KINDS = frozenset({REQUIREMENT_FUNDING, REQUIREMENT_CREDENTIAL, REQUIREMENT_VARIABLE, REQUIREMENT_TOOL})


class RequirementSpec(DataSpec):
    """One thing an agent needs. ``derived`` ones are recomputed from what the agent owns; authored ones
    are kept as written."""

    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "agent.requirement"

    #: ``credential`` / ``permission`` / ``connection`` / ``variable`` / ``tool``.
    kind: str
    #: The credential name, the ``permission.*`` kind, the connection provider, the variable or the tool name.
    name: str
    #: The variables read (a credential), or the variable whose value grants an API-key permission.
    vars: list[str] = Field(default_factory=list)
    #: Live declaration for setup and readiness. The agent ships only the names it reads.
    inline: CredentialSpec | None = Field(default=None, exclude=True)
    #: A connection's raw scopes.
    scopes: list[str] = Field(default_factory=list)
    #: A connection's scope group at its provider (Google's ``calendar``); empty — the default.
    group: str = ""
    #: The resource a permission is needed on (a bucket, a channel).
    on: str = ""
    why: str = ""
    derived: bool = False
    #: The data sources (by name) that need it.
    used_by: list[str] = Field(default_factory=list)
    #: The agent works without it: a deploy screen counts it blue ("optional"), never red ("required").
    optional: bool = False
    #: The hub can make this value for a deployment at Launch (a read-only cloud key), so the person need not type one.
    hub_made: bool = False

    @model_validator(mode="before")
    @classmethod
    def _bare_name(cls, value):
        """A bare name (``"GA4_PROPERTY_ID"``) is the common hand-written shorthand: a variable read by name."""
        if isinstance(value, str) and value.strip():
            return {"kind": REQUIREMENT_VARIABLE, "name": value.strip()}
        return value

    @field_validator("kind")
    @classmethod
    def _known(cls, value: str) -> str:
        if value not in REQUIREMENT_KINDS:
            raise ValueError(f"unknown requirement kind {value!r}; expected one of {list(REQUIREMENT_KINDS)}")
        return value

    @property
    def key(self) -> tuple[str, str, str, str]:
        return (self.kind, self.name, self.on, self.group)


class ReadinessItemSpec(DataSpec):
    """One requirement at one deployment."""

    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "agent.readiness.item"

    requirement: RequirementSpec
    #: ``verified`` (checked against the grant), ``declared`` (a value is present, what it allows is not
    #: checkable) or ``missing``.
    status: str
    #: Where it was looked for: a store, a connection.
    where: str = ""
    #: The variables a store must hold for it — empty for what a grant satisfies (a connection).
    vars: list[str] = Field(default_factory=list)
    #: Which of ``vars`` the store lacks — what "use mine" copies; a value already there is never replaced.
    missing: list[str] = Field(default_factory=list)
    #: The connection that grants it — what a cloud deployment's owner authorizes for its machine — with its scope
    #: group at the provider and the scopes a sign-in must cover.
    connection: str = ""
    group: str = ""
    scopes: list[str] = Field(default_factory=list)
    #: The one step that fixes a missing item, as a sentence.
    fix: str = ""
    #: The same step as a verb a screen or a CLI acts on: ``use_mine`` (copy this computer's value into
    #: the deployment's store), ``authorize`` (let the deployment's machine use ``connection``), or empty
    #: (only ``fix`` says what to do).
    remedy: str = ""

    @property
    def blocks(self) -> bool:
        """Missing, needed (not marked optional) and of a kind a deployment cannot start without (not an
        ``ADVISORY_KINDS`` one). An optional need is suggested, never a reason to refuse a deploy."""
        return (
            self.status == STATUS_MISSING
            and not self.requirement.optional
            and self.requirement.kind not in ADVISORY_KINDS
        )


class ReadinessSpec(DataSpec):
    """Does this deployment satisfy the agent's requirements? Names only."""

    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "agent.readiness"

    agent_id: str
    deployment_id: str
    environment: str
    ready: bool
    items: list[ReadinessItemSpec] = Field(default_factory=list)

    def value_names(self, *, missing_only: bool = False) -> list[str]:
        """Every variable a deployment's store must hold (``missing_only``: that it does not yet) — the
        items a stored value satisfies, not what a grant satisfies."""
        if missing_only:
            return list(dict.fromkeys(n for i in self.items if i.status == STATUS_MISSING for n in i.missing))
        return list(dict.fromkeys(name for item in self.items for name in item.vars))

    def advisories(self) -> list[ReadinessItemSpec]:
        """The missing items that do not block — what a deploy proceeds without, and warns about."""
        return [i for i in self.items if i.status == STATUS_MISSING and not i.blocks]


__all__ = [
    "ADVISORY_KINDS",
    "REQUIREMENT_CONNECTION",
    "REQUIREMENT_CREDENTIAL",
    "REQUIREMENT_FUNDING",
    "REQUIREMENT_KINDS",
    "REQUIREMENT_PERMISSION",
    "REQUIREMENT_TOOL",
    "REQUIREMENT_VARIABLE",
    "ReadinessItemSpec",
    "ReadinessSpec",
    "RequirementSpec",
]

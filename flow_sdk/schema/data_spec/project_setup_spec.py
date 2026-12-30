"""What a project needs before it runs, as values — ``flow project setup``'s requirements.

One requirement per thing a person has to provide:

* ``pack`` — a credential (a Credential) the project declares or a data source names: an ``env`` one with the
  values it still lacks in development, or an ``oauth`` one (a connection a source acts through, declared with
  the union of the scopes its requesters need) that is not connected yet;
* ``tool`` — a command-line tool an agent declares (``requirement_spec.REQUIREMENT_TOOL``), installed by
  Flowpad's own ``<name>-on-path`` op;
* ``gap`` — something the project needs that nothing declares how to provide. Reported, never run.

Names and presence only: no value ever appears in these shapes.
"""

from __future__ import annotations

from typing import Any, ClassVar, Optional

from pydantic import ConfigDict, computed_field, model_validator

from flow_sdk.schema.data_spec.asset_setup_spec import SetupSkipSpec
from flow_sdk.schema.data_spec.compute_op_spec import AskChoiceSpec, AskOriginSpec
from flow_sdk.schema.data_spec.credential_contract import (
    CredentialRequirement,
    CredentialVarKind,
    Requirement,
    is_valid_env_var,
)
from flow_sdk.schema.data_spec.credential_status_spec import (
    CredentialTestResultSpec,
    CredentialWaySpec,
    SignInVerdictSpec,
    group_held,
)
from flow_sdk.schema.data_spec.requirement_spec import REQUIREMENT_CONNECTION, RequirementSpec
from flow_sdk.schema.data_spec.spec import DataSpec

REQUIREMENT_PACK = "pack"
REQUIREMENT_GAP = "gap"
#: A required ``flow.json`` dependency that is not on this machine.
REQUIREMENT_DEPENDENCY = "dependency"
#: A data source of the project that is still in setup (its verify found it not set up). Readiness only:
#: the setup tree sets it up as its own node (``core/setup/derive``).
REQUIREMENT_SOURCE = "source"
#: A web app of the project whose dev server does not answer. Readiness only, like ``source``.
REQUIREMENT_WEBAPP = "webapp"
#: An automation the project recommends that nobody here has turned on or off yet (docs/automations.md
#: "On, off and recommended"). Readiness only — the person decides; there is nothing for the tree to run.
REQUIREMENT_AUTOMATION = "automation"


def input_name(credential: str, env_var: str) -> str:
    """The wizard value a typed ``env_var`` of ``credential`` is bound to. It reaches
    ``flow credentials set --from-inputs`` as ``FLOWPAD_WIZARD_INPUT_<CREDENTIAL>__<VAR>``."""
    return f"{credential}__{env_var}"


#: The wizard value a ONE_OF choice is bound to (``input_name(credential, ONE_OF_INPUT)``): the answer
#: ``<VAR>=<value>`` of the one member the person picked. Never a variable's own name.
ONE_OF_INPUT = "__ONE_OF__"


def one_of_answer(answer: str) -> tuple[str, Optional[str]]:
    """A ONE_OF question's answer, parsed once: ``<VAR>=<value>`` (a value way) → ``(VAR, value)``; a bare
    ``<VAR>`` (a way that holds no value — a sign-in through Flowpad) → ``(VAR, None)``; anything else (a question
    that closed by itself answers ``{}``) → ``("", None)``."""
    var, sep, value = str(answer or "").partition("=")
    var = var.strip()
    if sep:
        return (var, value) if var else ("", None)
    return (var, None) if is_valid_env_var(var) else ("", None)


class SetupVarSpec(DataSpec):
    """One value a pack needs, as the person is asked for it."""

    spec_kind: ClassVar[str] = "project.setup.var"
    model_config = ConfigDict(frozen=True)

    env_var: str
    label: str = ""
    hint: str = ""
    help_url: str = ""
    placeholder: str = ""
    pattern: str = ""
    secret: bool = True
    #: The value is a file's content (a key file) — asked with a file picker, kept as a file.
    file: bool = False
    present: bool = False
    #: ``ONE_OF``: one way among the requirement's other ONE_OF values — asked as one choice.
    required: Requirement = CredentialRequirement.MUST
    kind: CredentialVarKind = CredentialVarKind.TEXT
    #: cli: the command a person runs on this computer to sign in.
    login: str = ""
    #: oauth: the provider whose sign-in this way is, and the scopes its grant must cover.
    provider: str = ""
    scopes: list[str] = []
    #: oauth: the provider's scope group the grant is (``gmail``); empty — the default.
    group: str = ""
    #: ONE_OF: the way this value belongs to (``CredentialVarSpec.way``); empty = its own name.
    way: str = ""

    @property
    def is_one_of(self) -> bool:
        return self.required is CredentialRequirement.ONE_OF


class SignInQuestionSpec(DataSpec):
    """What a person gives for one credential, asked by a screen before anything that needs it is made (setup asks
    the same of what exists already). No ``ways``: it is declared and holds what it needs."""

    ways: list[AskChoiceSpec] = []
    #: How a person gets what is typed (the credential's setup instructions); empty for a sign-in.
    guide: str = ""
    #: Why it is asked again: the provider refused what it holds, in its own words.
    refused: str = ""


#: What a root is — the installed asset kinds a need can come from.
ROOT_SOURCE = "data_source"
ROOT_AGENT = "agent"
ROOT_WEBAPP = "webapp"
ROOT_DEPENDENCY = "dependency"
ROOT_CREDENTIAL = "credential"


class RootRef(DataSpec):
    """An installed asset of the project that a requirement exists for. Shipped drivers and credential
    templates are the catalog and never a root: a need lives as long as the root it comes from, and
    "Skip → Always" uninstalls the roots."""

    spec_kind: ClassVar[str] = "project.setup.root"
    model_config = ConfigDict(frozen=True)

    #: The root's record (a dependency: the project's typeid; ``name`` says which).
    typeid: str
    #: ``data_source`` / ``agent`` / ``webapp`` / ``dependency`` / ``credential``.
    kind: str
    name: str
    #: Where it is declared on this machine (its folder; a dependency: the project's ``flow.json``) —
    #: inside the project folder or not decides whether Always may uninstall it. ``""``: not the project's.
    asset_ref: str = ""


class SetupRequirementSpec(DataSpec):
    """One thing to set up, and who needs it."""

    spec_kind: ClassVar[str] = "project.setup.requirement"
    model_config = ConfigDict(frozen=True)

    #: ``pack`` / ``gap`` / ``dependency`` / ``tool`` / ``source`` / ``webapp`` / ``automation``.
    kind: str
    #: The credential's name (pack), the dependency's, the tool's, the source's or the web app's.
    name: str
    title: str = ""
    #: pack: what the credential is needed for, in one line, and the full reason (``CredentialSpec``).
    needed_for: str = ""
    justification: str = ""
    #: The record this requirement IS (a Credential, DataSource, WebApp; the Project for a dependency or a tool).
    typeid: str = ""
    #: pack: ``env`` (values to provide) or ``oauth`` (a provider's grant to connect).
    credential_kind: str = "env"
    #: pack, oauth: the need this row sets up — a ``connection`` requirement (provider, group, every scope a
    #: requester needs). The row holds it; ``provider`` / ``group`` / ``scopes`` are read from it.
    requirement: Optional[RequirementSpec] = None
    #: pack: the values it needs in development.
    vars: list[SetupVarSpec] = []
    #: pack: the ONE_OF way chosen here (``Credential.chosen``) — it alone settles the group.
    setup_choice: str = ""
    #: pack: how each ONE_OF way of several values is offered (``CredentialSpec.ways``).
    ways: dict[str, CredentialWaySpec] = {}
    #: pack: the status's sign-in verdict (``CredentialStatusRowSpec.signin``) — the method met, else the one to offer.
    signin: Optional[SignInVerdictSpec] = None
    #: pack: how an agent obtains and stores the values (``CredentialSpec.setup``); empty = no AI Assist.
    setup: str = ""
    #: pack: how long an agent following ``setup`` gets (``CredentialSpec.setup_timeout_seconds``).
    setup_timeout_seconds: Optional[float] = None
    help_url: str = ""
    #: pack: declared in the project or user scope — else it is added from its shipped template.
    declared: bool = True
    #: Known to hold already. ``None`` when only running its check can tell (a connection).
    satisfied: Optional[bool] = None
    #: The data sources (and ``project``, for a pack the project declares itself) that need it.
    used_by: list[str] = []
    #: The installed assets this requirement exists for (``RootRef``) — what "Skip → Always" removes.
    roots: list[RootRef] = []
    #: Why a gap is one, or what is off about a requirement (a pack with no setup instructions).
    note: str = ""
    #: The project does not work without it. ``False``: it turns a feature on (an env credential with only
    #: OPTIONAL values, a dependency flow.json marks optional) — listed, never counted toward "Setup required".
    required: bool = True
    #: Skipped in this project's setup on this machine — read off its record (``core/entity/setup_skip_mark``).
    skipped: Optional[SetupSkipSpec] = None
    #: Whether "Skip → Always" can remove it from the project (its asset is the project's own), and if not, why.
    can_skip_always: bool = False
    why_not_always: str = ""
    #: Its node in the project's setup tree (``derive.requirement_node_id``) — the ``root`` that runs it alone.
    node: str = ""
    #: pack: the credential declares a ``test`` (a ``test.json`` beside it), and its last result on this machine.
    has_test: bool = False
    test_result: Optional[CredentialTestResultSpec] = None
    #: pack: why its values are wrong though present (a source's login was refused) — asked again, unchecked.
    rejected: str = ""
    #: pack: the project that declares the credential (Flowpad's own for a shipped template) — the chip its
    #: question shows, so the person sees where the ways offered come from.
    origin: Optional[AskOriginSpec] = None

    @property
    def missing(self) -> list[SetupVarSpec]:
        """What is still to provide: every absent value, and of a ONE_OF group every member while the group is
        unsettled (any one settles it) — a way already there is still offered, so the person can pick it."""
        held = group_held(self.vars, self.setup_choice)
        return [v for v in self.vars if (not held if v.is_one_of else not v.present)]

    @computed_field
    @property
    def provider(self) -> str:
        return self.requirement.name if self.requirement is not None else ""

    @computed_field
    @property
    def group(self) -> str:
        return self.requirement.group if self.requirement is not None else ""

    @computed_field
    @property
    def scopes(self) -> list[str]:
        return list(self.requirement.scopes) if self.requirement is not None else []

    @model_validator(mode="before")
    @classmethod
    def _need_of_a_connection(cls, data: Any) -> Any:
        """A row as the API sends it (``provider`` / ``group`` / ``scopes`` beside the row) reads back into its
        ``requirement``; a row that names no provider holds no need."""
        if not isinstance(data, dict) or not {"provider", "group", "scopes"} & data.keys():
            return data
        data = dict(data)
        provider, group, scopes = data.pop("provider", ""), data.pop("group", ""), data.pop("scopes", []) or []
        if provider and data.get("requirement") is None:
            data["requirement"] = RequirementSpec(
                kind=REQUIREMENT_CONNECTION, name=provider, group=group or "", scopes=list(scopes)
            )
        return data

    @property
    def is_oauth(self) -> bool:
        return self.kind == REQUIREMENT_PACK and self.credential_kind == "oauth"

    @property
    def connection_key(self) -> str:
        """One setup step per provider and scope group. Keep the original key for an unnamed group."""
        provider = self.provider or self.name
        return f"{provider}:{self.group}" if self.group else provider

    @property
    def connect_step(self) -> str:
        """The setup wizard step that checks this connection's grant."""
        return f"connect-{self.provider or self.name}" + (f"-{self.group}" if self.group else "")


class ProjectReadinessSpec(DataSpec):
    """Is a project ready to run here — every MUST value set, every connection it needs held?"""

    spec_kind: ClassVar[str] = "project.setup.readiness"
    model_config = ConfigDict(frozen=True)

    project_id: str
    ready: bool
    #: What still needs someone — what the setup wizard walks through. Required, and not skipped.
    to_do: list[SetupRequirementSpec] = []
    #: What turns a feature on and is not set up yet — listed, never counted.
    optional: list[SetupRequirementSpec] = []
    #: What a person skipped on this machine (required or not) — listed with an Undo.
    skipped: list[SetupRequirementSpec] = []
    #: What no credential declares: reported, never runnable (``note`` says what to add).
    gaps: list[SetupRequirementSpec] = []
    #: What is set up already (not skipped) — what the Project setup page lists as Ready.
    set_up: list[SetupRequirementSpec] = []
    #: Dependencies (cloned by Flowpad, or Local) that are behind their remote. Never part of ``ready``: updates wait.
    updates: int = 0

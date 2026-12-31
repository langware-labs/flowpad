"""A project's cloud deploy over HTTP (``POST project/<id>/deploy``): the request, its steps, and the activity they run under.

A deployment places the whole PROJECT on a machine, with one optional main agent answering every call there.
The deploy is plain steps (``DEPLOYMENT_STEPS``, after ``COMMIT_STEP`` when it was asked to commit) — publish the project, share its hub dependencies, plan its
placement on the hub, store the values typed for it, check readiness, have the hub place it on a machine — that know nothing of progress.
:func:`run_deployment_steps` runs them under the project's ``deploy`` activity, each one a child of it: everything up
to readiness before it answers, so a refusal (a missing value, a publish problem) is the answer; the machine after,
the activity telling the screen how it goes.

Model funding and secrets never refuse a deploy (``requirement_spec.ADVISORY_KINDS``): a placement with nothing to spend,
or a credential with no value yet, is placed all the same, and the readiness step says so.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any, ClassVar, Literal, Optional

from pydantic import ConfigDict, Field, field_validator

from flow_sdk.flowpad_types.runtime_environment import DeployMachineSize
from flow_sdk.schema.data_spec.credential_contract import DEFAULT_ENVIRONMENT, is_valid_environment
from flow_sdk.schema.data_spec.requirement_spec import (
    REQUIREMENT_CREDENTIAL,
    REQUIREMENT_FUNDING,
    REQUIREMENT_TOOL,
    REQUIREMENT_VARIABLE,
)
from flow_sdk.schema.data_spec.secret_vault_spec import SecretRefSpec
from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.schema.data_spec.token_allocation_spec import TokenAllocationSpec
from flow_sdk.worldview.models import AgentMode

if TYPE_CHECKING:
    from flow_sdk.builtin.agent import Agent
    from flow_sdk.builtin.deployment import Deployment
    from flow_sdk.builtin.project import Project
    from flow_sdk.fs_store.type_id import TypeId
    from flow_sdk.schema.data_spec.requirement_spec import ReadinessSpec

logger = logging.getLogger(__name__)

#: The activity a deploy reports on, under its project.
DEPLOY_ACTIVITY = "deploy"

#: ``token_allocation`` not given: leave the deployment's as it is.
_UNSET = object()

#: What each person of a new private deployment may spend when the deploy names no budget: the publish dialog's own
#: defaults (``DEFAULT_CAP_USD`` / ``DEFAULT_PERSON_MODEL`` in the UI).
PERSON_CAP_USD_PER_DAY = 2
PERSON_MODEL = "md"


class MoveSharing(StrEnum):
    """A shared deployment's public link and invite codes when it comes to a person's own machine: they go on, and open
    that machine, or they end."""

    KEEP = "keep"
    CLOSE = "close"


class DeployRequest(DataSpec):
    """Where to deploy a project and how. ``provider``: ``local`` is this computer, any other the hub's name for a
    compute provider, empty the hub's default. ``environment``: the credential environment a cloud placement
    reads (empty: ``production``). ``token_allocation``: the placement's own budget — absent leaves it as it is,
    ``null`` releases it."""

    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "project.deploy_request"

    provider: str = ""
    environment: Optional[str] = None
    token_allocation: Optional[TokenAllocationSpec] = None
    #: The cloud box size for THIS deploy; empty: the main agent's ``machine_size``.
    #: Sent with the deploy, never written into agent.json: a deploy must not dirty the checkout it deploys.
    machine_size: Optional[DeployMachineSize] = None
    #: The planned placement this deploy is for (the one a refused deploy named); empty: a new one.
    deployment_id: Optional[str] = None
    #: Values typed in the deploy dialog, ``{credential: {variable: value}}``: stored on the placement before
    #: the readiness gate, so one Launch is enough and an abandoned dialog leaves no row. Never logged.
    values: dict[str, dict[str, str]] = Field(default_factory=dict, repr=False)
    #: A value named by where it lives instead of typed, ``{credential: {variable: {vault, key}}}``: only the
    #: reference travels; the machine reads the vault itself during its setup. A variable in both is the typed value.
    references: dict[str, dict[str, SecretRefSpec]] = Field(default_factory=dict)
    #: The hub makes the deployment's read-only cloud key at Launch (a requirement marked ``hub_made``): nothing is typed.
    monitor_key: bool = False
    #: What to deploy: a tag, a release or a commit; ``source_ref`` names it (empty: the checkout's HEAD).
    source_kind: Literal["tag", "release", "commit"] = "commit"
    source_ref: Optional[str] = None
    #: The person agreed that this deploy commits and pushes the checkout's changes first; without it a deploy
    #: refuses them.
    commit_changes: bool = False
    #: The person saw what the machine still lacks (the refusal) and publishes without it.
    accept_missing: bool = False
    #: The agent that answers on the box (``agent-<uuid>`` or its id); absent: the project's ``main_agent``
    #: recommendation; ``""`` (given, empty): no agent.
    main_agent_id: Optional[str] = None
    #: How the main agent answers people (the hub's private mode): ``private`` gives each person their own
    #: machine on their first message; with it the channels it is reached on and its idle pause. Absent: shared.
    agent_mode: Optional[Literal[AgentMode.SHARED, AgentMode.PRIVATE]] = None
    channels: Optional[list[Literal["email", "slack", "chat_api"]]] = None
    idle_pause_seconds: Optional[int] = Field(default=None, ge=60)
    #: Who the machine signs in as: ``agent`` (the main agent's Identity, shared by its machines),
    #: ``deployment`` (an Identity of this placement alone), ``user`` (the owner) or ``none``. Absent: the hub's
    #: default (``agent`` with a main agent, else ``none``).
    identity: Optional[Literal["none", "agent", "deployment", "user"]] = None
    #: The person's own machine (an enrolled ``user_machine`` node) to deploy on instead of a cloud box. Only
    #: named here: the hub accepts it for a node the caller owns.
    node_id: Optional[str] = None
    #: The person confirmed moving ``deployment_id`` to the machine this deploy names: the hub sets the same
    #: deployment up there and cleans the old machine only once it runs.
    confirm_move: Optional[bool] = None
    #: What becomes of the open public link and invite codes of a deployment that comes to ``node_id``: whoever holds
    #: one enters that machine. The hub refuses the deploy (409 ``sharing_open``) while they are open and this is absent.
    move_sharing: Optional[MoveSharing] = None

    @field_validator("provider", mode="before")
    @classmethod
    def _stripped(cls, value: Any) -> str:
        return str(value or "").strip()

    @field_validator("environment", mode="before")
    @classmethod
    def _an_environment(cls, value: Any) -> Optional[str]:
        name = str(value or "").strip()
        if not name:
            return None
        if not is_valid_environment(name):
            raise ValueError(f"{name!r} is not a valid environment name")
        return name

    @property
    def allocation_given(self) -> bool:
        """Whether the request names a token allocation at all — ``null`` (release it) included."""
        return "token_allocation" in self.model_fields_set

    @property
    def main_agent_given(self) -> bool:
        return "main_agent_id" in self.model_fields_set

    @property
    def mode_fields(self) -> dict[str, Any]:
        """The agent-mode fields, the own machine and a confirmed move as given, for the hub's ``deploy`` (which
        owns their meaning)."""
        return self.model_dump(
            include={
                "agent_mode",
                "channels",
                "idle_pause_seconds",
                "identity",
                "node_id",
                "confirm_move",
                "move_sharing",
            },
            exclude_none=True,
        )


class DeployRunning(RuntimeError):
    """A deploy of this project is already running; a second would race it for the same placement."""


class AlreadyPlaced(RuntimeError):
    """The main agent runs on another machine than the one this deploy names, and no move was confirmed."""

    def __init__(self, agent: str, machine: str, deployment_id: str) -> None:
        super().__init__(
            f"{agent} already runs on {machine}. Nothing was deployed. To move it here, deploy again with "
            "confirm_move (CLI: --move)."
        )
        self.machine = machine
        self.deployment_id = deployment_id


class SeveralPlacements(RuntimeError):
    """Several running placements match a deploy that names none of them."""

    def __init__(self, agent: str, environment: str, rows: list["Deployment"]) -> None:
        self.deployments = [
            {"id": str(row.id), "name": row.name, "created": str(row.created_date or "")} for row in rows
        ]
        listed = "; ".join(f"{d['id']} (made {d['created'][:16]})" for d in self.deployments)
        super().__init__(
            f"{agent} has {len(rows)} deployments in {environment}: {listed}. Nothing was deployed. Update the one you "
            "mean from its card (CLI: --deployment <id>), or delete the others."
        )


@dataclass
class DeployContext:
    """What one deploy's steps share: what was asked, then what the steps found. ``token_allocation`` keeps
    ``Project.plan_deployment``'s meaning (omitted: unchanged). ``agent`` is the main agent, or None."""

    project: "Project"
    agent: Optional["Agent"]
    actor: "TypeId"
    environment: Optional[str]
    provider: Optional[str]
    token_allocation: Any
    machine_size: Optional[str] = None
    #: The planned placement asked for; none: the plan makes a new one.
    deployment_id: Optional[str] = None
    deployment: Optional["Deployment"] = None
    ready: Optional["ReadinessSpec"] = None
    values: Optional[dict[str, dict[str, str]]] = field(default=None, repr=False)
    references: dict[str, dict[str, Any]] = field(default_factory=dict)
    monitor_key: bool = False
    accept_missing: bool = False
    source_kind: str = "commit"
    source_ref: Optional[str] = None
    #: ``DeployRequest.mode_fields``, sent with the hub's deploy.
    mode_fields: dict[str, Any] = field(default_factory=dict)
    #: The deployment a confirmed move takes to another machine, as it was: until the move succeeds, its old
    #: machine still runs it.
    move_from: Optional["Deployment"] = None


@dataclass(frozen=True)
class DeployStep:
    """One step of the deploy: its child's name on the activity, how a screen reads it, and the work. A step that
    answers a string has it shown as its end. An ``inline`` step runs before the request is answered, so its
    refusal is the answer; the others run after it."""

    name: str
    label: str
    run: Callable[[DeployContext], Awaitable[object]]
    inline: bool = False


async def _share_dependencies(ctx: DeployContext) -> None:
    # Its ``hub:`` dependencies are fetched on the machine with the main agent's own login.
    from flow_sdk.builtin.hub_dependencies import share_hub_dependencies  # noqa: PLC0415

    if ctx.agent is not None:
        await share_hub_dependencies(ctx.agent, ctx.project)


async def _continuable(ctx: DeployContext) -> list["Deployment"]:
    """This project's placements with the same main agent on the provider and in the environment this deploy names.
    A placement of another agent (or of none) is never one of them, nor is one person's copy of a private template,
    nor one that others use differently: publishing Shared beside a private deployment leaves that one as it is.

    On the person's own machine (``node_id``): the placement already on it, else one planned for an own machine and on
    none yet (a deploy refused or taken back). Naming any other would put it there."""
    from flow_sdk.builtin.cloud_deploy import DEFAULT_CLOUD_ENVIRONMENT, DEFAULT_CLOUD_PROVIDER  # noqa: PLC0415
    from flow_sdk.builtin.deployment import Deployment  # noqa: PLC0415
    from flow_sdk.config import ComputeProviderType  # noqa: PLC0415

    node_id = ctx.mode_fields.get("node_id")
    provider = ComputeProviderType.USER_MACHINE.value if node_id else ctx.provider or DEFAULT_CLOUD_PROVIDER
    environment = ctx.environment or DEFAULT_CLOUD_ENVIRONMENT
    mode = ctx.mode_fields.get("agent_mode")
    rows = [
        row
        for row in await Deployment.get_all({"match": {"parent_type_id": str(ctx.project.typeid)}})
        if row.target.provider == provider
        and (row.environment or DEFAULT_ENVIRONMENT) == environment
        and row.main_agent_id == _main_typeid(ctx)
        and not row.template_deployment_id
        and (mode is None or row.agent_mode == mode)
    ]
    if node_id:
        return [r for r in rows if r.compute_node_id == node_id] or [r for r in rows if r.compute_node_id is None]
    return [r for r in rows if r.compute_node_id] or rows


async def _unplaced(ctx: DeployContext) -> Optional[str]:
    """The placement a deploy that names none continues (:func:`_continuable`), planned or already on a machine, so
    its stored values, its conversations and the triggers that run on it keep their deployment id. The hub brings a
    placed one's machine to the new commit in place. None: the deploy plans a new one."""
    return next((str(row.id) for row in await _continuable(ctx)), None)


async def _refuse_several(ctx: DeployContext) -> None:
    """More than one running placement could be the one meant: guessing would leave people talking to the other."""
    if ctx.deployment_id or ctx.move_from:
        return
    placed = [row for row in await _continuable(ctx) if row.compute_node_id]
    if len(placed) > 1:
        name = (ctx.agent.name or str(ctx.agent.id)) if ctx.agent is not None else ctx.project.name or "The project"
        raise SeveralPlacements(name, ctx.environment or "", placed)


async def _shared_placements(ctx: DeployContext, rows: Optional[list] = None) -> list["Deployment"]:
    """The main agent's shared placements of the project (``rows``, default: all of them): not private, not a
    per-person template. Empty for a deploy with no agent or a private one — those never meet another placement."""
    from flow_sdk.builtin.deployment import Deployment  # noqa: PLC0415

    if ctx.agent is None or ctx.mode_fields.get("agent_mode") == AgentMode.PRIVATE:
        return []
    if rows is None:
        rows = await Deployment.get_all({"match": {"parent_type_id": str(ctx.project.typeid)}})
    return [
        row
        for row in rows
        if row is not None
        and row.main_agent_id == _main_typeid(ctx)
        and row.agent_mode != AgentMode.PRIVATE
        and not row.template_deployment_id
    ]


async def _placed_elsewhere(ctx: DeployContext) -> Optional["Deployment"]:
    """The main agent's deployment on another machine than the one this deploy names, which deploying would have to
    move. None when it already runs there (a redeploy) or nowhere else. A cloud deploy only moves it off a person's
    own machine. The deploy dialogs ask the same question (``MoveDeployment.tsx``)."""
    from flow_sdk.builtin.cloud_deploy import DEFAULT_CLOUD_PROVIDER  # noqa: PLC0415
    from flow_sdk.builtin.deployment import Deployment  # noqa: PLC0415
    from flow_sdk.config import ComputeProviderType  # noqa: PLC0415

    node_id = ctx.mode_fields.get("node_id")
    rows = None
    if ctx.deployment_id:
        # A named deployment with no provider and no node is a redeploy of it, wherever it is.
        if not node_id and not ctx.provider:
            return None
        rows = [await Deployment.get_by_id(ctx.deployment_id)]
    placed = [
        row
        for row in await _shared_placements(ctx, rows)
        if row.target.provider != ComputeProviderType.LOCAL and row.compute_node_id
    ]
    if node_id:
        return None if any(row.compute_node_id == node_id for row in placed) else next(iter(placed), None)
    provider = ctx.provider or DEFAULT_CLOUD_PROVIDER
    if any(row.target.provider == provider for row in placed):
        return None
    return next((row for row in placed if row.target.provider == ComputeProviderType.USER_MACHINE.value), None)


async def _machine_name(row: "Deployment") -> str:
    """The name of the machine *row* runs on, as the hub knows it; the deployment's own name when it cannot say."""
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415

    try:
        node = await HubProxy.call("GET", "compute_node", row.compute_node_id, quiet=True)
    except HubError:
        node = None
    return str((node or {}).get("name") or row.name)


def _main_typeid(ctx: DeployContext) -> Optional[str]:
    return str(ctx.agent.typeid) if ctx.agent is not None else None


async def _person_allocation(ctx: DeployContext, deployment_id: Optional[str]) -> Any:
    """The budget a plan sends. A new private deployment asked for without one (the CLI) gets the publish dialog's
    default for each person, from the first budget the caller may allocate from: without it everyone spends the
    owner's own default budget, and one person can use it up for all. One that exists keeps what it has."""
    from flow_sdk.builtin.agentic_process.model_tiers import CLAUDE_CLI_ALIASES, is_model_tier  # noqa: PLC0415
    from flow_sdk.instance_settings.llm_endpoint import fetch_hub_llm_endpoints  # noqa: PLC0415

    private = ctx.agent is not None and ctx.mode_fields.get("agent_mode") == AgentMode.PRIVATE
    if ctx.token_allocation is not _UNSET or deployment_id or not private:
        return ctx.token_allocation
    source = next((e for e in await fetch_hub_llm_endpoints() if e.enabled and e.can_allocate), None)
    if source is None:
        return _UNSET
    # Always a size: any other name pins the budget to it, and the hub refuses one its source does not list.
    size = CLAUDE_CLI_ALIASES.get(ctx.agent.model, ctx.agent.model)
    return TokenAllocationSpec(
        source=str(source.typeid),
        cost_usd_per_day=PERSON_CAP_USD_PER_DAY,
        model=size if is_model_tier(size) else PERSON_MODEL,
    )


async def _plan(ctx: DeployContext) -> None:
    # The hub makes a new placement for a plan that names none: a redeploy names the one it continues.
    from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415

    async def plan(deployment_id: Optional[str]):
        return await ctx.project.plan_deployment(
            ctx.environment,
            provider=ctx.provider,
            token_allocation=await _person_allocation(ctx, deployment_id),
            deployment_id=deployment_id,
            main_agent=ctx.agent,
            mode_fields=ctx.mode_fields,
        )

    if ctx.deployment_id:
        ctx.deployment = await plan(ctx.deployment_id)
        return
    found = str(ctx.move_from.id) if ctx.move_from else await _unplaced(ctx)
    try:
        ctx.deployment = await plan(found)
    except HubError as exc:
        # A row the hub no longer has (its placement was removed there) is not one to continue.
        if not found or exc.status_code != 404:
            raise
        # Dropped here too, or every later deploy would find it first and plan yet another placement.
        from flow_sdk.builtin.deployment import Deployment  # noqa: PLC0415

        await Deployment.mirror_hub_row({"id": found}, "delete")
        ctx.move_from = None
        ctx.deployment = await plan(None)


async def _store_values(ctx: DeployContext) -> None:
    # Into the placement's own store, the one the readiness gate reads next; the hub places all of it on the machine.
    from flow_sdk.builtin.credential_service import (  # noqa: PLC0415
        credential_named,
        save_credential,
        set_credential_by_name,
        template_named,
    )
    from flow_sdk.schema.data_spec.credential_contract import SCOPE_USER  # noqa: PLC0415

    deployment_id = str(ctx.deployment.id)
    for name, values in (ctx.values or {}).items():
        # A credential the project never declared (an agent requirement with no credential asset behind it) and a bare
        # variable the agent reads by name (``{VAR: {VAR: value}}``) have nothing to fill. Declared for this person,
        # not in the project: a deploy must not dirty the checkout it deploys.
        if not (await credential_named(name, ctx.project) or await template_named(name)):
            bare = list(values) == [name]
            await save_credential(
                manifest={"name": "" if bare else name, "vars": {var: {} for var in values}},
                scope=SCOPE_USER,
                values=values,
                deployment_id=deployment_id,
                auto_declare=True,
            )
            continue
        await set_credential_by_name(name, values, project_id=str(ctx.project.id), deployment_id=deployment_id)
    await _store_vault_refs(ctx)


async def _store_vault_refs(ctx: DeployContext) -> None:
    # Which vault a variable is read from is this placement's setting, not the project's: the machine signs in to the
    # vault and reads the value itself, so no value passes through here and the checkout being deployed stays clean.
    # A typed value takes its variable's reference off, or the machine would go on reading the vault instead.
    from flow_sdk.secrets.hub import save_vault_refs  # noqa: PLC0415

    typed = {var for values in (ctx.values or {}).values() for var in values}
    picked = {
        var: SecretRefSpec.model_validate(ref)
        for refs in (ctx.references or {}).values()
        for var, ref in refs.items()
        if var not in typed
    }
    if picked or typed:
        await save_vault_refs(str(ctx.deployment.id), picked, drop=typed)


class MonitorKeyRefusal(StrEnum):
    """Why the hub made no read-only cloud key (its ``data.error_code``); mirrors the hub's own enum."""

    DEPLOYMENT_DELETING = "monitor_key_deployment_deleting"
    VARIABLE_IS_PLAIN = "monitor_key_variable_is_plain"
    VARIABLE_TAKEN = "monitor_key_variable_taken"
    NOT_SET_UP = "monitor_key_not_set_up"
    OWN_KEY_ONLY = "monitor_key_own_key_only"


#: What the person deploying can do about each refusal; ``{variable}`` is the name the key would be stored as.
_MONITOR_KEY_FIXES = {
    MonitorKeyRefusal.DEPLOYMENT_DELETING: "this deployment is being deleted. Deploy again once it is gone.",
    MonitorKeyRefusal.VARIABLE_IS_PLAIN: (
        "{variable} is set on this deployment as a plain value. Delete it in the deployment's Settings, then deploy again."
    ),
    MonitorKeyRefusal.VARIABLE_TAKEN: (
        "{variable} already holds another secret on this deployment. Delete it in the deployment's Settings, then deploy again."
    ),
    MonitorKeyRefusal.NOT_SET_UP: (
        "this hub cannot make Google Cloud keys. Set your own read-only key in the agent's Settings instead."
    ),
    MonitorKeyRefusal.OWN_KEY_ONLY: (
        "keys from this hub's cloud are for its own team. Set {variable} to a read-only key of your own cloud."
    ),
}


async def _make_monitor_key(ctx: DeployContext) -> None:
    # The hub makes the key, stores it as the placement's own value and places it on the machine: it never comes back here.
    if not ctx.monitor_key:
        return
    from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415

    try:
        await ctx.deployment.renew_monitor_key(ctx.agent)
    except HubError as exc:
        fix = _MONITOR_KEY_FIXES.get(exc.code or "")
        data = exc.data if isinstance(exc.data, dict) else {}
        why = fix.format(variable=data.get("variable") or "The key's variable") if fix else str(exc)
        raise RuntimeError(f"Cannot make the read-only cloud key: {why}") from exc


async def _check_readiness(ctx: DeployContext) -> str:
    # The gate, before a machine is paid for: a connection the machine may not use refuses once, so the person sees
    # what is missing, and is reported when they publish without it. Funding and credentials are only reported.
    from flow_sdk.builtin.readiness import NotReady, readiness  # noqa: PLC0415

    ctx.ready = await readiness(ctx.agent, ctx.deployment, project=ctx.project)
    if not ctx.ready.ready and not ctx.accept_missing:
        raise NotReady(ctx.ready, ctx.deployment)
    if ctx.agent is None:
        return ""
    tools = [i.fix for i in ctx.ready.advisories() if i.requirement.kind == REQUIREMENT_TOOL]
    without = [f"Published without {i.connection or i.requirement.name}: {i.fix}" for i in ctx.ready.items if i.blocks]
    warnings = [*funding_warnings(ctx.agent, ctx.ready), *credential_warnings(ctx.ready), *tools, *without]
    return "; ".join(dict.fromkeys(warnings))


def funding_warnings(agent: "Agent", ready: "ReadinessSpec") -> list[str]:
    """The funding a deploy proceeds without, said to the person deploying: one sentence per missing item."""
    return [
        f"No LLM funding for {agent.name or agent.id}: {item.fix}"
        for item in ready.advisories()
        if item.requirement.kind == REQUIREMENT_FUNDING
    ]


def credential_warnings(ready: "ReadinessSpec") -> list[str]:
    """The credentials a deploy proceeds without: one sentence per missing item, names only."""
    return [
        f"Secret {item.requirement.name} missing: set it in the agent's Settings, under Environment; machines get it then"
        for item in ready.advisories()
        if item.requirement.kind in (REQUIREMENT_CREDENTIAL, REQUIREMENT_VARIABLE)
    ]


def dependency_blockers(data: Any) -> list[str]:
    """One sentence per required dependency the hub could not fetch, from its refusal's ``data.dependencies``:
    ``"<name>: <reason> — <fix>"``. Empty when the refusal is not about dependencies."""
    deps = data.get("dependencies") if isinstance(data, dict) else None
    out: list[str] = []
    for dep in deps if isinstance(deps, list) else []:
        if not isinstance(dep, dict) or not dep.get("required", True) or dep.get("state") == "ready":
            continue
        name = str(dep.get("name") or dep.get("source") or "dependency")
        reason = str(dep.get("reason") or dep.get("state") or "not ready")
        fix = str(dep.get("fix") or "")
        out.append(f"{name}: {reason}" + (f" — {fix}" if fix else ""))
    return out


#: How the deploy of a running deployment ends: its new version is delivered, and runs later.
_UPGRADE_WAITS = (
    "The new version was delivered. It runs once the agent has been quiet for ten minutes, or sooner if its machine "
    "goes to sleep, and your IT conversation says how it went."
)


async def _start_machine(ctx: DeployContext) -> Optional[str]:
    from flow_sdk.builtin.cloud_deploy import deploy_entity_to_cloud, wait_until_placed  # noqa: PLC0415
    from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415
    from flow_sdk.schema.data_spec.hub_failure_spec import HubFailureKind  # noqa: PLC0415

    try:
        answer = await deploy_entity_to_cloud(
            ctx.project,
            ctx.environment,
            provider=ctx.provider,
            require=ctx.ready.value_names(),
            deployment_id=str(ctx.deployment.id),
            machine_size=ctx.machine_size or (getattr(ctx.agent, "machine_size", None) if ctx.agent else None),
            main_agent_id=_main_typeid(ctx),
            source_kind=ctx.source_kind,
            source_ref=ctx.source_ref,
            mode_fields=ctx.mode_fields,
        )
    except HubError as exc:
        # A transport failure (the load balancer dropped the answer): the hub's push into the local row is the answer.
        if exc.status_code == 0 and exc.kind is HubFailureKind.OFFLINE:
            logger.warning("deploy of %s lost the hub's answer (%s); waiting for its push", ctx.project.id, exc)
            # A move's row already has a machine: the one it is leaving is not the answer.
            await wait_until_placed(
                str(ctx.deployment.id), leaving=ctx.move_from.compute_node_id if ctx.move_from else None
            )
            return None
        if blockers := dependency_blockers(exc.data):
            # Said as what to do, not as a status code: the person deploying reads this.
            raise RuntimeError("Cannot deploy: " + "; ".join(blockers)) from exc
        raise
    return _UPGRADE_WAITS if (answer.get("deployment") or {}).get("pending_upgrade") else None


async def _start(ctx: DeployContext) -> Optional[str]:
    said = [await _start_machine(ctx), await _answer_channels(ctx)]
    return " ".join(filter(None, said)) or None


async def _answer_channels(ctx: DeployContext) -> Optional[str]:
    """The channels connected before the agent was published are answered from where it now runs — except one a person
    paused, and one something answers already (a deployment on this computer, another place). The deployment stands
    either way: what stayed behind is said, and a person moves it from the channel's own page."""
    from flow_sdk.builtin.agent_serve import serving_deployments  # noqa: PLC0415
    from flow_sdk.builtin.data_source import SourceStatus  # noqa: PLC0415

    if ctx.agent is None:
        return None
    stayed = []
    try:
        agent = str(ctx.agent.typeid)
        here = any(str(d.main_agent_id or "") == agent for d in await serving_deployments())
        for channel in await ctx.agent.channels():
            if channel.status == SourceStatus.DISABLED:
                continue
            try:
                where = await channel.answer_from(str(ctx.deployment.id), answered_here=here)
            except Exception:  # noqa: BLE001 -- said above
                logger.warning("channel %s still delivers where it did", channel.id, exc_info=True)
                where = "could not be moved"
            if where:
                stayed.append(f"{channel.name or channel.provider} ({where})")
    except Exception:  # noqa: BLE001 -- said above
        logger.warning("could not read the channels of %s", ctx.agent.id, exc_info=True)
        return "Could not check its channels: open each one to see where it is delivered."
    if not stayed:
        return None
    return f"Not answered by this deployment: {', '.join(stayed)}. To move a channel, open it and change Delivered to."


#: First, only when the person asked for it and the project's checkout has something to commit or push.
COMMIT_STEP = DeployStep(
    "commit", "Commit and push your changes", lambda ctx: ctx.project.commit_and_push(), inline=True
)

DEPLOYMENT_STEPS = [
    # A deploy names a project the hub has to already know, at the version being deployed: published every time
    # (a git-backed project pushes its HEAD — a no-op when the hub has it — or refuses uncommitted/unpushed work).
    DeployStep("publish", "Publish the project", lambda ctx: _publish(ctx), inline=True),
    DeployStep("dependencies", "Share its dependencies", _share_dependencies, inline=True),
    DeployStep("plan", "Plan the deployment", _plan, inline=True),
    DeployStep("values", "Store the values you typed", _store_values, inline=True),
    DeployStep("monitor_key", "Make the read-only cloud key", _make_monitor_key, inline=True),
    # The gate: a missing blocking item refuses the deploy until the person accepts it; a missing secret warns.
    DeployStep("readiness", "Check what it needs", _check_readiness, inline=True),
    # A private deployment starts none: its people's machines start when they come.
    DeployStep("machine", "Make it available", _start),
]


async def _publish(ctx: DeployContext) -> None:
    await ctx.project.ensure_on_hub()
    if ctx.agent is not None:
        await ctx.agent.ensure_on_hub(ctx.actor, force=True)


async def _record_deploy_failed(deployment: "Deployment", reason: str) -> None:
    """The placement says it failed, and why: otherwise its row reads as if the machine were on its way."""
    deployment.status = deployment.status.model_copy(update={"sync_state": "error", "message": reason})
    await deployment.save()


async def _tell_deploy_failed(project: "Project", reason: str) -> None:
    """A deploy that failed after the request was answered is told to the person, not only logged."""
    from flow_sdk.notifications.desktop import notify_desktop  # noqa: PLC0415

    try:
        await notify_desktop(
            "deploy_failed", title=f"Deploy of {project.name or project.id} failed", body=reason, level="error"
        )
    except Exception:  # noqa: BLE001 -- the activity row still carries the failure
        logger.warning("could not tell the deploy failure of %s", project.id, exc_info=True)


async def run_deployment_steps(
    project: "Project",
    actor: "TypeId",
    main_agent: Optional["Agent"] = None,
    environment: Optional[str] = None,
    *,
    provider: Optional[str] = None,
    token_allocation: Any = _UNSET,
    machine_size: Optional[str] = None,
    deployment_id: Optional[str] = None,
    values: Optional[dict[str, dict[str, str]]] = None,
    references: Optional[dict[str, dict[str, Any]]] = None,
    monitor_key: bool = False,
    source_kind: str = "commit",
    source_ref: Optional[str] = None,
    mode_fields: Optional[dict[str, Any]] = None,
    commit_changes: bool = False,
    accept_missing: bool = False,
) -> dict[str, Any]:
    """``DEPLOYMENT_STEPS`` under *project*'s ``deploy`` activity, each as its child — running, then done or failed
    with its error — then the activity's end. The ``inline`` steps run first, a failure raised to the caller (and
    ending the activity); the rest run after this returns, a failure told only on the activity. ``deployment_id``
    names the planned placement the deploy is for; none plans a new one. ``commit_changes`` puts ``COMMIT_STEP``
    first when the checkout has changes; ``accept_missing`` goes on without what readiness would refuse.

    The answer: where the activity reports, and the placement it lands on. Single-flight per project: a deploy
    already running raises :class:`DeployRunning`. A main agent that runs on another machine raises
    :class:`AlreadyPlaced`, before anything is done, unless ``mode_fields`` confirms the move.
    """
    from flow_sdk.activity import Activity  # noqa: PLC0415
    from flow_sdk.builtin.cloud_deploy import default_cloud_environment  # noqa: PLC0415
    from flow_sdk.cloud_client.hub_proxy import DEPLOY_TIMEOUT  # noqa: PLC0415
    from flow_sdk.request_context.detached import create_detached_task  # noqa: PLC0415

    ctx = DeployContext(
        project,
        main_agent,
        actor,
        # The deploy dialog's own default: a deploy that names no environment (the CLI) continues the placement
        # the dialog made, never a second one beside it in another environment.
        environment or default_cloud_environment(),
        provider,
        token_allocation,
        machine_size,
        deployment_id,
        values=values,
        references=dict(references or {}),
        monitor_key=monitor_key,
        accept_missing=accept_missing,
        source_kind=source_kind,
        source_ref=source_ref,
        mode_fields=dict(mode_fields or {}),
    )
    if elsewhere := await _placed_elsewhere(ctx):
        if not ctx.mode_fields.get("confirm_move"):
            name = main_agent.name or str(main_agent.id)
            raise AlreadyPlaced(name, await _machine_name(elsewhere), str(elsewhere.id))
        ctx.move_from = elsewhere
    await _refuse_several(ctx)
    steps = (
        [COMMIT_STEP, *DEPLOYMENT_STEPS] if commit_changes and await project.has_work_to_push() else DEPLOYMENT_STEPS
    )
    subject = str(project.typeid)
    try:
        # Held for as long as the hub may take to place the machine; a holder past it is claimable again.
        root = Activity.try_claim(DEPLOY_ACTIVITY, subject_entity=subject, timeout_seconds=int(DEPLOY_TIMEOUT.read))
    except RuntimeError as exc:
        raise DeployRunning(f"{project.name or project.id} is already being deployed") from exc
    # The whole outline before any step starts: every step is on the screen, pending, at once.
    root.label(f"Deploy {project.name or project.id}").plan(
        [{"name": step.name, "label": step.label} for step in steps]
    )

    async def run(steps: list[DeployStep]) -> Optional[str]:
        """Run *steps*; what the last one said."""
        message = None
        for step in steps:
            node = root.child(step.name).label(step.label)
            try:
                message = await step.run(ctx)
            except BaseException as exc:
                node.fail(str(exc) or type(exc).__name__)
                raise
            message = message if isinstance(message, str) and message else None
            node.done(message)
        return message

    async def run_after_the_answer(steps: list[DeployStep]) -> None:
        try:
            ended = await run(steps)
        except BaseException as exc:
            reason = str(exc) or type(exc).__name__
            root.fail(reason)
            logger.warning("cloud deploy of %s failed: %s", subject, exc)
            if ctx.move_from is None:  # a failed move leaves the deployment running where it was
                await _record_deploy_failed(ctx.deployment, reason)
            if not ctx.mode_fields.get("node_id"):  # a deploy to your own machine shows its failure in its dialog
                await _tell_deploy_failed(project, reason)
            return
        root.done(ended)

    try:
        await run([step for step in steps if step.inline])
    except BaseException as exc:
        root.fail(str(exc) or type(exc).__name__)
        raise
    create_detached_task(
        run_after_the_answer([step for step in steps if not step.inline]),
        name=f"project-deploy:{project.id}",
    )
    return {
        "activity": {"path": DEPLOY_ACTIVITY, "subject_entity": subject},
        "deployment_id": str(ctx.deployment.id),
    }


__all__ = [
    "COMMIT_STEP",
    "DEPLOY_ACTIVITY",
    "DEPLOYMENT_STEPS",
    "AlreadyPlaced",
    "DeployRequest",
    "DeployRunning",
    "SeveralPlacements",
    "dependency_blockers",
    "run_deployment_steps",
]

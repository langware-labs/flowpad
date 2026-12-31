"""Deployment — the one placement record: this thing runs on that machine.

Every placement is this entity, whatever is placed and wherever it lands:

    Agent       → its loop on this computer, or a box of its own
    Project     → its web apps on a dev server, or a box of its own
    ComputeNode → the machine's own placement: its admin services (the box's
                  FlowPad), and on this computer the credential binding every
                  process without a deployment of its own reads
    GCP/AWS/…   → an inventoried cloud resource (the resource's own kind rides
                  on ``origin.kind`` — the kind of what it carries)

Two axes, each declared exactly once:

* the PARENT          — WHAT is placed (:attr:`Deployment.element_type`). There is
  no stored ``kind``: an entity's kind is derived (``docs/ontology.md`` rule 1),
  and what a placement serves is its endpoints' ``subkind``.
* ``target.provider`` — WHERE it runs: ``local``, ``e2b``, ``gcp``, ``aws``, …
  A provider is a *type of deployment*, never a parent of anything.

A box (a ``ComputeNode``) hosts deployments; on this computer many, in the cloud
one each. ``identity`` says who a box logs in as for it.

**Parenting: a Deployment is a child of the deployed element**, and the chain
reaches a Project. ``artifact_id`` is a REFERENCE, not parenting — an Artifact
is how the thing was generated, and lives in its own project under its own
parent.

**Ids are UUID v4, minted once, and identical on the hub and here** — which is
exactly what the inherited ``remote`` flag already promises ("has a hub
counterpart at the same id"). There is no derived id: re-running a deploy
converges through :meth:`find_existing`, never through a key baked into the id.
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Literal, Optional

from pydantic import BaseModel, PrivateAttr, field_validator

from flow_sdk._compat import UTC
from flow_sdk.api.api_types.api_field import APIField, Sharing
from flow_sdk.api.api_types.identifier import is_valid_entity_id
from flow_sdk.builtin.agentic_process.system_prompt import launch_surface_fields
from flow_sdk.core import Entity, action
from flow_sdk.schema.data_spec.credential_contract import DEFAULT_ENVIRONMENT
from flow_sdk.schema.data_spec.deployment_secrets_spec import DeploymentSecretsSpec, hub_store
from flow_sdk.schema.data_spec.project_version_spec import LocalVersionSpec, PendingUpgradeSpec
from flow_sdk.schema.data_spec.returned_value_spec import ExitCode
from flow_sdk.schema.data_spec.service_endpoint_spec import EndpointDeclaration
from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.schema.types import EntityType
from flow_sdk.secrets.active import VaultUnread
from flow_sdk.stream_inbox._locks import keyed_loop_lock, new_registry
from flow_sdk.worldview.models import (
    AgentMode,
    ArtifactLinkSource,
    DeploymentObservation,
    DeploymentObservationKind,
    DeploymentStatus,
    DeploymentTarget,
)

if TYPE_CHECKING:
    from flow_sdk.api.api_types.identifier import TypeId
    from flow_sdk.builtin.agent import Agent
    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.schema.data_spec.returned_value_spec import PromptResult
    from flow_sdk.secrets import SecretStoreRef

#: Per event loop, per deployment (``stream_inbox/_locks``): ``keep_in``'s read-modify-write of a binding.
_SECRETS_LOCKS = new_registry()

#: Per event loop, per parent: a placement's lookup and create (``upsert``, ``this_computer``).
_UPSERT_LOCKS = new_registry()

#: Background hub reconciles in flight, per parent typeid (:meth:`Deployment.reconcile_soon`).
_RECONCILES: dict[str, Any] = {}

#: Who a box logs in as for a deployment: nobody, the placed agent's own identity, an identity of this
#: placement alone (``deployment``), or its owner.
DeploymentIdentity = Literal["none", "agent", "deployment", "user"]

#: Providers that place a resource on a ComputeNode, so ``origin.external_id``
#: names that node. An inventoried ``gcp`` resource is not node-backed — its
#: ``external_id`` is the provider's own resource name.
#:
#: The UNION of every tier's node providers. The hub allocates ``e2b`` /
#: ``docker`` / ``gcp_vm`` boxes; ``user_machine`` is a machine its owner
#: enrolled with ``flow connect``, which the hub never allocates and so does not
#: list. ``local_machine`` is a hub's own host running a node's isolated instance --
#: a local hub (``DEPLOY_ENV=local``) only. A hub-adopted ``gcp_vm`` placement used to resolve ``compute_node_id``
#: to None here — unaddressable, and refused by every "provider in
#: NODE_PROVIDERS" validation — because this set only knew the providers THIS
#: tier could place on.
NODE_PROVIDERS = frozenset({"local", "local_machine", "e2b", "docker", "gcp_vm", "user_machine"})
#: The machines the hub makes for a placement. Deploying there is the owner's approval to install what the
#: agent declares; every other provider is somebody's own computer.
HUB_MADE_PROVIDERS = frozenset({"e2b", "docker", "gcp_vm"})

logger = logging.getLogger(__name__)


#: How long entering standby waits for the answer being given: short of the time a request to a machine may take.
STANDBY_WAIT_SECONDS = 30.0


class AgentUnavailable(RuntimeError):
    """The placed agent is missing (``NOT_FOUND``) or disabled (``REFUSED``).

    Raised by the process primitive; a boundary that forms an answer turns it
    into one with ``exit_code`` — the two cases are different answers, and a
    bare ``RuntimeError`` left a caller no way to tell them apart.
    """

    def __init__(self, message: str, exit_code: ExitCode):
        super().__init__(message)
        self.exit_code = exit_code

    def answer(self) -> "PromptResult":
        """This as the answer a launch gives: refused, or no such agent."""
        from flow_sdk.schema.data_spec.returned_value_spec import PromptResult  # noqa: PLC0415

        make = PromptResult.refused if self.exit_code is ExitCode.REFUSED else PromptResult.not_found
        return make(str(self))


class DeploymentActionError(RuntimeError):
    """A placement verb the caller has to fix. ``status_code`` and ``data`` ride to HTTP."""

    def __init__(self, message: str, status_code: int = 400, data: Optional[dict[str, Any]] = None):
        super().__init__(message)
        self.status_code = status_code
        self.data = data


async def _hub_made_variable(agent: Optional["Agent"]) -> str:
    """The variable ``agent``'s ``hub_made`` credential requirement stores the hub-made key in: the one the
    requirement names, else the one its credential holds when it holds exactly one. ``""`` -- the hub's default
    name -- when that is not one variable: never a guess among several."""
    if agent is None:
        return ""
    dep = next((d for d in (agent.dependencies or {}).values() if d.hub_made), None)
    if dep is None or not isinstance(dep.credential, str):
        return ""
    if dep.vars:
        held = list(dep.vars.values())
        return held[0] if len(held) == 1 else ""
    from flow_sdk.builtin.asset_publishing import owning_project  # noqa: PLC0415
    from flow_sdk.builtin.credential_service import credential_named  # noqa: PLC0415

    spec = await credential_named(dep.credential, await owning_project(agent))
    held = spec.stored_var_names() if spec is not None else []
    return held[0] if len(held) == 1 else ""


def _bare_node_id(node_id: str) -> str:
    """A node id without its ``compute_node-`` TypeId prefix.

    A hub-created placement records its node as a TypeId string while
    ``ComputeNode._local_id()`` is the bare uuid, so an unnormalized comparison
    read every hub-created row as "not here" — on the box it runs on too.
    """
    prefix = "compute_node-"
    return node_id[len(prefix) :] if node_id.startswith(prefix) else node_id


class MachineProblemsSpec(DataSpec):
    """What a deployment's machine still lacks for it (``GET deployment/<id>/tool_problems``), read by the hub's
    health sweep. Names and reasons only, never a value."""

    #: ``{tool: why}`` — declared tools not installed here.
    tool_problems: dict[str, str] = {}
    #: ``{VAR: why}`` — variables the deployment points at a vault this machine cannot read them from.
    vault_problems: dict[str, VaultUnread] = {}


class PlacementOrigin(BaseModel):
    """Where a placement lives: the ComputeNode it runs on, or the provider's own resource.

    Not a ``CloudOrigin``. A record identity has a key from birth; a placement is created
    before it is placed (``external_id`` stays empty until a node is allocated) and its
    ``provider`` is the tier that placed it, which is load-bearing here and not identity
    there. The hub's ``Deployment.origin`` has this exact shape.
    """

    kind: str = ""
    provider: str = ""
    external_id: str = ""
    url: str = ""


class Deployment(Entity):
    """A provider-neutral placement and observation record."""

    # A remote placement's hub row owns the machine: deleting here without the hub would leave
    # the machine running with no handle to it.
    owns_hub_delete: ClassVar[bool] = True

    type: str = APIField(default=EntityType.DEPLOYMENT.value)
    name: str = APIField(description="Display name")
    #: Who the machine logs in as for this placement: ``agent`` (the placed agent's own identity),
    #: ``deployment`` (an identity of this placement alone), ``user`` (its owner), ``none`` (not logged in).
    #: Resolved server-side, never from a request.
    identity: DeploymentIdentity = APIField(
        default="none", description="Who the box logs in as: none, agent, deployment or user"
    )
    #: The one agent (``agent-<uuid>``) that answers every call on this box; ``None`` = no agent (web only).
    #: Defaults from the project's ``main_agent`` recommendation (flow.json); stored here, never in git.
    main_agent_id: str | None = APIField(default=None, description="The agent that answers every call here")
    #: When this placement answers from (ISO), set by the hub for a person's placement made by a message: that
    #: message is an arrival here, not history (``agent_serve.bound_at``). None: from when it was bound.
    answers_from: Optional[str] = APIField(default=None)
    #: The hub's agent mode, kept as the hub wrote it so this machine's screens read it: ``private`` is a template
    #: -- each person who talks to the agent gets their own placement of it, on ``channels``, paused when idle.
    agent_mode: AgentMode = APIField(default=AgentMode.SHARED)
    channels: list[str] = APIField(default_factory=list)
    idle_pause_seconds: Optional[int] = APIField(default=None)
    #: On a person's placement: the private template it was made from, and whose it is.
    template_deployment_id: Optional[str] = APIField(default=None)
    person_key: Optional[str] = APIField(default=None)
    #: On a machine that adopted a hub placement: what kind of machine the hub says it is.
    machine_provider: str = APIField(default="", sharing=Sharing.PRIVATE)
    #: Declared command-line tools this machine lacks, by tool name: why, and what to do (``project_setup.prepare_tools``).
    #: The machine's own to write; the hub reads it there (``tool_problems`` action) so every other computer sees it.
    tool_problems: dict[str, str] = APIField(default_factory=dict)
    #: The main agent's launch overrides on this box (keys: ``PLACE_OVERRIDABLE_FIELDS``).
    main_agent_overrides: dict[str, Any] = APIField(
        default_factory=dict, description="Launch overrides for the main agent on this deployment"
    )
    #: What was deployed: a tag, a release or a commit (``source_ref`` names it; ``source_revision`` is the
    #: resolved commit actually on the box).
    source_kind: Literal["tag", "release", "commit"] = APIField(default="commit")
    source_ref: str | None = APIField(default=None, description="The tag / release name, or the commit")
    artifact_id: str | None = APIField(default=None, description="Referenced Artifact (not the parent)")
    artifact_link_source: ArtifactLinkSource | None = APIField(default=None)
    target: DeploymentTarget = APIField(description="Provider placement target — WHERE it runs")
    # PRIVATE: for a provider in ``NODE_PROVIDERS`` this `external_id` names a
    # LOCAL ComputeNode, so the field is only conditionally transportable — and a
    # per-field policy cannot say "sometimes". Nothing reads it on a receiver
    # (the only consumer is the local WorldView projection), so the safe answer
    # is also the free one.
    origin: PlacementOrigin | None = APIField(
        default=None,
        sharing=Sharing.PRIVATE,
        description="The cloud resource this places: the ComputeNode it runs on, or the provider's own resource",
    )
    status: DeploymentStatus = APIField(default_factory=DeploymentStatus)
    provider_labels: dict[str, str] = APIField(
        default_factory=dict,
        description="Provider-native labels and local-provider configuration",
    )
    observations: dict[DeploymentObservationKind, DeploymentObservation] = APIField(
        default_factory=dict,
        description="Provider-normalized cost, size, and activity observations",
    )
    source_revision: str | None = APIField(default=None)
    #: The number its machine gave the version it runs, counted per machine; None until its first upgrade.
    source_version: int | None = APIField(default=None, description="The running version's number")
    pending_upgrade: PendingUpgradeSpec | None = APIField(default=None, description="The update in progress")
    #: The credential environment processes placed here read their values from.
    #: ``development`` is this computer; a cloud placement defaults to ``production``.
    environment: str = APIField(
        default=DEFAULT_ENVIRONMENT,
        description="Credential environment: development (this computer) or a named one (production, staging, ...)",
    )
    #: The placement's own token allocation on the hub (an ``llm_endpoint`` typeid), set by planning it with a
    #: ``token_allocation``; blank = its agent spends its owner's capped default.
    llm_endpoint_typeid: str = APIField(default="", description="This placement's token allocation (hub LLM endpoint)")

    #: Where this placement's credential values live (the WHERE a credential never says). ``None``:
    #: this computer's — an agent's local deployment reads what the rest of this machine reads.
    #: PRIVATE: a store binding names this machine's files and vault.
    secrets: DeploymentSecretsSpec | None = APIField(
        default=None,
        sharing=Sharing.PRIVATE,
        description="Where credential values live here: a store, per-variable exceptions, extra required variables",
    )

    #: What this deployment DECLARES it exposes — every service it runs, what for, what it speaks and how
    #: to tell it is alive. Its ``ServiceEndpoint`` rows serve the declaration (:meth:`sync_endpoints`);
    #: a declared service no row serves is failing in the node's health report.
    exposes: list[EndpointDeclaration] = APIField(
        default_factory=list, description="The services this deployment declares it exposes"
    )
    #: A local agent deployment that RUNS: a subprocess on this machine running its loop
    #: (``builtin/agent_loop``). A placement processes are only spawned through does not.
    #: PRIVATE: this machine's own flag. The hub never holds it, so a hub refresh used to reset it to
    #: False and the box stopped its agent on the next resume.
    serving: bool = APIField(
        default=False,
        sharing=Sharing.PRIVATE,
        description="A local deployment that runs its own agent loop process",
    )
    #: The Python file that process runs instead of the stock loop; ``None`` runs the stock loop.
    snippet: str | None = APIField(default=None, description="The loop this deployment runs, when not the stock one")

    #: The deployed element, when the caller already had it. Not just a cache: a
    #: SHIPPED agent resolved off disk on a cold instance is never persisted, so
    #: reading it back by ``parent_type_id`` would find nothing at all.
    _element: Optional[Entity] = PrivateAttr(default=None)
    _element_attached: bool = PrivateAttr(default=False)
    #: The agent a LOCAL launch through this deployment opens (``Agent.local_deployment``); else the main one.
    _launch_agent: Optional[Entity] = PrivateAttr(default=None)

    def __init__(self, **data: Any) -> None:
        data["id"] = self.allocate_id(data)
        if "identity" not in data:
            # A box with a main agent logs in as it; ``user`` only when asked for.
            data["identity"] = "agent" if data.get("main_agent_id") else "none"
        super().__init__(**data)

    def assign_main_agent(self, main_agent_typeid: Optional[str]) -> bool:
        """Make ``main_agent_typeid`` (``agent-<uuid>``, or None) the agent answering here: the ONE place the
        login follows the main agent (``agent``, else ``none``; a box asked to log in as its ``user`` -- and
        this computer -- keep that) and its ``chat`` is declared. The old agent's overrides go with it.
        True when it changed; the caller saves."""
        main_agent_typeid = main_agent_typeid or None
        if self.main_agent_id == main_agent_typeid:
            return False
        self.main_agent_id, self.main_agent_overrides = main_agent_typeid, {}
        if self.identity != "user" and not self.is_this_computer:
            self.identity = "agent" if main_agent_typeid else "none"
        if main_agent_typeid and not any(d.name == "chat" for d in self.exposes):
            self.exposes = [
                *self.exposes,
                EndpointDeclaration.model_validate(
                    {"name": "chat", "subkind": "agent", "protocol": {"spec_kind": "api.chat.openai"}}
                ),
            ]
        return True

    def with_element(self, element: Optional[Entity]) -> "Deployment":
        """Attach the already-loaded deployed element. Returns self, for chaining."""
        self._element = element
        self._element_attached = element is not None
        return self

    # ── this computer ─────────────────────────────────────────────────────

    @classmethod
    async def this_computer(cls, *, save: bool = True) -> "Deployment":
        """This computer's own placement — the local ComputeNode's, found, else created once (a lookup,
        never a minted key). ``save=False`` (a dry run) returns an unsaved one instead of creating it.

        Its ``secrets`` are the binding every process without a deployment of its own reads with —
        terminals, ``flow credentials``, project setup — and it is where a project-less web app on this
        machine is served from. Its environment is not stored: it is the instance default
        (``development``; a cloud box adopts ``production``), read as it is now.
        """
        from flow_sdk.instance_settings.environment import get_default_environment  # noqa: PLC0415

        parent = _local_node_typeid()
        row = await cls.find_existing(parent, "local")
        if row is None:
            fresh = cls(
                name="This computer",
                parent_type_id=parent,
                identity="user",
                target=DeploymentTarget(provider="local", scope="machine", location="this computer"),
                secrets=DeploymentSecretsSpec(),
            )
            if save:
                async with keyed_loop_lock(_UPSERT_LOCKS, parent):
                    row = await cls.find_existing(parent, "local")  # another caller may have made it since
                    if row is None:
                        await fresh.save()
            row = row or fresh
        row.environment = get_default_environment()
        return row

    @classmethod
    async def others(cls) -> "list[Deployment]":
        """Every deployment but this computer."""
        from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

        parent = _local_node_typeid()
        # "Not (this node's parent AND local)", pushed down: a null parent is named, since SQL's != drops it.
        rows = await cls.get_all(
            QueryFilter(
                match=ExpressionNode(
                    op=QueryOp.OR,
                    operands=[
                        ExpressionNode(op=QueryOp.NE, operands=["parent_type_id", parent]),
                        ExpressionNode(op=QueryOp.IS_NULL, operands=["parent_type_id"]),
                        ExpressionNode(op=QueryOp.NE, operands=["target.provider", "local"]),
                    ],
                )
            )
        )
        return [row for row in rows if not (str(row.parent_type_id) == parent and row.target.provider == "local")]

    @classmethod
    async def resolve(cls, deployment_id: str = "") -> "Deployment":
        """The deployment ``deployment_id`` names (an id or a ``deployment-`` typeid); empty is this
        computer. Raises ``LookupError`` for one that does not exist."""
        deployment_id = str(deployment_id or "").strip().removeprefix("deployment-")
        if not deployment_id:
            return await cls.this_computer()
        row = await cls.get_by_id(deployment_id)
        if row is None:
            raise LookupError("deployment not found")
        return row

    @property
    def element_type(self) -> Optional[str]:
        """What this places — the type of its parent (``agent``, ``project``, ``compute_node``…), or None."""
        from flow_sdk.fs_store.type_id import TypeId  # noqa: PLC0415

        try:
            return TypeId(str(self.parent_type_id)).type if self.parent_type_id else None
        except (ValueError, TypeError):
            return None

    @property
    def places_agent(self) -> bool:
        return bool(self.main_agent_id)

    @property
    def is_this_computer(self) -> bool:
        return str(self.parent_type_id or "") == _local_node_typeid() and self.target.provider == "local"

    async def secrets_binding(self) -> DeploymentSecretsSpec:
        """Where this placement's values live: its own binding, else this computer's."""
        if self.secrets is not None:
            return self.secrets
        return (await type(self).this_computer()).secrets or DeploymentSecretsSpec()

    async def keep_in(self, env_vars: list[str], store: "SecretStoreRef") -> "Deployment":
        """Keep ``env_vars``' values in ``store`` here: an exception on this placement's own binding
        (a placement that inherited this computer's gets a copy first). Existing values are not moved.

        A read-modify-write of ONE shared binding, so it is serialized per deployment and starts from
        the stored row, never from this instance's copy: two credentials saved at once (each holding
        the deployment it loaded before the other wrote) would otherwise each write back the binding
        it read, and the first one's variables silently fall back to the default store."""
        async with keyed_loop_lock(_SECRETS_LOCKS, str(self.id)):
            stored = await type(self).get_by_id(str(self.id)) if self.id else None
            row = stored if stored is not None else self
            binding = await row.secrets_binding()
            row.secrets = binding.with_store(list(env_vars), store)
            await row.save()
            self.secrets = row.secrets
        return self

    async def release(self, env_vars: list[str]) -> "Deployment":
        """Drop this placement's own exceptions for ``env_vars``: their values fall back to its
        default store. The undo of :meth:`keep_in`, under the same per-deployment lock; a placement
        with no exception for any of them is left untouched (not even saved)."""
        async with keyed_loop_lock(_SECRETS_LOCKS, str(self.id)):
            stored = await type(self).get_by_id(str(self.id)) if self.id else None
            row = stored if stored is not None else self
            if row.secrets is None or not set(env_vars) & set(row.secrets.exceptions):
                return self
            row.secrets = row.secrets.with_store(list(env_vars), row.secrets.store)
            await row.save()
            self.secrets = row.secrets
        return self

    # ── a cloud placement's secrets, held by the hub ──────────────────────

    async def authorize(self, provider: str, permissions: list[str] | None = None) -> dict:
        """Let this deployment's machine use your ``provider`` connection: it asks the hub for a fresh
        token when it needs one; your refresh token never leaves the hub. Revoke with :meth:`revoke`."""
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

        return (
            await HubProxy.call(
                "POST",
                self.type,
                self.id,
                "authorize",
                payload={"provider": provider, "permissions": list(permissions or [])},
            )
            or {}
        )

    async def renew_monitor_key(self, agent: Optional["Agent"] = None) -> dict:
        """Make a fresh 30-day read-only Google Cloud key for this deployment; the hub stores it under the variable
        ``agent`` (default: the main agent) declares for it (a ``hub_made`` requirement) and ends the older one.
        An agent declaring none leaves the name to the hub."""
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

        variable = await _hub_made_variable(agent or await self.main_agent())
        payload = {"variable": variable} if variable else None
        return await HubProxy.call("POST", self.type, self.id, "monitor-key", payload=payload, strict=True) or {}

    async def install_on_machine(self, node_id: str, *, install: bool) -> dict:
        """What the person's own machine ``node_id`` lacks for this deployment that Flowpad can install there, and
        with ``install`` start installing it. Answers ``{missing, installing}``; the end arrives as this row's
        ``status`` (``installed`` / ``install_failed``), pushed by the hub."""
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

        payload = {"node_id": node_id, "install": install}
        return await HubProxy.call("POST", self.type, self.id, "install-missing", payload=payload, strict=True) or {}

    async def revoke(self, provider: str) -> list[str]:
        """Take back ``provider``: the machine's next token ask is refused."""
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

        data = await HubProxy.call("DELETE", self.type, self.id, "authorize", provider)
        return list(data.get("revoked") or [])

    async def authorizations(self) -> list[dict]:
        """The connections this deployment's machine may use (``{provider, permissions}``). Names only."""
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

        return list(await HubProxy.call("GET", self.type, self.id, action="authorize"))

    async def secrets_inventory(self) -> dict:
        """What the hub holds for this deployment: each name with its last write and placement, and the
        connections its machine may use. Names only."""
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

        return await HubProxy.try_call("GET", self.type, self.id, action="secrets") or {
            "secrets": [],
            "authorizations": [],
        }

    async def funding(self) -> dict | None:
        """What pays for this cloud placement's model turns (``kind``: ``allocation`` | ``default``, the
        endpoint's ``name``) and ``exhausted``: the used-up limit its next turn would be refused with, or
        empty. ``None`` when the hub cannot say."""
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

        return await HubProxy.try_call("GET", self.type, self.id, action="funding")

    # ── convergence ───────────────────────────────────────────────────────

    @classmethod
    async def find_existing(
        cls,
        parent_type_id: str,
        provider: str,
        *,
        environment: str | None = None,
    ) -> Optional["Deployment"]:
        """The placement of *parent_type_id* on *provider* (in *environment*, when given), or None.

        THE idempotency seam. Re-deploying converges here rather than on a
        derived id: an id is a name, not a fact about the thing, and a key baked
        into one can never change afterwards. Same shape as
        ``SourceItem.find_existing`` / ``DataSource.find_for_account``.

        ``target.provider`` lives inside a JSON column, so it is matched in
        Python rather than in the query — a nested-JSON predicate is not a
        supported filter, and the row count per element is tiny.
        """
        rows = await cls.get_all({"match": {"parent_type_id": str(parent_type_id)}})
        wanted = str(provider).strip()
        # One placement per environment: a staging and a production machine of the same element on the same
        # provider are two rows.
        return next(
            (
                row
                for row in rows
                if row.target.provider == wanted
                and (environment is None or (row.environment or DEFAULT_ENVIRONMENT) == environment)
            ),
            None,
        )

    @classmethod
    async def upsert(
        cls,
        *,
        parent_type_id: str,
        provider: str,
        payload: dict[str, Any],
        element: Optional[Entity] = None,
        keep_existing: bool = False,
    ) -> "Deployment":
        """Create the placement, or update it in place when something changed.

        ``keep_existing``: *payload* describes a new placement only; one that is already there, in any
        environment, is returned as it is.

        The no-op case has to be a REAL no-op: resolving a deployment happens on
        every launch, and a save costs a SQL UPDATE, a WS broadcast to every
        connected client, and a metadata.json read+write.

        Change detection dumps BOTH sides to JSON and compares once. A per-field
        ``getattr(existing, f) != v`` walk looks equivalent and is not:
        ``target``/``origin``/``status`` are pydantic models while the payload
        supplies plain dicts, and ``BaseModel.__eq__`` against a dict returns
        ``NotImplemented`` — so the guard was True on 100% of calls and every
        resolve wrote.
        """
        body = {**payload, "parent_type_id": str(parent_type_id)}
        async with keyed_loop_lock(_UPSERT_LOCKS, str(parent_type_id)):
            environment = None if keep_existing else payload.get("environment")
            existing = await cls.find_existing(parent_type_id, provider, environment=environment)
            if existing is None:
                body.setdefault("status", {}).setdefault("observed_at", datetime.now(UTC).isoformat())
                deployment = cls(**body)
                await deployment.save()
                return deployment.with_element(element)
            if keep_existing:
                return existing.with_element(element)

            keys = set(body)
            candidate = cls(id=existing.id, **body)
            if existing.model_dump(mode="json", include=keys) != candidate.model_dump(mode="json", include=keys):
                existing.apply_field_updates(body)
                await existing.save()
            return existing.with_element(element)

    async def rekey(self, new_id: str, **changes: Any) -> "Deployment":
        """This placement, at *new_id* — the hub's id for it. Returns the re-keyed row.

        One placement, one id everywhere: a box re-keys the local placement it
        minted rather than translating ids at every read. What the placement
        exposes moves with it; the old edge is cut first, because deleting the old
        row cascades to its children. *changes* are applied on the way.
        """
        from flow_sdk.builtin.service_endpoint import ServiceEndpoint  # noqa: PLC0415

        data = self.model_dump(mode="json", exclude={"id", "created_date", "updated_date", "remote"})
        adopted = Deployment(**{**data, **changes, "id": new_id})
        await adopted.save()
        for endpoint in await ServiceEndpoint.of_deployment(str(self.typeid)):
            endpoint.parent_type_id = str(adopted.typeid)
            await endpoint.save()
            await adopted.attach_child(endpoint)
            await self.detach_child(endpoint.typeid, notify=False)
        await self.delete()
        logger.info("placement %s re-keyed to %s", self.id, new_id)
        return adopted

    @classmethod
    def merge_hub_payload(cls, local: "Deployment", hub_payload: dict[str, Any]) -> dict[str, Any]:
        merged = super().merge_hub_payload(local, hub_payload)
        # Local node references stay private, including in share bundles. A cloud
        # placement's address, however, is allocated and refreshed by the hub.
        if local.target.provider != "local" and "origin" in hub_payload:
            merged["origin"] = hub_payload["origin"]
        # A row this machine runs is held here as local -- the box a cloud placement runs on. The hub's
        # target names the cloud machine from outside; taking it made the row not local here, and the
        # box's supervisor stopped the agent. Its parent too: the machine's own project, which the hub's id for
        # the project is not -- taking that one made every redeploy refuse ("places a different project").
        if local.target.provider == "local":
            merged["target"] = local.target
            merged["parent_type_id"] = local.parent_type_id
            # What this machine lacks is what it found; the hub's copy is a read of it, and may be older.
            merged["tool_problems"] = local.tool_problems
        return merged

    @classmethod
    async def adopt_from_hub(cls, payload: Any, element: Optional[Entity] = None) -> Optional["Deployment"]:
        """Store a hub-created placement locally, AT THE HUB'S ID.

        Adopt, never re-mint. One placement is one id everywhere — that is what
        the inherited ``remote`` flag already asserts ("has a hub counterpart at
        the same id"), and re-minting here would fork the row the moment the hub
        pushed an update for it down the bridge.
        """
        if not isinstance(payload, dict) or not payload.get("id"):
            return None
        existing = await cls.get_by_id(str(payload["id"]))
        deployment = cls(**payload)
        deployment.remote = True
        # Where its values live is this machine's, never the hub's: kept across adoptions. A new cloud
        # placement keeps them in the hub store, which places them on its machine.
        deployment.secrets = (
            existing.secrets
            if existing is not None and existing.secrets is not None
            else (None if deployment.is_local else DeploymentSecretsSpec(store=hub_store(str(deployment.id))))
        )
        await deployment.save()
        # A project's list reads its children by edge, not by ``parent_type_id``: without it the page says
        # "Not deployed yet" over a running placement.
        await deployment.ensure_child_edge()
        return deployment.with_element(element)

    @classmethod
    async def mirror_hub_row(cls, payload: dict[str, Any], op: str = "update") -> bool:
        """Bring the local copy in line with the hub's row: adopt it, refresh it when the hub's is newer,
        or drop it on ``delete``. True when the local row changed. The one writer for both the bridge's
        push and the list reconcile (:meth:`reconcile_with_hub`)."""
        deployment_id = str(payload.get("id") or "")
        if not deployment_id:
            return False
        existing = await cls.get_one({"id": deployment_id})
        if op == "delete":
            if existing is None:
                return False
            existing.remote = False  # the hub already deleted it: nothing to ask the hub
            if existing.is_local:
                from flow_sdk.builtin.agent_serve import remove_made_sources  # noqa: PLC0415

                # Stopped first, so nothing makes them again; removed before the row, so a failure is retried.
                await existing._set_serving(False)
                await remove_made_sources(existing)
            await existing.delete()
            return True
        if existing is None:
            return await cls.adopt_from_hub(payload) is not None
        # An echo of our own write is not newer: no save, no broadcast.
        if not cls.is_stale(existing, payload):
            await existing.ensure_child_edge()
            return False
        refreshed = cls(**cls.merge_hub_payload(existing, payload))
        refreshed.remote = True
        await refreshed.save()
        return True

    @classmethod
    async def reconcile_with_hub(cls, parent_type_id: str) -> bool:
        """Align the local placements of *parent_type_id* with the hub's list — the conversation list's
        rule: every page is read; a placement the hub no longer has is dropped only when the hub sent the
        WHOLE list (a partial walk is missing rows it never saw). This computer's own placement is never
        the hub's to drop. Never raises; True when anything changed (``deployment.synced`` is emitted)."""
        from flow_sdk.cli.auth.hub_login import hub_auth_available  # noqa: PLC0415
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.cloud_client.transport.hub_http import hub_base_url  # noqa: PLC0415

        if not hub_base_url() or not hub_auth_available():
            return False
        try:
            walk = await HubProxy.walk(EntityType.DEPLOYMENT, match={"parent_type_id": str(parent_type_id)})
            changed = False
            for row in walk.rows:
                if isinstance(row, dict) and await cls.mirror_hub_row(row):
                    changed = True
            if walk.complete:
                on_hub = {str(row.get("id")) for row in walk.rows if isinstance(row, dict)}
                for local in await cls.get_all({"match": {"parent_type_id": str(parent_type_id)}}):
                    if local.remote and not local.is_local and str(local.id) not in on_hub:
                        changed = await cls.mirror_hub_row({"id": str(local.id)}, "delete") or changed
        except Exception:  # noqa: BLE001 — a background refresh must never break the list it refreshes
            logger.warning("deployment reconcile for %s failed", parent_type_id, exc_info=True)
            return False
        if changed:
            cls.announce_synced(parent_type_id)
        return changed

    @classmethod
    def reconcile_soon(cls, parent_type_id: str) -> None:
        """Run :meth:`reconcile_with_hub` in the background — the caller answers with the local rows now.
        One reconcile per parent at a time: a second ask while one runs joins it."""
        import asyncio  # noqa: PLC0415

        key = str(parent_type_id)
        running = _RECONCILES.get(key)
        if running is not None and not running.done():
            return
        task = asyncio.ensure_future(cls.reconcile_with_hub(key))
        _RECONCILES[key] = task
        task.add_done_callback(lambda _t: _RECONCILES.pop(key, None))

    @staticmethod
    def announce_synced(parent_type_id: str) -> None:
        """``deployment.synced`` — the placements of *parent_type_id* changed from the hub; a list re-reads."""
        try:
            from flow_sdk.tags import emit_tag  # noqa: PLC0415

            emit_tag("deployment.synced", str(parent_type_id), {"parent_type_id": str(parent_type_id)})
        except Exception:  # noqa: BLE001
            logger.debug("deployment.synced emission failed", exc_info=True)

    # ── placement ─────────────────────────────────────────────────────────

    @property
    def compute_node_id(self) -> str | None:
        """The machine this placement runs on, or None if it is not node-backed.

        THE addressing seam. A run is not "execute here" — it is "execute on the
        node this deployment is placed on", which is what lets the same call
        mean a local spawn today and a message to a remote node's bus later.
        """
        if self.target.provider not in NODE_PROVIDERS:
            return None
        external = (self.origin.external_id if self.origin else "") or ""
        if external:
            # Normalized HERE, the addressing seam, so every reader gets the bare id.
            return _bare_node_id(external)
        # No node recorded. Falling back to THIS machine is only correct for the
        # `local` provider — for a cloud placement it would report `is_local`
        # True and let `dispatch_agent_run` execute here while claiming the run
        # happened in the cloud, which is the exact lie that module refuses to
        # tell. A cloud row without a node is unaddressable, and says so.
        if self.target.provider != "local":
            return None
        # Pure — no DB read, no mint side-effect, the same reason `node_on_tag`
        # uses the deterministic id.
        from flow_sdk.builtin.faas.compute_node import ComputeNode  # noqa: PLC0415

        return ComputeNode._local_id()

    @property
    def is_local(self) -> bool:
        """Whether this runs on the machine we are executing on.

        Deliberately an id comparison and NOT ``target.provider == "local"``: a
        sandbox runs its own FlowPad backend, so a provider test would answer
        differently depending on which tier asked it. An id answers the same
        everywhere.
        """
        from flow_sdk.builtin.faas.compute_node import ComputeNode  # noqa: PLC0415

        node_id = self.compute_node_id
        return node_id is not None and node_id == ComputeNode._local_id()

    async def endpoints(self) -> list:
        """What this placement exposes — one ``ServiceEndpoint`` per service it answers on.

        Replaces the port label and the ``host_url`` guess: where a placement is
        reached is a fact about each thing it serves, not one string on the row.
        """
        from flow_sdk.builtin.service_endpoint import ServiceEndpoint  # noqa: PLC0415

        return await ServiceEndpoint.of_deployment(str(self.typeid))

    def declare(self, *declarations: EndpointDeclaration) -> bool:
        """Add *declarations* to what this deployment exposes, by name (a re-declared name replaces its
        entry). Returns whether anything changed — the caller saves."""
        by_name = {d.name: d for d in self.exposes}
        before = dict(by_name)
        by_name.update({d.name: d for d in declarations})
        if by_name == before:
            return False
        self.exposes = list(by_name.values())
        return True

    async def sync_endpoints(self) -> list:
        """Make its ``ServiceEndpoint`` rows serve the declaration: each declared service gets its row
        (found by name — never a derived id), carrying the declared subkind, protocol and check. A
        declaration whose backend is not known yet (a port not picked, a channel not made) keeps the
        row's backend, or waits for whoever places it. Rows it does not declare are left alone — a dev
        server shown by port is registered as it runs."""
        from flow_sdk.builtin.service_endpoint import ServiceEndpoint  # noqa: PLC0415
        from flow_sdk.builtin.webapp_placement import upsert_endpoint  # noqa: PLC0415

        rows = []
        for declared in self.exposes:
            existing = await ServiceEndpoint.find_existing(str(self.typeid), declared.name)
            backend = declared.backend or (existing.backend if existing is not None else None)
            if backend is None:
                continue
            row, _saved = await upsert_endpoint(
                self,
                name=declared.name,
                subkind=declared.subkind,
                protocol=declared.model_dump(mode="json")["protocol"],
                backend=backend.model_dump(mode="json") if hasattr(backend, "model_dump") else backend,
                check=declared.check.model_dump(mode="json") if declared.check is not None else None,
                project_id=self.project_id,
                existing=existing,
            )
            rows.append(row)
        return rows

    async def health(self) -> str:
        """As healthy as its least healthy service, by each endpoint's last check. Derived, never stored."""
        from flow_sdk.schema.data_spec.health_spec import worst  # noqa: PLC0415

        return worst(e.health.state if e.health else "unknown" for e in await self.endpoints())

    @classmethod
    @action.get(action_name="providers")
    async def providers_action(cls):
        """`GET /deployment/providers` — the compute providers a cloud deployment may be placed on.

        The hub owns the answer (its ``DEPLOYMENT_COMPUTE_PROVIDERS``); this relays it as-is. A
        type-level call has no entity, so the router cannot reflect it to the hub — hence a relay,
        like ``machine-enroll``. Nothing is cached here; the client caches.
        """
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415
        from flow_sdk.cloud_client.transport.hub_http import hub_base_url  # noqa: PLC0415
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        if not hub_base_url():
            return ApiFailResponse(message="Sign in to the hub to deploy to the cloud", status_code=409)
        try:
            providers = await HubProxy.call("GET", EntityType.DEPLOYMENT.value, None, "providers")
        except HubError as exc:
            return exc.fail_response("Could not list cloud machines")
        return ApiSuccessResponse(data=providers if isinstance(providers, list) else [])

    @action.get(action_name="funding")
    async def funding_action(self):
        """`GET /deployment/<id>/funding` — what pays for this placement's model turns: the hub's answer
        (``{kind, endpoint_typeid, name, size, model, exhausted}``), relayed.

        Hub funding only pays for a placement the hub holds (``remote``). A purely local placement runs
        on this computer's own model logins, so no hub endpoint funds it and none refuses its turns:
        ``kind: "none"`` with an empty ``exhausted`` — never a guessed allocation or default.
        """
        from flow_sdk.cloud_client.transport.hub_http import hub_base_url  # noqa: PLC0415
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        if not self.remote:
            return ApiSuccessResponse(data={"kind": "none", "endpoint_typeid": "", "name": "", "exhausted": ""})
        if not hub_base_url():
            return ApiFailResponse(message="Sign in to the hub to see what funds this deployment", status_code=409)
        funding = await self.funding()
        if not isinstance(funding, dict):
            return ApiFailResponse(message="the hub did not answer for this cloud placement", status_code=502)
        return ApiSuccessResponse(data=funding)

    @action.get(action_name="endpoints")
    async def endpoints_action(self):
        """`GET /deployment/<id>/endpoints` — what this placement serves.

        For a cloud placement the hub is authoritative: its rows are read now and
        adopted here at the hub's ids (``remote``), so a ``service`` call on one is
        forwarded to the hub, and the hub to the machine — the way a desktop chats
        with an agent placed in a box.
        """
        from flow_sdk.builtin.service_endpoint import ServiceEndpoint  # noqa: PLC0415
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        if self.remote:
            from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

            data = await HubProxy.try_call("GET", self.get_type(), self.id, "endpoints")
            rows = data.get("endpoints") if isinstance(data, dict) else None
            if not isinstance(rows, list):
                return ApiFailResponse(message="the hub did not answer for this cloud placement", status_code=502)
            endpoints = [e for e in [await ServiceEndpoint.adopt_from_hub(row) for row in rows] if e is not None]
        else:
            endpoints = await self.endpoints()
        return ApiSuccessResponse(data={"endpoints": [e.model_dump(mode="json") for e in endpoints]})

    async def element(self) -> Optional[Entity]:
        """The entity this places — the parent. Agent, WebApp, ComputeNode…

        Resolved through the registry rather than a per-kind ``if`` ladder, so a
        new deployable element needs no change here. ``TypeId`` has no
        ``.parse`` — the constructor does the parsing.
        """
        from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415
        from flow_sdk.fs_store.type_id import TypeId  # noqa: PLC0415

        if self._element is not None:
            return self._element
        if not self.parent_type_id:
            return None
        try:
            ref = TypeId(str(self.parent_type_id))
        except ValueError:
            return None
        entity_cls = SchemaRegistry.get_entity_cls(ref.type)
        if entity_cls is None:
            return None
        # Memoized: a list of deployments builds rows without an element, so
        # without this every element() call re-issues the same lookup.
        self._element = await entity_cls.get_by_id(ref.id)
        return self._element

    async def pause(self) -> bool:
        """Stop the machine without losing the row.

        Terminate is a PAUSE, not a delete: the row carries the placement's cost
        and activity observations, and deleting it throws away the only history
        we have of what the box cost. Hard deletion is a separate, explicit act.

        A REMOTE placement is paused by the hub — the box is its resource and we
        cannot reach the provider from here. Adopt the hub's returned row so
        the action answers with its observed state rather than waiting for
        the bridge's asynchronous copy.
        """
        if self._runs_here():
            return await self._set_serving(False)
        return await self._set_node_state("pause", "paused")

    async def delete(self):
        """Delete the placement: a process serving it here is stopped first, and a remote one is
        deleted on the hub first (``owns_hub_delete``) — the hub stops its machine."""
        if self._runs_here():
            await self._stop_process()
        return await super().delete()

    async def resume(self) -> bool:
        """Start a paused machine again. The counterpart of :meth:`pause`, same routing."""
        if self._runs_here():
            return await self._set_serving(True)
        return await self._set_node_state("resume", "running")

    def _runs_here(self) -> bool:
        """An agent deployment on this machine: it runs as a process here, so pausing it stops that
        process (``serving``) — never the machine under it."""
        return not self.remote and self.is_local

    async def _set_serving(self, serving: bool) -> bool:
        """Stop (or start) this deployment's process. Stopping ends it now — and, not serving, the
        app's supervisor will not start it again; starting is the supervisor's (``serving``)."""
        self.serving = serving
        self.status = self.status.model_copy(update={"provider_state": "running" if serving else "paused"})
        await self.save()
        if not serving:
            await self._stop_process()
        return True

    async def _stop_process(self) -> None:
        """End this deployment's process here, if it runs."""
        import asyncio  # noqa: PLC0415

        from flow_sdk.builtin import deployment_process  # noqa: PLC0415

        if deployment_process.alive(self):
            await asyncio.to_thread(deployment_process.stop, self)

    async def _override_on_the_hub(self, field: str, value: Any) -> None:
        """Set one main-agent override where the hub keeps it; this computer's copy follows."""
        answered = await self._hub_action("set_main_agent_override", {"field": field, "value": value})
        # On the machine itself the hub has already handed the change to this row.
        if not self.is_local and await type(self).adopt_from_hub(answered) is None:
            raise DeploymentActionError("the hub returned no deployment", status_code=502)

    async def _set_node_state(self, verb: str, provider_state: str) -> bool:
        """Pause or resume the machine: through the hub for a remote placement, else on the node here."""
        from flow_sdk.builtin.faas.compute_node import ComputeNode  # noqa: PLC0415

        if self.remote:
            adopted = await type(self).adopt_from_hub(await self._hub_action(verb))
            if adopted is None:
                raise DeploymentActionError(f"the hub returned no deployment for {verb}", status_code=502)
            self.status = adopted.status
            return True
        node_id = self.compute_node_id
        if node_id is None:
            return False
        node = await ComputeNode.get_by_id(node_id)
        if node is None:
            return False
        await getattr(node, verb)()
        self.status = self.status.model_copy(
            update={"provider_state": provider_state, "observed_at": datetime.now(UTC).isoformat()}
        )
        await self.save()
        return True

    async def _placed_project(self):
        """The project this places, when this computer has its folder; by parent, since a hub row's ``project_id``
        can name the clone on its machine."""
        from flow_sdk.builtin.project import Project  # noqa: PLC0415

        parent = str(self.parent_type_id or "")
        project = await Project.get_by_id(parent.removeprefix("project-")) if parent.startswith("project-") else None
        mount = project.fs_storage_mount_path if project is not None else None
        return project if mount and Path(mount).is_dir() else None

    async def local_version(self) -> LocalVersionSpec:
        """How this computer's copy of the project stands against what the cloud machine runs."""
        import asyncio  # noqa: PLC0415

        from flow_sdk.assets.hub_repo_sync import commits_since, git_source_state  # noqa: PLC0415
        from flow_sdk.builtin.agent_places import version_state  # noqa: PLC0415

        project = None if self.is_local else await self._placed_project()
        if project is None:
            return LocalVersionSpec()
        checkout = Path(project.fs_storage_mount_path)
        git = await asyncio.to_thread(git_source_state, checkout)
        if git is not None:
            newer = await asyncio.to_thread(commits_since, checkout, self.source_revision)
            return LocalVersionSpec(
                commit=git.head, newer=newer, uncommitted=len(git.uncommitted), unpushed=git.unpushed or 0
            )
        agent = await self.main_agent()
        state = await asyncio.to_thread(version_state, agent) if agent is not None else {}
        return LocalVersionSpec(newer=state.get("pending_changes"))

    async def publish_local(self, actor: "TypeId", *, commit_changes: bool = False) -> None:
        """Publish this computer's copy of the project, so an update brings it: what a deploy publishes first.
        ``commit_changes`` commits and pushes its checkout's changes before; without it they are refused."""
        project = await self._placed_project()
        if project is None:
            raise DeploymentActionError("this project has no folder on this computer to publish", status_code=409)
        await project.publish_current(actor, agent=await self.main_agent(), commit_changes=commit_changes)

    async def update(self, *, now: bool = False, send_id: str = "") -> dict[str, Any]:
        """Bring a cloud machine to the published definition, once its agent has been quiet for ten minutes or
        the machine sleeps; *now* waits only for the answer it is giving. With *send_id* (``pending_upgrade.send_id``)
        *now* runs that waiting upgrade, whatever was published since.

        The hub runs it in the background: the row it answers carries ``pending_upgrade`` until it ends. This
        computer has no "update": its definition IS the files on disk.
        """
        if self.is_local:
            raise DeploymentActionError("this computer already runs the definition on disk", status_code=409)
        return await self._hub_action("update", {"now": now, **({"send_id": send_id} if send_id else {})})

    async def remote_runs(self, limit: int) -> list[dict[str, Any]]:
        """The latest runs ON a cloud machine, read through the hub.

        Local runs are the local ``/runs`` list; a box's runs live in the box's
        own database, which only the hub can reach.
        """
        if self.is_local:
            raise DeploymentActionError("this computer's runs are the local run list", status_code=409)
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

        data = await HubProxy.try_call("GET", self.get_type(), self.id, "runs", params={"limit": str(int(limit))})
        if not isinstance(data, dict):
            raise DeploymentActionError("the hub did not answer for this cloud machine", status_code=502)
        # The hub already drops anything that is not a run.
        return list(data.get("runs") or [])

    async def _read_remote(self, verb: str, params: dict[str, str]) -> dict[str, Any]:
        """What a cloud machine answers for one of its own reads (``threads``, ``timeline``), through the hub.

        A box's conversations, turns and replies live in the box's database. Answered from this computer's
        rows instead, the page listed what this computer had ingested -- threads the box never handled,
        and not the one it answered.
        """
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415

        # Quiet: the page that asked shows this read's failure itself, in the hub's words (a machine still being
        # set up, paused, gone); the app-wide "Cloud Request Failed" warning for the same call only alarms.
        try:
            data = await HubProxy.call("GET", self.get_type(), self.id, verb, params=params, quiet=True)
        except HubError as e:
            raise DeploymentActionError(e.reason or "the hub did not answer", status_code=e.status_code or 502) from e
        if not isinstance(data, dict):
            raise DeploymentActionError("the hub did not answer for this cloud machine", status_code=502)
        return data

    async def _hub_action(self, verb: str, payload: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """POST one action on this placement's hub row; the row itself comes back down the bridge."""
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415
        from flow_sdk.schema.data_spec.hub_failure_spec import HubFailureKind  # noqa: PLC0415

        try:
            data = await HubProxy.call("POST", self.get_type(), self.id, verb, payload=payload or {})
        except HubError as e:
            if e.kind is not HubFailureKind.NOT_CONFIGURED:
                raise
            raise DeploymentActionError(f"cloud login required to {verb} a cloud machine", status_code=401) from e
        return data if isinstance(data, dict) else {}

    @action.post(action_name="pause")
    async def pause_action(self):
        """`POST /deployment/<id>/pause` — stop this placement's machine."""
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        try:
            paused = await self.pause()
        except HubError as exc:
            return exc.fail_response("Could not pause")
        except Exception as exc:  # noqa: BLE001
            return ApiFailResponse(message=f"pause failed: {exc}")
        if not paused:
            return ApiFailResponse(message="this deployment has no machine to pause")
        return ApiSuccessResponse(data=self.model_dump(mode="json"))

    async def _answer(self, verb: str, run):
        """One envelope for the placement verbs: a caller error keeps its status, a hub failure is a 502."""
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        try:
            return ApiSuccessResponse(data=await run())
        except DeploymentActionError as exc:
            return ApiFailResponse(message=str(exc), status_code=exc.status_code, data=exc.data)
        except HubError as exc:
            return exc.fail_response(f"Could not {verb} on the hub")

    @action.post(action_name="resume")
    async def resume_action(self):
        """`POST /deployment/<id>/resume` — start this placement's paused machine."""

        async def run():
            if not await self.resume():
                raise DeploymentActionError("this deployment has no machine to resume")
            return self.model_dump(mode="json")

        return await self._answer("resume", run)

    @action.post(action_name="update")
    async def update_action(self):
        """`POST /deployment/<id>/update {source_kind?, source_ref?, publish?, commit_changes?, now?, send_id?}` — move a cloud
        machine to that source (none: the published definition), ``publish`` after publishing this computer's copy of the
        project (``commit_changes``: its uncommitted work too),
        ``now`` without waiting for it to be quiet; ``send_id`` names the waiting upgrade ``now`` is about."""
        from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415

        request_info = get_current_request_info()
        body = (await request_info.get_post_data() if request_info else None) or {}
        kind, ref = body.get("source_kind"), body.get("source_ref")
        if kind and kind not in ("tag", "release", "commit"):
            from flow_sdk.responses.response import ApiFailResponse  # noqa: PLC0415

            return ApiFailResponse(message="source_kind is tag, release or commit", status_code=400)
        if kind or ref:
            self.source_kind, self.source_ref = kind or self.source_kind, ref or self.source_ref
            await self.save()

        async def run():
            from flow_sdk.assets.git_publish import AssetPublishError  # noqa: PLC0415

            if body.get("publish") is True:
                if request_info is None or not request_info.someone_typeid:
                    raise DeploymentActionError("publish requires an authenticated user", status_code=401)
                try:
                    await self.publish_local(
                        request_info.someone_typeid, commit_changes=body.get("commit_changes") is True
                    )
                except AssetPublishError as exc:
                    data = {"code": str(exc.code), **exc.data}
                    raise DeploymentActionError(exc.actionable, status_code=exc.status_code, data=data) from exc
            return await self.update(now=body.get("now") is True, send_id=str(body.get("send_id") or ""))

        return await self._answer("update", run)

    @action.get(action_name="local_version")
    async def local_version_action(self):
        """`GET /deployment/<id>/local_version` — what this computer has that the machine does not run."""

        async def run():
            return (await self.local_version()).model_dump(mode="json")

        return await self._answer("local_version", run)

    @action.post(action_name="set_main_agent")
    async def set_main_agent_action(self):
        """`POST /deployment/<id>/set_main_agent {main_agent_id | null}` — the agent answering here; its
        overrides go with the old one."""
        from flow_sdk.builtin.agent import Agent  # noqa: PLC0415
        from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        request_info = get_current_request_info()
        body = (await request_info.get_post_data() if request_info else None) or {}
        raw = str(body.get("main_agent_id") or "").strip()
        if raw:
            agent = await Agent.get_by_id(raw.removeprefix("agent-"))
            if agent is None:
                return ApiFailResponse(message="agent not found", status_code=404)
            if agent.project_id and f"project-{agent.project_id}" != str(self.parent_type_id):
                return ApiFailResponse(message="agent belongs to another project", status_code=400)
            raw = str(agent.typeid)
        if self.assign_main_agent(raw or None):
            await self.save()
        return ApiSuccessResponse(data=self.model_dump(mode="json"))

    @action.post(action_name="set_main_agent_override")
    async def set_main_agent_override_action(self):
        """`POST /deployment/<id>/set_main_agent_override {field, value}` — `value: null` resets. A placement the hub
        keeps is changed there, which hands it to the machine; this computer's copy follows."""
        from flow_sdk.builtin import agent_places  # noqa: PLC0415
        from flow_sdk.builtin.agent_schedule import ScheduleError  # noqa: PLC0415
        from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        request_info = get_current_request_info()
        body = (await request_info.get_post_data() if request_info else None) or {}
        if self.remote:

            async def on_the_hub():
                await self._override_on_the_hub(str(body.get("field") or ""), body.get("value"))
                return (await type(self).get_by_id(str(self.id))).model_dump(mode="json")

            return await self._answer("save this setting", on_the_hub)
        agent = await self.main_agent()
        if agent is None:
            return ApiFailResponse(message="this deployment has no main agent", status_code=409)
        try:
            await agent_places.set_place_override(agent, str(self.id), str(body.get("field") or ""), body.get("value"))
        except ScheduleError as exc:
            return ApiFailResponse(message=str(exc), status_code=exc.status_code)
        return ApiSuccessResponse(data=(await type(self).get_by_id(str(self.id))).model_dump(mode="json"))

    @action.get(action_name="secrets")
    async def secrets_action(self):
        """`GET /deployment/<id>/secrets` — what the hub holds for this cloud placement. Names only."""
        return await self._answer("secrets", self.secrets_inventory)

    @action.post(action_name="authorize")
    async def authorize_action(self):
        """`POST /deployment/<id>/authorize  {"provider", "permissions"?}` — let its machine use your
        connection; `{"provider", "revoke": true}` takes it back."""
        from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415

        request_info = get_current_request_info()
        body = ((await request_info.get_post_data()) if request_info else None) or {}
        provider = str(body.get("provider") or "").strip()

        async def run():
            if not provider:
                raise DeploymentActionError("provider is required", status_code=400)
            if body.get("revoke"):
                return {"revoked": await self.revoke(provider)}
            return await self.authorize(provider, list(body.get("permissions") or []))

        return await self._answer("authorize", run)

    @action.post(action_name="renew_monitor_key")
    async def renew_monitor_key_action(self):
        """`POST /deployment/<id>/renew_monitor_key` — a fresh read-only cloud key; answers `{email, expires_at}`."""
        return await self._answer("renew_monitor_key", self.renew_monitor_key)

    @action.post(action_name="install_on_machine")
    async def install_on_machine_action(self, node_id: str, install: bool = False):
        """`POST /deployment/<id>/install_on_machine {node_id, install}` — see :meth:`install_on_machine`."""
        return await self._answer("install on the machine", lambda: self.install_on_machine(node_id, install=install))

    @action.get(action_name="timeline")
    async def timeline_action(self):
        """`GET /deployment/<id>/timeline?limit=&before=&conversation=` — what reached it, what it
        ran, what it answered. Newest first, read from the rows (``builtin/deployment_timeline``);
        ``conversation`` narrows it to one thread; ``before`` (the previous page's) pages back.
        """
        from flow_sdk.builtin.deployment_timeline import timeline  # noqa: PLC0415
        from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        request_info = get_current_request_info()
        raw_limit = str((request_info.get_param("limit") if request_info else None) or "")
        raw_before = str((request_info.get_param("before") if request_info else None) or "")
        limit = min(int(raw_limit), 200) if raw_limit.isdigit() and int(raw_limit) > 0 else 50
        before = None
        if raw_before:
            try:
                before = datetime.fromisoformat(raw_before.replace("Z", "+00:00"))
            except ValueError:
                return ApiFailResponse(message=f"before={raw_before!r} is not an ISO time", status_code=400)
        conversation = str((request_info.get_param("conversation") if request_info else None) or "").strip() or None
        if not self.is_local:
            params = {
                "limit": str(limit),
                **({"before": raw_before} if raw_before else {}),
                **({"conversation": conversation} if conversation else {}),
            }
            return await self._answer("timeline", lambda: self._read_remote("timeline", params))
        page = await timeline(self, limit=limit, before=before, conversation=conversation)
        return ApiSuccessResponse(data=page.model_dump(mode="json"))

    @action.get(action_name="tool_problems")
    async def tool_problems_action(self):
        """`GET /deployment/<id>/tool_problems` — what this machine still lacks for it, checked now: the declared
        tools, and (:class:`MachineProblemsSpec`) each variable its vault choice points at a vault this machine
        cannot read. The hub asks the machine this on its health sweep, and keeps the answer on its row."""
        from flow_sdk.responses.response import ApiSuccessResponse  # noqa: PLC0415

        return ApiSuccessResponse(data=(await self.machine_problems()).model_dump(mode="json"))

    async def machine_problems(self) -> MachineProblemsSpec:
        """What this machine lacks for it, checked now when it runs here; else as last recorded."""
        from flow_sdk.builtin.readiness import recheck_tools  # noqa: PLC0415

        if not self.is_local:
            return MachineProblemsSpec(tool_problems=self.tool_problems)
        return MachineProblemsSpec(tool_problems=await recheck_tools(self), vault_problems=await self._vault_problems())

    async def _vault_problems(self) -> dict[str, VaultUnread]:
        """Each variable this deployment points at a vault (``FLOWPAD_VAULT_REFS``) this machine cannot read it from."""
        from flow_sdk.builtin.credential_store import Placement  # noqa: PLC0415
        from flow_sdk.builtin.project import Project  # noqa: PLC0415
        from flow_sdk.secrets.active import vault_problems  # noqa: PLC0415

        project = await Project.get_by_id(self.project_id) if self.project_id else None
        if project is None:
            return {}
        return await vault_problems(project, placement=await Placement.of(self))

    @action.get(action_name="threads")
    async def threads_action(self):
        """`GET /deployment/<id>/threads` — the conversations it holds (a chat, a whole phone call),
        the active ones first, each with its status now (``live`` / ``working`` / ``ended`` / ``idle``)."""
        from flow_sdk.builtin.deployment_timeline import threads  # noqa: PLC0415
        from flow_sdk.responses.response import ApiSuccessResponse  # noqa: PLC0415

        if not self.is_local:
            return await self._answer("threads", lambda: self._read_remote("threads", {}))
        return ApiSuccessResponse(data=(await threads(self)).model_dump(mode="json"))

    def _local_process(self):
        from flow_sdk.builtin import deployment_process  # noqa: PLC0415
        from flow_sdk.schema.data_spec.deployment_timeline_spec import DeploymentProcess  # noqa: PLC0415

        return DeploymentProcess(
            deployment_id=str(self.id),
            shell_id=deployment_process.shell_id_of(self),
            file=str(deployment_process.file_of(self)),
            command=deployment_process.command_of(self),
            pid=deployment_process.pid_of(self),
            serving=bool(self.serving),
        )

    @action.get(action_name="process")
    async def process_action(self):
        """`GET /deployment/<id>/process` — a local deployment's process: its file, its terminal, its pid."""
        import asyncio  # noqa: PLC0415

        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        if not self.is_local:
            return ApiFailResponse(message="only a local deployment runs a process here", status_code=400)
        return ApiSuccessResponse(data=(await asyncio.to_thread(self._local_process)).model_dump(mode="json"))

    @action.get(action_name="code")
    async def code_action(self):
        """`GET /deployment/<id>/code` — the text of the Python file a local deployment runs."""
        from flow_sdk.builtin import deployment_process  # noqa: PLC0415
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415
        from flow_sdk.schema.data_spec.deployment_timeline_spec import DeploymentCode  # noqa: PLC0415

        if not self.is_local:
            return ApiFailResponse(message="only a local deployment runs a file here", status_code=400)
        path = deployment_process.file_of(self)
        return ApiSuccessResponse(
            data=DeploymentCode(file=str(path), text=path.read_text(encoding="utf-8")).model_dump(mode="json")
        )

    @action.post(action_name="save_code")
    async def save_code_action(self):
        """`POST /deployment/<id>/save_code {text}` — write the file; it runs from the next (re)start."""
        from flow_sdk.builtin import deployment_process  # noqa: PLC0415
        from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415
        from flow_sdk.schema.data_spec.deployment_timeline_spec import DeploymentCode  # noqa: PLC0415

        request_info = get_current_request_info()
        text = ((await request_info.get_post_data()) or {}).get("text") if request_info else None
        if not self.is_local or not isinstance(text, str):
            return ApiFailResponse(message="a local deployment's file takes {text: <python>}", status_code=400)
        path = deployment_process.file_of(self)
        path.write_text(text, encoding="utf-8")
        return ApiSuccessResponse(data=DeploymentCode(file=str(path), text=text).model_dump(mode="json"))

    @action.post(action_name="restart")
    async def restart_action(self):
        """`POST /deployment/<id>/restart` — stop the loop; the supervisor runs the file again at once
        (this write is what tells it), in the same terminal."""
        import asyncio  # noqa: PLC0415

        from flow_sdk.builtin import deployment_process  # noqa: PLC0415
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        if not self.is_local or not self.serving:
            return ApiFailResponse(message="only a running local deployment restarts", status_code=400)
        if not await asyncio.to_thread(deployment_process.stop, self):
            return ApiFailResponse(message="its process did not stop", status_code=500)
        await self.save()
        return ApiSuccessResponse(data=(await asyncio.to_thread(self._local_process)).model_dump(mode="json"))

    @action.post(action_name="standby")
    async def standby_action(self):
        """`POST /deployment/<id>/standby {on}` — stop answering while its code is changed, and start again.

        On: answered once the answer being given is out and the loop ended; one still being given after
        ``STANDBY_WAIT_SECONDS`` is a 409 ``answering`` and nothing is changed. Off: the loop runs again at once (this
        write is what tells the supervisor) and answers what waited."""
        from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        request_info = get_current_request_info()
        on = ((await request_info.get_post_data() if request_info else None) or {}).get("on")
        if not self.is_local or not isinstance(on, bool):
            return ApiFailResponse(message="a local deployment's standby takes {on: true|false}", status_code=400)
        if not await self.stand_by(on):
            return ApiFailResponse(message="the agent is still answering", status_code=409, data={"code": "answering"})
        return ApiSuccessResponse(data={"on": on})

    async def stand_by(self, on: bool) -> bool:
        """Have this local deployment answer nobody, once the answers being given are out, or answer again. ``False``: an
        answer was still being given after ``STANDBY_WAIT_SECONDS``, and it keeps running. What is sent to an open chat
        meanwhile waits in that chat's queue, and runs when the standby is over."""
        import asyncio  # noqa: PLC0415
        import time  # noqa: PLC0415

        from flow_sdk.builtin import deployment_process  # noqa: PLC0415
        from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415
        from flow_sdk.builtin.agentic_process.agentic_process import (  # noqa: PLC0415
            prompt_lock_locked,
            prompt_worker_active,
        )

        own = str(self.id)
        if on:
            deployment_process.enter_standby(own)
            # No chat turn starts from here on, so the ones to wait for are among these.
            chats = [str(p.id) for p in await AgenticProcess.local_rows({"match": {"deployment_id": own}})]
            until = time.monotonic() + STANDBY_WAIT_SECONDS
            while any(prompt_lock_locked(c) or prompt_worker_active(c) for c in chats) or await asyncio.to_thread(
                deployment_process.alive, self
            ):
                if time.monotonic() > until:
                    break
                await asyncio.sleep(0.25)
            else:
                return True
        deployment_process.leave_standby(own)
        # The write is what tells the supervisor to run it; on the row as it is now, not as it was before the wait.
        if row := await type(self).get_by_id(own):
            await row.save()
        for chat in await AgenticProcess.local_rows({"match": {"deployment_id": own}}):
            chat._schedule_queue_drain("standby")
        return not on

    @action.post(action_name="check")
    async def check_action(self):
        """`POST /deployment/<id>/check {before?}` — start checking that it works here (``builtin/deployment_check``);
        answers the call, read with ``check_result``. ``before``: the ``deployment.facts`` an upgrade is judged by."""
        from flow_sdk.builtin.deployment_check import CHECK_BLOCK, block  # noqa: PLC0415
        from flow_sdk.core.compute.declared_value import DeclaredShapeError  # noqa: PLC0415
        from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        request_info = get_current_request_info()
        before = ((await request_info.get_post_data() if request_info else None) or {}).get("before")
        if not self.is_local:
            return ApiFailResponse(message="only a deployment on this machine is checked here", status_code=400)
        try:
            call = await (await block(CHECK_BLOCK)).start(input={"deployment": str(self.id), "before": before})
        except DeclaredShapeError as exc:
            return ApiFailResponse(message=str(exc), status_code=422)
        return ApiSuccessResponse(data=call.model_dump(mode="json"))

    @action.get(action_name="check_result")
    async def check_result_action(self, call_id: str):
        """`GET /deployment/<id>/check_result?call_id=` — a started check: its state and, completed, its answer."""
        from flow_sdk.builtin.deployment_check import CHECK_BLOCK, block  # noqa: PLC0415

        return await (await block(CHECK_BLOCK)).get_call_action(call_id)

    @action.get(action_name="runs")
    async def runs_action(self):
        """`GET /deployment/<id>/runs?limit=` — the latest runs on a cloud machine; the hub bounds ``limit``."""
        from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415

        request_info = get_current_request_info()
        raw = str((request_info.get_param("limit") if request_info else None) or "")
        limit = int(raw) if raw.isdigit() else 8

        async def run():
            return {"runs": await self.remote_runs(limit)}

        return await self._answer("runs", run)

    # ── the launch verbs (agent placements) ───────────────────────────────

    def with_agent(self, agent: Optional["Agent"]) -> "Deployment":
        """Launch ``agent`` through this (local) deployment instead of its main agent. Returns self."""
        self._launch_agent = agent
        return self

    async def on_hub_mirror(self, hub_row: dict, *, created: bool, changed: set[str]) -> bool:
        """A hub placement's ``project_id`` names the project's clone ON ITS MACHINE; here the row belongs to the
        project it is a placement of (its parent), which is what a project's Deployments page lists it by. Without
        this a cloud deployment left that page the moment it got a machine."""
        parent = str(self.parent_type_id or "")
        owning = parent.removeprefix("project-") if parent.startswith("project-") else ""
        if owning and self.project_id != owning:
            self.project_id = owning
            return True
        return False

    async def main_agent(self) -> Optional["Agent"]:
        """The agent this deployment launches: an attached one (``with_agent``), else ``main_agent_id``."""
        from flow_sdk.builtin.agent import Agent  # noqa: PLC0415

        if self._launch_agent is not None:
            return self._launch_agent  # type: ignore[return-value]
        if not self.main_agent_id:
            return None
        return await Agent.get_by_id(str(self.main_agent_id).removeprefix("agent-"))

    def is_agent_placement_of(self, agent) -> bool:
        """The one rule for "may this deployment open a session as ``agent``": it is its main agent,
        on a machine — the hub asks the same."""
        return str(self.main_agent_id or "") == str(agent.typeid) and self.target.provider in NODE_PROVIDERS

    def overrides_for(self, agent) -> dict[str, Any]:
        """The launch overrides for ``agent`` here: the main agent's, else none."""
        return dict(self.main_agent_overrides or {}) if str(self.main_agent_id or "") == str(agent.typeid) else {}

    async def _require_agent(self) -> "Agent":
        """The agent to launch, or ``AgentUnavailable`` — a launch site naming a missing or disabled
        agent is a bug we want to see, not a silent no-op. Read fresh on every launch, so an edited
        prompt or model applies to the next session."""
        agent = await self.main_agent()
        if agent is None:
            raise AgentUnavailable(
                f"deployment {self.id}: agent {self.main_agent_id!r} not found",
                ExitCode.NOT_FOUND,
            )
        if not agent.enabled:
            raise AgentUnavailable(
                f"agent {agent.name!r} is disabled on {self.name or self.id}",
                ExitCode.REFUSED,
            )
        return agent

    async def create_process(self, prompt: str = "", **options) -> "AgenticProcess":
        """Project the deployed agent onto an AgenticProcess (``agent_run.create_agentic_process_from_agent``), through
        this placement. Not saved, not started.

        A separate verb rather than a pair of ``launch`` flags because most
        callers genuinely want only this half: they own the save (to add
        ``notify``/``owner``), or the start (to attach a Shell, or drive the
        turns themselves), or neither — ``flow diagnose`` and the migration
        runner both spawn from a process that is never persisted at all.
        """
        from flow_sdk.builtin.agent_run import create_agentic_process_from_agent  # noqa: PLC0415

        agent = await self._require_agent()
        # This deployment's main-agent overrides win over the definition for every launch through it.
        process = await create_agentic_process_from_agent(agent, prompt, overrides=self.overrides_for(agent), **options)
        process.deployment_id = self.id  # provenance: the run came through this placement
        # Which agent it runs as: a local deployment launches agents other than its main one.
        process.context_data = {**(process.context_data or {}), "agent_typeid": str(agent.typeid)}
        return process

    async def launch(
        self, prompt: str, *, wait: bool = False, input: Any = None, output_spec: Any = None, **options
    ) -> "PromptResult":
        """``create_process`` + save + run the first turn — answered as a
        ``PromptResult`` whose ``executor`` names the process. Never raises for
        an outcome.

        Without ``wait``, OK means the turn was ACCEPTED (it runs on in the
        background) — the answer ``send_turn`` gives. With ``wait=True`` it is
        the RUN's answer once the worker settles, read the way
        ``AgenticProcess.run`` reads it. Not taken is NOT_YET (``busy`` when a
        turn is in flight); a disabled agent is REFUSED, a missing one NOT_FOUND.
        A caller that needs the process resolves it from ``executor``.

        ``input`` / ``output_spec``: typed folder I/O — see ``process_io``; the agent's declared ``input`` /
        ``output`` apply when omitted, and the output is read back only with ``wait=True``.
        """
        from flow_sdk.builtin.agentic_process.process_io import (  # noqa: PLC0415
            check_declared_input,
            declared_output_spec,
            prepare_io,
            resolve_output_spec,
            take_turn,
        )

        agent = await self.main_agent()
        spec = resolve_output_spec(output_spec) or declared_output_spec(getattr(agent, "output", None))
        check_declared_input(input, getattr(agent, "input", None))
        try:
            proc = await self.create_process(prompt, **options)
        except AgentUnavailable as gone:
            return gone.answer()
        prepare_io(proc, input=input, output_spec=spec)
        await proc.save()
        return await take_turn(proc, prompt, spec, wait=wait)

    async def use(self, *, owner=None, launch_surface: str | None = None, **options) -> "AgenticProcess":
        """Open a session AS this agent: a visible, headless Chat process, saved,
        with no first turn — the human types it.

        The interactive counterpart of :meth:`launch`. Same bundle (worker,
        model, permissions, system prompt, dirs, ``deployment_id``); what
        differs is only the surface: ``process_type=chat`` and stream-json
        output so the vibe/chat pane can render it, keyed to the agent through
        ``target_typeid_str`` so "sessions of this agent" is one query.
        Always a NEW process — using an agent starts a fresh session as it.
        """
        from flow_sdk.builtin.project import Project  # noqa: PLC0415
        from flow_sdk.flowpad_types.enums import ProcessKind  # noqa: PLC0415

        # Same routing rule as ``run``: a session opens on the node the agent is
        # placed on. A remote placement is opened THROUGH THE HUB, which reaches
        # the machine and hands back a same-id process this tier adopts as a
        # route row (see ``_use_on_hub``); ``run`` still refuses it (see
        # ``agent_run.dispatch_agent_run``).
        if not self.is_local:
            return await self._use_on_hub(owner=owner, launch_surface=launch_surface)
        agent = await self._require_agent()  # ``create_process`` re-reads it from the memoized ``_element``
        # Peeked, not popped — ``create_process`` stays the one owner of the
        # caller-else-agent fallback. It is read here because the acting project
        # has to drive the WORKDIR too: resolving cwd from ``agent.project_id``
        # would open a help-desk agent's session inside the vendor's checkout
        # rather than the customer's project.
        workdir = options.pop("workdir", None)
        project_id = options.get("project_id") or agent.project_id
        if not workdir and project_id:
            project = await Project.get_by_id(project_id)
            workdir = getattr(project, "fs_storage_mount_path", None) if project else None
        proc = await self.create_process(
            "",
            name=options.pop("name", None) or agent.display_name,
            process_type=ProcessKind.CHAT.value,
            visible=True,
            pty_mode=False,
            output_format="stream-json",
            workdir=workdir,
            target_typeid_str=str(agent.typeid),
            **options,
        )
        # The opener's surface (``"app"`` from the Flowpad app) — the COMMON_UI system-prompt layer.
        if surface := launch_surface_fields(launch_surface):
            proc.context_data = {**(proc.context_data or {}), **surface}
        await proc.save(owner)
        return proc

    async def _use_on_hub(self, *, owner=None, launch_surface: str | None = None) -> "AgenticProcess":
        """Open a session on this REMOTE placement through the hub, and adopt the
        process it minted as a route row. The hub refuses a placement it never
        made — a cloud row minted locally has no counterpart there."""
        from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

        agent = await self._require_agent()
        # ``launch_surface`` rides along so the placement machine's ``use_action`` can
        # stamp it (``COMMON_UI`` layer); a hub that does not forward it drops it.
        body = {"deployment_id": self.id, **launch_surface_fields(launch_surface)}
        opened = await HubProxy.call("POST", agent.get_type(), agent.id, "use", payload=body)
        process_id = str((opened or {}).get("process_id") or "")
        if not is_valid_entity_id(process_id):
            raise RuntimeError("the hub returned an invalid process for this deployment")
        return await AgenticProcess.adopt_route(process_id=process_id, deployment=self, agent=agent, owner=owner)

    async def runs(self, limit: int = 50) -> list["AgenticProcess"]:
        from flow_sdk.builtin.agentic_process import AgenticProcess  # noqa: PLC0415

        # Bound and ordering go into the query, not a Python slice: a long-lived
        # deployment would otherwise hydrate every process it ever produced to
        # hand back `limit` of them — in arbitrary order.
        #
        # `match` must be explicit. QueryFilter.parse wraps a bare dict entirely
        # into `match`, so passing order_by/limit as top-level keys would turn
        # them into field predicates that match nothing.
        return await AgenticProcess.get_all(
            {
                "match": {"deployment_id": self.id},
                "order_by": {"created_date": "desc"},
                "limit": limit,
            }
        )

    # ── validators ────────────────────────────────────────────────────────

    @field_validator("artifact_id", mode="before")
    @classmethod
    def _valid_artifact_id(cls, value: Any) -> str | None:
        if value in (None, ""):
            return None
        candidate = str(value).strip()
        if not is_valid_entity_id(candidate):
            raise ValueError("artifact_id must be a UUID v4 or v5")
        return candidate

    @field_validator("pending_upgrade", mode="before")
    @classmethod
    def _known_upgrade_fields(cls, value: Any) -> Any:
        # The hub's row also holds what it needs to run and undo the upgrade, which is not for here.
        if not isinstance(value, dict):
            return value
        return {name: value[name] for name in PendingUpgradeSpec.model_fields if name in value}

    @field_validator("provider_labels", mode="before")
    @classmethod
    def _string_provider_labels(cls, value: Any) -> dict[str, str]:
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise ValueError("Deployment provider_labels must be an object")
        return {str(key): str(item) for key, item in value.items() if item is not None}

    @field_validator("observations")
    @classmethod
    def _temporal_observation_windows(
        cls,
        value: dict[DeploymentObservationKind, DeploymentObservation],
    ) -> dict[DeploymentObservationKind, DeploymentObservation]:
        for kind in (DeploymentObservationKind.COST, DeploymentObservationKind.ACTIVITY):
            observation = value.get(kind)
            if observation and (observation.window_start is None or observation.window_end is None):
                raise ValueError(f"{kind.value} observation requires a declared window")
        return value


def _local_node_typeid() -> str:
    """This computer's ComputeNode, by its deterministic id — pure, no DB read (``compute_node_id`` rule)."""
    from flow_sdk.builtin.faas.compute_node import ComputeNode  # noqa: PLC0415

    return f"{EntityType.COMPUTE_NODE.value}-{ComputeNode._local_id()}"


@action.post(action_name="adopt", types=[EntityType.DEPLOYMENT.value], allow_missing_target=True)
async def adopt_deployment_action():
    """`POST /deployment/<id>/adopt {<the hub's deployment record>}` — on a cloud machine, key this
    machine's local deployment of the record's project by the hub's id ``<id>``, with its main agent;
    serving when it has one. The id is the hub's, so the row need not exist here yet."""
    from flow_sdk.builtin import agent_places  # noqa: PLC0415
    from flow_sdk.builtin.agent_schedule import ScheduleError  # noqa: PLC0415
    from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415
    from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

    request_info = get_current_request_info()
    if not request_info or not request_info.target_entity_typeid:
        return ApiFailResponse(message="adopt requires deployment/<id>/adopt", status_code=400)
    body = (await request_info.get_post_data()) or {}
    record = {**body, "id": str(request_info.target_entity_typeid.id)}
    try:
        adopted = await agent_places.adopt_deployment(record)
    except ScheduleError as exc:
        return ApiFailResponse(message=str(exc), status_code=exc.status_code)
    return ApiSuccessResponse(data=adopted.model_dump(mode="json"))


@action.post(action_name="install-missing", types=[EntityType.DEPLOYMENT.value], allow_missing_target=True)
async def install_missing_on_machine_action():
    """`POST /deployment/<id>/install-missing {<the hub's deployment record>, install}` — on a person's own machine,
    what its main agent lacks here that Flowpad can install, and with ``install`` start installing it. Answers
    ``{missing, installing}`` at once. The row need not exist here: the adopt that found it missing wrote nothing."""
    from flow_sdk.builtin import agent_places  # noqa: PLC0415
    from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415
    from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

    request_info = get_current_request_info()
    if not request_info or not request_info.target_entity_typeid:
        return ApiFailResponse(message="install-missing requires deployment/<id>/install-missing", status_code=400)
    body = (await request_info.get_post_data()) or {}
    record = {**body, "id": str(request_info.target_entity_typeid.id)}
    return ApiSuccessResponse(data=await agent_places.install_missing(record, install=bool(body.get("install"))))


@action.post(action_name="unadopt", types=[EntityType.DEPLOYMENT.value], allow_missing_target=True)
async def unadopt_deployment_action():
    """`POST /deployment/<id>/unadopt` — the inverse of ``adopt``: the hub deleted this deployment, so stop
    its process here and drop the row. A person's own machine is told this way; the hub destroys any other.
    An id this machine does not hold is already done."""
    from flow_sdk.request_context.methods import get_current_request_info  # noqa: PLC0415
    from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

    request_info = get_current_request_info()
    if not request_info or not request_info.target_entity_typeid:
        return ApiFailResponse(message="unadopt requires deployment/<id>/unadopt", status_code=400)
    deployment_id = str(request_info.target_entity_typeid.id)
    existing = await Deployment.get_one({"id": deployment_id})
    if await Deployment.mirror_hub_row({"id": deployment_id}, "delete"):
        Deployment.announce_synced(str(existing.parent_type_id))
    return ApiSuccessResponse(data={"id": deployment_id})


__all__ = ["NODE_PROVIDERS", "Deployment", "DeploymentIdentity"]

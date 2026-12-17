"""An agent's requirements, and whether a deployment satisfies them — names only, never a value.

**Requirements** are derived from what the agent owns — each data source's ``auth`` and its driver's
``permissions``, each MCP server's ``${VAR}`` references — and merged with entries a person authored
(its ``dependencies``); :func:`refresh_requirements` keeps them on the agent's row.

**Readiness** answers per requirement at one deployment (``credential_store.Placement``):

* a credential or variable — its values are present in the store that deployment keeps them in →
  ``declared`` (a key is present; what it allows cannot be checked); else ``missing``;
* an OAuth permission or connection — the connection is held and grants the mapped scopes → ``verified``;
* an API-key permission — the variable that grants it is present → ``declared``; a variable that is one way of
  a ONE_OF credential stands for the whole group: whichever way the credential uses grants it;
* a command-line tool — the shipped op's check passes here → ``verified``; on a machine the hub makes it is
  ``declared`` (installed when it starts); no shipped op → ``missing``, not available.
"""

from __future__ import annotations

import logging
import re
import shutil
from typing import TYPE_CHECKING, Any, Optional

from flow_sdk.schema.data_spec.credential_status_spec import active_way, way_named, ways
from flow_sdk.schema.data_spec.permission_spec import (
    MECHANISM_API_KEY,
    STATUS_DECLARED,
    STATUS_MISSING,
    STATUS_VERIFIED,
)
from flow_sdk.schema.data_spec.requirement_spec import (
    REQUIREMENT_CONNECTION,
    REQUIREMENT_CREDENTIAL,
    REQUIREMENT_FUNDING,
    REQUIREMENT_PERMISSION,
    REQUIREMENT_TOOL,
    REQUIREMENT_VARIABLE,
    ReadinessItemSpec,
    ReadinessSpec,
    RequirementSpec,
)
from flow_sdk.schema.data_spec.returned_value_spec import ExitCode

if TYPE_CHECKING:
    from collections.abc import Iterable

    from flow_sdk.builtin.agent import Agent
    from flow_sdk.builtin.data_source import DataSource
    from flow_sdk.builtin.deployment import Deployment
    from flow_sdk.schema.data_spec.dependency_spec import DependencySpec

logger = logging.getLogger(__name__)

#: ``${NAME}`` / ``$NAME`` — an MCP server env value that reads a variable instead of carrying one.
_VAR_REF = re.compile(r"^\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?$")


# ── requirements ──────────────────────────────────────────────────────────────


async def driver_of(provider: str) -> Any:
    """The loaded driver ``provider`` names (an authored driver's folder loads on first use); ``None`` when
    it cannot load: it needs nothing we can name."""
    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415

    try:
        return await DataDriver.find(provider or "")
    except Exception:  # noqa: BLE001
        return None


async def auth_of(source: "DataSource") -> Any:
    """``source``'s driver ``auth`` — its driver loaded first; ``None`` when the driver cannot load."""
    return source._auth() if await driver_of(source.provider or "") is not None else None


def connection_of(req: RequirementSpec) -> Optional[tuple[str, list[str]]]:
    """``(connection provider, scopes)`` a requirement is granted through, or ``None`` when no
    connection grants it (a credential, a variable, an API-key or IAM permission)."""
    from flow_sdk import permissions  # noqa: PLC0415

    if req.kind == REQUIREMENT_CONNECTION:
        return req.name, list(req.scopes)
    if req.kind == REQUIREMENT_PERMISSION:
        return permissions.oauth_grant(req.name)
    return None


async def requirements_of_dependencies(
    dependencies: "Iterable[DependencySpec]", project: Any = None, *, used_by: list[str], writes: bool = True,
    derived: bool = True, known: Any = None,
) -> list[RequirementSpec]:
    """``dependencies`` as the requirements a person acts on: permissions, connections, credentials, variables,
    tools. ``writes``: whether the asset writes (a write-only permission or scope is asked only then).
    ``known``: ``(credentials in scope, shipped templates)`` the caller already read (either may be ``None``)."""
    from flow_sdk import permissions  # noqa: PLC0415
    from flow_sdk.schema.data_spec.credential_spec import CredentialSpec  # noqa: PLC0415

    out: list[RequirementSpec] = []
    names: list[str] = []
    for dep in dependencies:
        common = {"why": dep.why, "derived": derived, "used_by": used_by, "optional": dep.optional}
        asked = [
            (name, mapping) for name in dep.permissions
            if not ((mapping := permissions.mapping(name)) is not None and mapping.writes and not writes)
        ]
        if asked:  # the permission words, each asked only when the asset uses it
            out += [
                RequirementSpec(kind=REQUIREMENT_PERMISSION, name=name, **{**common, "why": mapping.why if mapping else dep.why})
                for name, mapping in asked
            ]
        elif dep.connection is not None:
            conn = dep.connection
            scopes = list(dict.fromkeys([*conn.scopes, *(conn.write_scopes if writes else [])]))
            out.append(RequirementSpec(
                kind=REQUIREMENT_CONNECTION, name=conn.provider, group=conn.group, scopes=scopes, **common
            ))
        elif isinstance(dep.credential, str):
            out.append(RequirementSpec(
                kind=REQUIREMENT_CREDENTIAL, name=dep.credential, vars=list(dep.vars.values()), hub_made=dep.hub_made,
                **common,
            ))
        elif isinstance(dep.credential, CredentialSpec):
            names += list(dep.vars) or list(dep.credential.vars)
        elif dep.kind in (REQUIREMENT_TOOL, REQUIREMENT_FUNDING) and isinstance(dep.match, str):
            out.append(RequirementSpec(kind=dep.kind, name=dep.match, **common))
    if names:
        from flow_sdk.builtin.credential_service import credential_for_need  # noqa: PLC0415

        pairs, templates = known or (None, None)
        owner = {
            var: str(spec.name)
            for var, spec in (await credential_for_need(names, project, pairs=pairs, templates=templates)).items()
        }
        by_credential: dict[str, list[str]] = {}
        for name in names:
            if name in owner:
                by_credential.setdefault(owner[name], []).append(name)
            else:
                out.append(RequirementSpec(kind=REQUIREMENT_VARIABLE, name=name, derived=derived, used_by=used_by))
        out += [
            RequirementSpec(kind=REQUIREMENT_CREDENTIAL, name=cred, vars=vars_, derived=derived, used_by=used_by)
            for cred, vars_ in by_credential.items()
        ]
    return out


async def requirements_of_source(
    source: "DataSource", project: Any = None, *, known: Any = None
) -> list[RequirementSpec]:
    """What one data source needs: its one dependency shape (``declared_dependencies``: the driver's needs,
    then the source's own) as requirements."""
    from flow_sdk.dependencies.declared import declared_dependencies  # noqa: PLC0415

    driver = await driver_of(source.provider or "")
    if driver is None:
        return []
    return await requirements_of_dependencies(
        declared_dependencies(source, driver=driver).values(), project, known=known,
        used_by=[str(source.name or source.id)], writes=not getattr(source, "read_only", False),
    )


def merge(requirements: list[RequirementSpec]) -> list[RequirementSpec]:
    """One entry per ``(kind, name, on)``: variables, scopes and users unioned; authored wins over derived."""
    merged: dict[tuple, RequirementSpec] = {}
    for req in requirements:
        first = merged.get(req.key)
        if first is None:
            merged[req.key] = req
            continue
        merged[req.key] = first.model_copy(
            update={
                "vars": list(dict.fromkeys([*first.vars, *req.vars])),
                "scopes": list(dict.fromkeys([*first.scopes, *req.scopes])),
                "used_by": list(dict.fromkeys([*first.used_by, *req.used_by])),
                "why": first.why or req.why,
                "derived": first.derived and req.derived,
            }
        )
    return list(merged.values())


async def project_of(agent: "Agent") -> Any:
    from flow_sdk.builtin.asset_publishing import owning_project  # noqa: PLC0415

    return await owning_project(agent)


async def derive_requirements(agent: "Agent", project: Any = None) -> list[RequirementSpec]:
    """Everything ``agent`` needs, from what it owns right now (``project``: its own, looked up
    when not given)."""
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415

    project = project or await project_of(agent)
    out: list[RequirementSpec] = []
    for source in await DataSource.find_owned(agent.typeid):
        out += await requirements_of_source(source, project)
    refs: dict[str, str] = {}
    for spec in await agent.resolved_mcp_specs():
        for value in (spec.env or {}).values():
            if match := _VAR_REF.match(str(value).strip()):
                refs.setdefault(match.group(1), f"mcp:{spec.name}")
    from flow_sdk.builtin.credential_service import credential_for_need  # noqa: PLC0415

    owner = {var: str(spec.name) for var, spec in (await credential_for_need(refs, project)).items()}
    for var, user in refs.items():
        kind = REQUIREMENT_CREDENTIAL if var in owner else REQUIREMENT_VARIABLE
        out.append(
            RequirementSpec(
                kind=kind, name=owner.get(var, var), vars=[var] if var in owner else [], derived=True, used_by=[user]
            )
        )
    return merge(out)


async def authored_requirements(agent: "Agent", project: Any = None) -> list[RequirementSpec]:
    """What ``agent`` declares it needs itself (its ``dependencies``), as requirements."""
    return await requirements_of_dependencies(
        (agent.dependencies or {}).values(), project, used_by=[str(agent.name)], derived=False
    )


async def requirements(agent: "Agent", project: Any = None) -> list[RequirementSpec]:
    """The agent's requirements now: what it declares, then what it owns."""
    return merge([*await authored_requirements(agent, project), *await derive_requirements(agent, project)])


def _in_a_fixed_order(wanted: list[RequirementSpec]) -> list[RequirementSpec]:
    return sorted(
        (
            r.model_copy(update={"vars": sorted(r.vars), "scopes": sorted(r.scopes), "used_by": sorted(r.used_by)})
            for r in wanted
        ),
        key=lambda r: str(r.key),
    )


async def refresh_requirements(agent: "Agent") -> bool:
    """Keep the current requirements on the agent's row (never its file: they are computed from what it declares
    and owns); ``True`` when they changed."""
    current = await requirements(agent)
    if _in_a_fixed_order(current) == _in_a_fixed_order(agent.requirements or []):
        return False  # the sources are read in no fixed order: the same needs must not dirty the checkout
    agent.requirements = current or None
    await agent.save()
    return True


# ── command-line tools ────────────────────────────────────────────────────────


async def tool_op(name: str) -> Any:
    """The op that checks and installs the tool ``name``: this install's own ``<name>-on-path``, or ``None``.
    Never a project's or an agent's, which would let a repository supply an install command."""
    from flow_sdk.builtin.compute_op import ComputeOp  # noqa: PLC0415
    from flow_sdk.config import is_running_install_path  # noqa: PLC0415

    try:
        op = await ComputeOp.by_name(f"{name}-on-path")
    except ValueError:  # several rows, none of them this install's
        return None
    return op if op is not None and op.asset_ref and is_running_install_path(op.asset_ref) else None


def _tool_fix(name: str, op: Any) -> str:
    if op is None:
        return f"{name} is not available: Flowpad has no installer for it"
    return f"{name} is not installed: run the project's setup on that machine (`flow project setup`)"


def declared_tools(agent: "Agent") -> list[str]:
    """The command-line tools ``agent`` declares (its ``tool`` dependencies)."""
    return [
        dep.match for dep in (getattr(agent, "dependencies", None) or {}).values()
        if dep.kind == REQUIREMENT_TOOL and isinstance(dep.match, str)
    ]


async def missing_tools(agent: "Agent") -> list[tuple[str, Any]]:
    """``(name, op)`` for each tool ``agent`` declares that is not on THIS machine. Only checks."""
    missing = []
    for name in declared_tools(agent):
        op = await tool_op(name)
        if op is None or (await op.check()).exit_code is not ExitCode.OK:
            missing.append((name, op))
    return missing


async def tools_blocker(agent: "Agent") -> str:
    """What a person's own machine lacks for ``agent``, pointing at the project's setup there; ``""`` when
    nothing can be installed by it. Nothing is installed."""
    return "; ".join(_tool_fix(name, op) for name, op in await missing_tools(agent) if op is not None)


async def prepare_tools(
    agent: "Agent", deployment_id: str, *, owner_approved: bool = False, worker_type: str = ""
) -> dict[str, str]:
    """Before deployment ``deployment_id`` answers on THIS machine, install what it needs where that was approved:
    on a machine the hub made for it, the declared tools; with ``owner_approved`` (a person's own machine whose owner
    pressed "Install it there"), what :func:`installable_missing` names for ``worker_type``; on any other, nothing.
    What is still missing is written on the deployment (``tool_problems``); what this run could not install (or, on
    no approval, what is missing) is returned."""
    from flow_sdk.builtin.deployment import HUB_MADE_PROVIDERS, Deployment  # noqa: PLC0415
    from flow_sdk.builtin.project_setup import install_tools  # noqa: PLC0415

    row = None if owner_approved else await Deployment.get_by_id(deployment_id)
    if owner_approved:
        names = await installable_missing(agent, worker_type)
    elif row is not None and row.machine_provider in HUB_MADE_PROVIDERS:
        names = declared_tools(agent)
    else:
        names = None
    if names is None:
        problems = {name: _tool_fix(name, op) for name, op in await missing_tools(agent)}
    else:
        try:
            problems = await install_tools(names, root=f"deployment-{deployment_id}") if names else {}
        except Exception as exc:  # noqa: BLE001 -- the agent still answers; the owner is told
            logger.exception("installing %s failed", ", ".join(names))
            problems = {name: f"{name} could not be installed: {exc}" for name in names}
    if problems:
        logger.warning("deployment %s: %s", deployment_id, "; ".join(problems.values()))
    # A declared tool nothing here installs is still missing after an owner's install, though it was not asked for.
    unsolved = {n: _tool_fix(n, op) for n, op in await missing_tools(agent) if op is None} if owner_approved else {}
    await _record_tool_problems(deployment_id, {**unsolved, **problems})
    return problems


async def recheck_tools(deployment: "Deployment") -> dict[str, str]:
    """The recorded ``tool_problems`` that still hold: a tool installed since, or no longer declared, is dropped
    from the deployment. Only checks, and only while something was missing."""
    if not deployment.tool_problems:
        return {}
    agent = await deployment.main_agent()
    still = {name for name, _ in await missing_tools(agent)} if agent is not None else set()
    problems = {name: why for name, why in deployment.tool_problems.items() if name in still}
    if problems != deployment.tool_problems:
        await _record_tool_problems(str(deployment.id), problems)
    return problems


async def _record_tool_problems(deployment_id: str, problems: dict[str, str]) -> None:
    from flow_sdk.builtin.deployment import Deployment  # noqa: PLC0415

    # Read now: an install takes minutes, and saving the row held before it would undo what changed meanwhile.
    row = await Deployment.get_by_id(deployment_id)
    if row is None or row.tool_problems == problems:
        return
    row.tool_problems = problems
    await row.save()


async def describe_tools(wanted: list[RequirementSpec]) -> list[RequirementSpec]:
    """``wanted`` as the deploy dialog lists it: each tool says what a cloud machine will do about it."""
    out = []
    for req in wanted:
        if req.kind == REQUIREMENT_TOOL:
            op = await tool_op(req.name)
            why = "installed when the machine starts" if op is not None else _tool_fix(req.name, None)
            req = req.model_copy(update={"why": why})
        out.append(req)
    return out


async def _tool_item(req: RequirementSpec, deployment: Optional["Deployment"]) -> ReadinessItemSpec:
    """``deployment``: the cloud placement asked about, ``None`` for this computer."""
    from flow_sdk.builtin.deployment import HUB_MADE_PROVIDERS  # noqa: PLC0415

    op = await tool_op(req.name)
    if op is None:
        return ReadinessItemSpec(requirement=req, status=STATUS_MISSING, fix=_tool_fix(req.name, None))
    if deployment is None:
        if (await op.check()).exit_code is ExitCode.OK:
            return ReadinessItemSpec(requirement=req, status=STATUS_VERIFIED, where="installed on this computer")
    elif deployment.target.provider in HUB_MADE_PROVIDERS:
        return ReadinessItemSpec(requirement=req, status=STATUS_DECLARED, where="installed when the machine starts")
    return ReadinessItemSpec(requirement=req, status=STATUS_MISSING, fix=_tool_fix(req.name, op))


# ── readiness ─────────────────────────────────────────────────────────────────


class NotReady(RuntimeError):
    """A deploy refused by the readiness gate: ``readiness`` names each missing value and its fix."""

    def __init__(self, readiness: ReadinessSpec, deployment: Optional["Deployment"] = None):
        self.readiness = readiness
        #: The placement that was refused — where its fixes go.
        self.deployment = deployment
        missing = ", ".join(i.requirement.name for i in readiness.items if i.blocks)
        super().__init__(f"not ready to deploy: {missing} missing")


async def _connection_item(req: RequirementSpec, connector: str, scopes: list[str]) -> ReadinessItemSpec:
    from flow_sdk import connections  # noqa: PLC0415
    from flow_sdk.core.connections.specs import coverage  # noqa: PLC0415

    group = getattr(req, "group", "") or ""
    where = f"connection {connector}" + (f" ({group})" if group else "")
    try:  # the SDK's list: readiness also runs in a CLI or worker process, which asks the backend
        rows = await connections.list_connections(include_unconnected=True)
    except Exception:  # noqa: BLE001 — no answer about grants reads as not connected
        rows = []
    state, missing = coverage(rows, connector, scopes, group)
    if state == "connected":
        return ReadinessItemSpec(requirement=req, status=STATUS_VERIFIED, where=where, connection=connector)
    named = connector + (f" --group {group}" if group else "")
    fix = f"reconnect {named}, granting {', '.join(missing)}" if missing else f"flow connections connect {named}"
    return ReadinessItemSpec(requirement=req, status=STATUS_MISSING, where=where, connection=connector, fix=fix)


async def _funding_item(deployment: "Deployment") -> Optional[ReadinessItemSpec]:
    """Can the cloud placement pay for a model turn? Its token allocation or its owner's capped default, as the
    hub resolves it; a used-up limit is ``missing``, named. ``None`` when the hub cannot say (never a refusal)."""
    try:
        funding = await deployment.funding()
    except Exception:  # noqa: BLE001 — an unanswerable question does not block a deploy
        return None
    if not isinstance(funding, dict):
        return None
    req = RequirementSpec(kind=REQUIREMENT_FUNDING, name="model funding", derived=True)
    label = "its token allocation" if funding.get("kind") == "allocation" else "your capped default"
    where = f"{funding.get('name') or '—'} ({label})"
    if exhausted := str(funding.get("exhausted") or ""):
        return ReadinessItemSpec(
            requirement=req,
            status=STATUS_MISSING,
            where=where,
            fix=f"{exhausted}: raise the limit (Configure) or wait for it to reset",
        )
    return ReadinessItemSpec(requirement=req, status=STATUS_VERIFIED, where=where)


async def _local_funding_item(agent: "Agent", project: Any) -> Optional[ReadinessItemSpec]:
    """Can THIS computer pay for the agent's turns? The funding layer's own answer for the harness the
    agent runs on (the user's default harness when it names none) -- the source a spawn would get,
    or the reason nothing would, as the resolver states it. ``None`` when it cannot say."""
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (  # noqa: PLC0415
        worker_capability_kind,
    )
    from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import funding_status  # noqa: PLC0415
    from flow_sdk.schema.data_spec.llm_source_spec import LLMScope  # noqa: PLC0415

    try:
        funding = await funding_status(scope=LLMScope.of_project(str(getattr(project, "id", "") or "")))
    except Exception:  # noqa: BLE001 — an unanswerable question does not block a run
        return None
    if agent.worker_type:
        kind = worker_capability_kind(agent.worker_type)
        pick, reason = funding.resolved.get(kind), funding.blocked.get(kind, "")
    else:  # the user's default harness: the funding record's own set-up verdict
        kind, pick, reason = funding.default.kind, funding.default.source, funding.default.reason
    if not kind:
        return None
    req = RequirementSpec(kind=REQUIREMENT_FUNDING, name="model funding", derived=True)
    if pick is not None:
        return ReadinessItemSpec(requirement=req, status=STATUS_VERIFIED, where=pick.name or kind)
    reason = reason or f"nothing funds {kind} on this computer"
    return ReadinessItemSpec(
        requirement=req, status=STATUS_MISSING, where=kind, fix=f"{reason}: run `flow llm set auto`"
    )


async def worker_blocker(worker_type: str, project: Any, *, hub_funds: bool = False) -> str:
    """Why the worker an agent runs on (``worker_type``; blank: the default) cannot take a turn on THIS
    machine, ``""`` when it can: its CLI is not installed, or nothing funds it (signed out, no key, no
    budget). ``hub_funds``: the placement brings its own token allocation, so no sign-in is needed here.
    Says what to do on this machine; asks the CLI again, so a fix made a moment ago counts."""
    from flow_sdk.builtin.agentic_process.cli_drivers import get_driver  # noqa: PLC0415
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (  # noqa: PLC0415
        worker_is_installed,
    )
    from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import funding_status  # noqa: PLC0415
    from flow_sdk.builtin.capability import Capability  # noqa: PLC0415
    from flow_sdk.flowpad_types.vendors import vendor_or_none  # noqa: PLC0415
    from flow_sdk.schema.data_spec.llm_source_spec import LLMScope  # noqa: PLC0415

    driver = get_driver(worker_type or None)
    vendor = vendor_or_none(driver.name)
    if vendor is None:
        return ""
    if not worker_is_installed(vendor.key):
        wizard = f"llm-setup-{vendor.worker_type.replace('_', '-')}"
        return (
            f"{vendor.label} is not installed on this machine. Install it there with "
            f"`flow wizard run {wizard}`, then deploy again."
        )
    if hub_funds:
        return ""
    try:
        if (cap := await Capability.get_by_kind(vendor.capability_kind)) is not None:
            await cap.refresh_login_state()
        funding = await funding_status(refresh=True, scope=LLMScope.of_project(str(getattr(project, "id", "") or "")))
    except Exception:  # noqa: BLE001 — an unanswerable question does not block a deploy
        logger.warning("could not tell what funds %s here", vendor.key, exc_info=True)
        return ""
    # A harness the funding record does not list cannot be judged here.
    if funding.resolved.get(vendor.capability_kind, True) is not None:
        return ""
    reason = funding.blocked.get(vendor.capability_kind) or f"{vendor.label} is not signed in"
    spec = getattr(driver, "device_login_spec", None)
    how = f" (`{' '.join(spec.login_argv)}`)" if spec is not None else ""
    return f"{vendor.label} cannot run on this machine: {reason}. Sign in on that machine{how}, then deploy again."


async def installable_missing(agent: "Agent", worker_type: str) -> list[str]:
    """What ``agent`` lacks on THIS machine that this install can put there, by tool name (each runs its
    ``<name>-on-path`` op, ``project_setup.install_tools``): git, the CLI of the worker it runs on, then its
    declared tools. Only checks."""
    from flow_sdk.builtin.agentic_process.cli_drivers import get_driver  # noqa: PLC0415
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (  # noqa: PLC0415
        worker_is_installed,
    )
    from flow_sdk.flowpad_types.vendors import vendor_or_none  # noqa: PLC0415
    from flow_sdk.utils.git_usable import git_usable  # noqa: PLC0415

    # Git is Flowpad's own need, whatever the agent declares: a project update and storing a value both run it.
    names = [] if shutil.which("git") and git_usable() else ["git"]
    vendor = vendor_or_none(get_driver(worker_type or None).name)
    if vendor is not None and vendor.install_tool and not worker_is_installed(vendor.key):
        if await tool_op(vendor.install_tool) is not None:
            names.append(vendor.install_tool)
    return names + [name for name, op in await missing_tools(agent) if op is not None and name not in names]


def _needed_names(row, declared: list[str] = ()) -> list[str]:
    """The values a credential requirement stands on: ``declared`` (what a driver names; default: none), every
    MUST one, and of a ONE_OF group its active way (``active_way`` — whatever holds it: a store, a sign-in, a
    grant) — or, while none is there, every member a store can hold (any one of them would do). A declared
    member of the group counts only while it is the way in use."""
    by_name = {v.env_var: v for v in row.vars}
    grouped = ways(by_name)
    members = [n for group in grouped.values() for n in group]
    if declared and not members:
        return list(declared)
    active = active_way(by_name, row.setup_choice, lambda name: by_name[name].present, grouped)
    if not active:
        group = [n for n in members if by_name[n].holds_value]
    else:  # a sign-in there unchosen holds no stored value to name: it settles the group by itself
        chosen = active == way_named(by_name, row.setup_choice, grouped)
        group = [n for n in grouped[active] if chosen or by_name[n].holds_value]
    needed = [v.env_var for v in row.vars if v.is_must] + group
    if not declared:
        return needed
    return [n for n in declared if n not in members or n in needed] + [n for n in needed if n not in declared]


def _values_item(
    req: RequirementSpec, names: list[str], present: dict[str, tuple[bool, str]], fix: str, remedy: str = ""
) -> ReadinessItemSpec:
    missing = [n for n in names if not present.get(n, (False, ""))[0]]
    where = ", ".join(sorted({present[n][1] for n in names if n in present})) or "no store declares it"
    if missing or not names:
        return ReadinessItemSpec(
            requirement=req,
            status=STATUS_MISSING,
            where=where,
            fix=fix,
            vars=list(names),
            missing=missing,
            remedy=remedy if names else "",
        )
    return ReadinessItemSpec(requirement=req, status=STATUS_DECLARED, where=where, vars=list(names))


async def readiness(
    agent: Optional["Agent"], deployment: Optional["Deployment"] = None, *, project: Any = None
) -> ReadinessSpec:
    """Does ``deployment`` (default: this computer) satisfy what it runs: its project's own credentials
    and its main ``agent``'s requirements (``None``: a deployment with no agent)?"""
    import asyncio  # noqa: PLC0415

    from flow_sdk import permissions  # noqa: PLC0415
    from flow_sdk.builtin.credential_status import credentials_status  # noqa: PLC0415

    deployment_id = str(deployment.id) if deployment is not None else ""
    project = project if project is not None else (await project_of(agent) if agent is not None else None)
    # A cloud machine uses a connection only through the owner's authorization for THAT deployment;
    # holding the connection on this computer is not enough.
    cloud = deployment is not None and deployment.remote and not deployment.is_local

    status = await credentials_status(project, deployment_id)
    wanted = await requirements(agent, project) if agent is not None else []
    # The project's own credentials are the deployment's too: the whole project runs on the box.
    named = {r.name for r in wanted}
    wanted += [
        RequirementSpec(kind=REQUIREMENT_CREDENTIAL, name=row.name, derived=True)
        for row in status.credentials
        if row.scope == "project" and row.name not in named and _needed_names(row)
    ]
    # Asked only when something is granted through a connection: most agents need no hub round trip.
    authorized = (
        {str(a.get("provider")) for a in await deployment.authorizations()}
        if cloud and any(connection_of(req) for req in wanted)
        else set()
    )
    rows = {row.name: row for row in status.credentials}  # user first, then project: the project's own wins
    present = {v.env_var: (v.present, v.store) for row in status.credentials for v in row.vars}
    one_of = {v.env_var: row for row in status.credentials for v in row.vars if v.is_one_of}
    # A cloud deployment's missing value is filled by copying this computer's ("use mine").
    use_mine = "use_mine" if cloud else ""

    def credential_item(req: RequirementSpec, row: Any, declared: list[str]) -> ReadinessItemSpec:
        signin = getattr(row, "signin", None)
        holds_any = any(present.get(v.env_var, (False,))[0] for v in getattr(row, "vars", []))
        if signin is not None and not signin.met and signin.connection is not None and not holds_any:
            # Nothing held, and the method it would sign in with is a connection: the need is that connection.
            conn = signin.connection
            named = conn.provider + (f" --group {conn.group}" if conn.group else "")
            return ReadinessItemSpec(
                requirement=req, status=STATUS_MISSING, where=f"connection {named}", connection=conn.provider,
                fix=f"flow connections connect {named}",
            )
        names = _needed_names(row, declared=declared)
        if not names and row.state == "connected":
            # Held with no stored value at all: a sign-in on this computer settles its ONE_OF group.
            return ReadinessItemSpec(requirement=req, status=STATUS_DECLARED, where="signed in on this computer")
        return _values_item(req, names, present, f"flow credentials set {row.name} --stdin", use_mine)

    async def item(req: RequirementSpec) -> ReadinessItemSpec:
        if req.kind == REQUIREMENT_CREDENTIAL:
            if (row := rows.get(req.name)) is not None:
                return credential_item(req, row, req.vars)
            return _values_item(
                req, list(req.vars or []), present, f"flow credentials set {req.name} --stdin", use_mine
            )
        if req.kind == REQUIREMENT_VARIABLE:
            return _values_item(req, [req.name], present, f"declare a credential with {req.name}", use_mine)
        if req.kind == REQUIREMENT_TOOL:
            return await _tool_item(req, deployment if cloud else None)
        if grant := connection_of(req):
            held = await _connection_item(req, *grant)
            if not cloud or held.status == STATUS_MISSING:
                return held
            if grant[0] in authorized:
                return held.model_copy(update={"where": f"{held.where}, authorized for this deployment"})
            return held.model_copy(
                update={
                    "status": STATUS_MISSING,
                    "remedy": "authorize",
                    "fix": f"authorize {grant[0]} for this deployment",
                }
            )
        mapping = permissions.mapping(req.name)
        if mapping is not None and mapping.mechanism == MECHANISM_API_KEY and mapping.api_key:
            if (row := one_of.get(mapping.api_key)) is not None:
                return credential_item(req, row, [mapping.api_key])
            return _values_item(req, [mapping.api_key], present, f"store {mapping.api_key}", use_mine)
        return ReadinessItemSpec(
            requirement=req,
            status=STATUS_MISSING,
            fix="no grant for this permission here yet" if mapping else "no asset declares this permission",
        )

    if agent is None:
        funding = None
    else:
        funding = _funding_item(deployment) if cloud else _local_funding_item(agent, project)
    asked = [item(req) for req in wanted] + ([funding] if funding is not None else [])
    items = [i for i in await asyncio.gather(*asked) if i is not None]
    return ReadinessSpec(
        agent_id=str(agent.id) if agent is not None else "",
        deployment_id=status.deployment_id,
        environment=status.environment,
        ready=not any(i.blocks for i in items),
        items=items,
    )


__all__ = [
    "auth_of",
    "connection_of",
    "derive_requirements",
    "describe_tools",
    "installable_missing",
    "merge",
    "missing_tools",
    "prepare_tools",
    "readiness",
    "recheck_tools",
    "refresh_requirements",
    "requirements",
    "requirements_of_source",
    "tool_op",
    "tools_blocker",
]


async def use_mine(deployment_id: str, names: Optional[list[str]] = None) -> dict[str, Any]:
    """Copy this computer's values into ``deployment_id``'s store (``credential_service.copy_mine``); with no
    ``names``, every value the deployment's readiness says is missing."""
    from flow_sdk.builtin import credential_service  # noqa: PLC0415

    deployment = await credential_service._deployment(deployment_id)
    agent = await deployment.main_agent()
    element = await deployment.element()
    project = element if getattr(element, "type", None) == "project" else (await project_of(agent) if agent else None)
    if names is None:
        if agent is None and project is None:
            raise credential_service.CredentialError("name the values to copy: this deployment runs no project")
        names = (await readiness(agent, deployment, project=project)).value_names(missing_only=True)
    return await credential_service.copy_mine(deployment_id, names, project)

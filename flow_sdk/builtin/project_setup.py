"""``flow project setup``: collect what a project needs, and compile it into an ephemeral wizard.

Two pure steps, and the existing runner does the rest:

1. :func:`collect_requirements` reads — never writes — what the project's installed ROOTS need (its data
   sources, agents, dependencies, and the credentials it authored), each requirement carrying its roots, into
   :class:`SetupRequirementSpec` values. Drivers and shipped templates are the catalog: they say how to ask,
   never that something is needed;
2. :func:`compile_setup` turns them into a ``WizardSpec`` plus the ComputeOps it calls, held in
   memory (never a file, never a ``run.json``), for ``run_wizard(resolve_op=…)``.

Each requirement compiles to the shape the shipped ``dev-toolchain`` wizard already uses — the cheap
call, then an agent op for the same goal, sharing ONE completion check so the agent step skips itself
when the cheap one got there:

* oauth — ``flow connections connect <provider>``, checked by ``flow connections test``. No AI rung:
  consent is a person's click.
* tool — a command-line tool an agent declares: this install's own ``<name>-on-path`` op, as shipped
  (``readiness.tool_op``). The same steps install a hub-made machine's tools (:func:`install_tools`).
* pack — one ``ask`` per missing value (masked when secret), then ``flow credentials set --from-inputs``
  checked by ``flow credentials check``; then, when the credential carries ``setup`` instructions,
  the ``provisioner`` agent following them. An empty answer is how a person hands a value to the AI.

Values travel ask → the run's values → the environment of ``flow credentials set``. Nothing prints them.
"""

from __future__ import annotations

import asyncio
import functools
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Iterable, Optional

from flow_sdk.core.flow_command import flow_command
from flow_sdk.core.oauth.provider_registry import grant_gap
from flow_sdk.core.wizard.runner import Resolved
from flow_sdk.ingest.health import ACCESS_DENIED
from flow_sdk.request_context.detached import add_detached_done_callback, create_detached_task
from flow_sdk.schema.data_spec.compute_op_spec import AskChoiceSpec, AskOriginSpec, ComputeOpSpec, OpSubkind
from flow_sdk.schema.data_spec.credential_contract import CredentialVarKind
from flow_sdk.schema.data_spec.credential_status_spec import CredentialWaySpec, ways
from flow_sdk.schema.data_spec.project_setup_spec import (
    ONE_OF_INPUT,
    REQUIREMENT_AUTOMATION,
    REQUIREMENT_DEPENDENCY,
    REQUIREMENT_GAP,
    REQUIREMENT_PACK,
    REQUIREMENT_SOURCE,
    REQUIREMENT_WEBAPP,
    ROOT_AGENT,
    ROOT_CREDENTIAL,
    ROOT_DEPENDENCY,
    ROOT_SOURCE,
    ROOT_WEBAPP,
    ProjectReadinessSpec,
    RootRef,
    SetupRequirementSpec,
    SetupVarSpec,
    SignInQuestionSpec,
    input_name,
    one_of_answer,
)
from flow_sdk.schema.data_spec.requirement_spec import REQUIREMENT_CONNECTION, REQUIREMENT_TOOL, RequirementSpec
from flow_sdk.schema.data_spec.wizard_spec import WizardSpec

if TYPE_CHECKING:
    from flow_sdk.builtin.agent import Agent
    from flow_sdk.builtin.credential import Credential
    from flow_sdk.builtin.data_source import DataSource
    from flow_sdk.builtin.project import Project
    from flow_sdk.schema.data_spec.credential_spec import CredentialSpec
    from flow_sdk.schema.data_spec.credential_status_spec import CredentialStatusRowSpec

logger = logging.getLogger(__name__)

#: The agent every AI rung runs — "reaches one ComputeOp goal after the cheap attempt failed".
AI_AGENT = "provisioner"
PROJECT = "project"


def _inside(path: str, root: str) -> bool:
    """``path`` is ``root`` or under it — the containment the index uses."""
    from flow_sdk.fs_store.path_utils import canonical_posix_path, is_path_under  # noqa: PLC0415

    return bool(path and root) and is_path_under(canonical_posix_path(path), canonical_posix_path(root))


_ROOT_WORDS = {
    ROOT_SOURCE: "data source",
    ROOT_AGENT: "agent",
    ROOT_WEBAPP: "web app",
    ROOT_DEPENDENCY: "package",
    ROOT_CREDENTIAL: "credential",
}


def _said(what: str, name: str, detail: str | None, otherwise: str) -> str:
    """A row's one line, naming WHAT the thing is: "Web app site is not running". A detail that already starts
    with the name keeps its own sentence; any other detail follows the name; none says ``otherwise``."""
    detail = (detail or "").strip()
    if not detail:
        return f"{what} {name} {otherwise}"
    return f"{what} {detail}" if detail.startswith(name) else f"{what} {name}: {detail}"


#: The dependency states a setup row is made for, each as the row says it when its resolver gave no reason.
_DEPENDENCY_STATE = {
    "missing": "is not on this computer yet",
    "unreachable": "cannot be reached",
    "not_found": "was not found",
}


def root_label(root: RootRef) -> str:
    return f"the {_ROOT_WORDS.get(root.kind, root.kind)} {root.name!r}"


def _not_ours(root: RootRef, mount: str) -> str:
    """Why Always may not uninstall ``root``; ``""`` when it is an asset in the project's own folder."""
    if not root.asset_ref:
        return f"{root_label(root)} is not declared in this project — skip it locally"
    if not _inside(root.asset_ref, mount):
        return f"{root_label(root)} is not this project's own (it lives outside the project folder) — skip it locally"
    return ""


def skip_always_of(project: "Project", roots: list[RootRef]) -> dict:
    """ "Skip → Always" uninstalls a requirement's roots — allowed iff every one is an asset in the project's own
    folder, so the removal is a change to the project (staged in git) and not to someone else's."""
    mount = str(getattr(project, "fs_storage_mount_path", "") or "")
    why = next(
        (reason for root in roots if (reason := _not_ours(root, mount))),
        "" if roots else "nothing installed in this project needs it — skip it locally",
    )
    return {"can_skip_always": not why, "why_not_always": why, "roots": list(roots)}


def _union(items: Iterable[Any], key: Callable[[Any], Any] = lambda item: item) -> list[Any]:
    """``items`` once each, first seen first — scopes, names, roots (by ``key``)."""
    seen: dict[Any, Any] = {}
    for item in items:
        seen.setdefault(key(item), item)
    return list(seen.values())


def _by_typeid(root: RootRef) -> str:
    return root.typeid


# ── 1. collect ────────────────────────────────────────────────────────────────


async def _project_assets(entity: Any, project: "Project") -> list[Any]:
    """The rows of ``entity`` that are the project's: its own (``project_id``), and the assets under its folder
    (an agent's source lands in the agent's project folder). Queried by both keys, never scanned."""
    from flow_sdk.builtin.project import assets_under_roots  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415
    from flow_sdk.fs_store.path_utils import asset_refs_under  # noqa: PLC0415

    root = str(getattr(project, "fs_storage_mount_path", "") or "")
    keys = [ExpressionNode(op=QueryOp.EQ, operands=["project_id", str(project.id)])]
    if root:
        keys += [ExpressionNode(op=QueryOp.LIKE, operands=["asset_ref", p]) for p in asset_refs_under(root)]
    match = keys[0] if len(keys) == 1 else ExpressionNode(op=QueryOp.OR, operands=keys)
    rows = await entity.get_all(QueryFilter(match=match))
    under = {str(r.id) for r in assets_under_roots(rows, [root])} if root else set()
    return [r for r in rows if str(r.project_id or "") == str(project.id) or str(r.id) in under]


async def project_sources(project: "Project") -> list["DataSource"]:
    """The data sources that are the project's (``_project_assets``)."""
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415

    return await _project_assets(DataSource, project)


async def project_agents(project: "Project") -> list[Any]:
    """The agents that are the project's — found by the same rule as its sources."""
    from flow_sdk.builtin.agent import Agent  # noqa: PLC0415

    return await _project_assets(Agent, project)


def _root(record: Any, kind: str) -> RootRef:
    name = getattr(record, "name", "") or getattr(record, "provider", "") or record.id
    return RootRef(
        typeid=str(record.typeid), kind=kind, name=str(name), asset_ref=str(getattr(record, "asset_ref", "") or "")
    )


@dataclass
class _Pack:
    """A Credential is a suggestion only when every root asks for it optionally."""

    roots: list[RootRef] = field(default_factory=list)
    optional: bool = True
    inline: Optional["CredentialSpec"] = None


@dataclass
class _Needs:
    """What the project's roots need, before any credential row is looked at: credentials by name, connections
    by provider and group, what nothing declares (gaps) — and the sources walked, for whoever reads on."""

    packs: dict[str, _Pack] = field(default_factory=dict)
    oauth: list[tuple[RequirementSpec, RootRef]] = field(default_factory=list)
    gaps: list[SetupRequirementSpec] = field(default_factory=list)
    tools: dict[str, list[RootRef]] = field(default_factory=dict)
    sources: list[Any] = field(default_factory=list)
    #: Dependencies (cloned by Flowpad, or Local) that are behind their remote — updates waiting, never a to-do.
    updates: int = 0
    #: A package that is not on this machine may be the one that needs a derived credential.
    unsure: bool = False

    def add_pack(
        self, name: str, root: RootRef, *, optional: bool = False, inline: Optional["CredentialSpec"] = None
    ) -> None:
        pack = self.packs.setdefault(name, _Pack())
        pack.optional &= optional
        pack.inline = pack.inline or inline
        if root not in pack.roots:
            pack.roots.append(root)

    def needs_credential(self, spec: Any) -> bool:
        """Whether a root still needs the credential row ``spec`` — what keeps a derived row alive."""
        return self.unsure or str(spec.name) in self.packs


async def _needs_of_roots(project: "Project", known: Any = None) -> _Needs:
    """The one walk from installed roots to needs: each data source (from its driver, ``builtin/readiness.py``),
    then what each of the project's agents authored. A driver or template alone needs nothing. ``known``:
    ``(credentials in scope, shipped templates)`` already read by the caller."""
    from flow_sdk.builtin.readiness import authored_requirements  # noqa: PLC0415
    from flow_sdk.builtin.source_requirements import (  # noqa: PLC0415
        connection_of,
        requirements_of_dependencies,
        requirements_of_source,
    )
    from flow_sdk.schema.data_spec.requirement_spec import (  # noqa: PLC0415
        REQUIREMENT_CREDENTIAL,
        REQUIREMENT_VARIABLE,
    )

    needs = _Needs()

    def need(req: "RequirementSpec", root: RootRef) -> Optional[str]:
        """Fold one requirement into the plan; the variable name when nothing declares it."""
        if grant := connection_of(req):
            provider, scopes = grant
            connection = RequirementSpec(
                kind=REQUIREMENT_CONNECTION, name=provider.lower(), group=req.group,
                scopes=scopes, optional=req.optional,
            )
            needs.oauth.append((connection, root))
        elif req.kind == REQUIREMENT_CREDENTIAL:
            needs.add_pack(req.name, root, optional=req.optional, inline=req.inline)
        elif req.kind == REQUIREMENT_VARIABLE:
            return req.name
        elif req.kind == REQUIREMENT_TOOL:
            needs.tools[req.name] = _union([*needs.tools.get(req.name, []), root], _by_typeid)
        return None  # an API key is the credential's to provide; IAM is a deployment's grant

    needs.sources = await project_sources(project)
    derived = await asyncio.gather(*(requirements_of_source(s, project, known=known) for s in needs.sources))
    for source, reqs in zip(needs.sources, derived):
        root = _root(source, ROOT_SOURCE)
        unclaimed = [name for req in reqs if (name := need(req, root))]
        if unclaimed:
            needs.gaps.append(
                SetupRequirementSpec(
                    kind=REQUIREMENT_GAP,
                    name=root.name,
                    used_by=[root.name],
                    roots=[root],
                    note=f"needs {', '.join(unclaimed)}, and no credential declares it — add one with `setup` instructions",
                )
            )
    for agent in await project_agents(project):
        root = _root(agent, ROOT_AGENT)
        for req in await authored_requirements(agent, project):
            if name := need(req, root):
                needs.gaps.append(
                    SetupRequirementSpec(
                        kind=REQUIREMENT_GAP,
                        name=name,
                        used_by=[root.name],
                        roots=[root],
                        note=f"{root.name} needs {name}, and no credential declares it",
                    )
                )
    # What the project's own ``flow.json`` names without a location: a connection, a Credential, a tool.
    mount = str(getattr(project, "fs_storage_mount_path", "") or "")
    for entry, dep in (await asyncio.to_thread(_own_needs, mount)).items():
        root = RootRef(
            typeid=str(project.typeid), kind=ROOT_DEPENDENCY, name=entry, asset_ref=str(Path(mount) / "flow.json")
        )
        reqs = await requirements_of_dependencies([dep], project, used_by=[PROJECT], derived=False, known=known)
        for name in [name for req in reqs if (name := need(req, root))]:
            needs.gaps.append(
                SetupRequirementSpec(
                    kind=REQUIREMENT_GAP,
                    name=name,
                    used_by=[PROJECT],
                    roots=[root],
                    note=f"the project needs {name}, and no credential declares it",
                )
            )
    await _needs_of_plugins(project, needs, known[0] if known else None)
    return needs


async def _needs_of_plugins(project: "Project", needs: _Needs, pairs: Any) -> None:
    """The keys the project's plugin packages ask the person for."""
    from flow_sdk.builtin.credential_resolver import credentials_in_scope, declare  # noqa: PLC0415
    from flow_sdk.builtin.project_dependencies import missing_packages  # noqa: PLC0415
    from flow_sdk.plugins.package import packages_of  # noqa: PLC0415

    plugins = await asyncio.to_thread(packages_of, project)
    needs.unsure = await asyncio.to_thread(missing_packages, project)
    if not any(plugin.asks for _folder, plugin in plugins.values()):
        return
    declared = declare(pairs if pairs is not None else await credentials_in_scope(project))
    flow_json = str(Path(str(project.fs_storage_mount_path or "")) / "flow.json")
    for name, (_folder, plugin) in plugins.items():
        root = RootRef(typeid=str(project.typeid), kind=ROOT_DEPENDENCY, name=name, asset_ref=flow_json)
        for ask in plugin.asks:
            if ask.name in declared:
                pack = str(declared[ask.name].spec.name)
                needs.add_pack(pack, root)


def _own_needs(mount: str) -> dict[str, Any]:
    """The entries of the project's ``flow.json`` that name a need, not a folder to fetch (an id or a location)."""
    from flow_sdk.assets import flow_json  # noqa: PLC0415

    return {
        name: dep for name, dep in flow_json.read(Path(mount) if mount else None).declared().items() if not dep.located
    }


async def _tool_rows(project: "Project", needs: _Needs, skips: dict) -> list[SetupRequirementSpec]:
    """The command-line tools the roots declare, as this computer has them. One Flowpad ships no installer
    for is only a warning (optional): nothing here can tell whether it is already installed."""
    from flow_sdk.builtin.readiness import tool_op  # noqa: PLC0415
    from flow_sdk.schema.data_spec.returned_value_spec import ExitCode  # noqa: PLC0415

    out = []
    for name, roots in needs.tools.items():
        op = await tool_op(name)
        if op is None:
            out.append(
                SetupRequirementSpec(
                    kind=REQUIREMENT_TOOL,
                    name=name,
                    typeid=str(project.typeid),
                    satisfied=False,
                    required=False,
                    used_by=_names(roots),
                    roots=roots,
                    note=f"{name} is not available: Flowpad has no installer for it",
                )
            )
            continue
        present = (await op.check()).exit_code is ExitCode.OK
        out.append(
            SetupRequirementSpec(
                kind=REQUIREMENT_TOOL,
                name=name,
                title=op.label or name,
                typeid=str(project.typeid),
                satisfied=present,
                used_by=_names(roots),
                note="" if present else f"{name} is not installed on this computer",
                skipped=skips.get(f"{REQUIREMENT_TOOL}:{name}"),
                **skip_always_of(project, roots),
            )
        )
    return out


def _why(credential: "CredentialStatusRowSpec | Credential") -> dict[str, str]:
    """What the credential is needed for, as a requirement carries it — the same from a row and a template."""
    return {"needed_for": credential.needed_for, "justification": credential.justification}


def _setup_var(env_var: str, var: Any, *, login: str, present: bool = False) -> SetupVarSpec:
    """One value as the person is asked for it, from a declaration (``CredentialVarSpec``) or a status row's var."""
    return SetupVarSpec(
        env_var=env_var,
        label=var.label,
        hint=var.hint,
        help_url=var.help_url,
        placeholder=var.placeholder,
        pattern=var.pattern,
        secret=var.secret,
        file=var.kind is CredentialVarKind.FILE,
        present=present,
        required=var.required,
        kind=var.kind,
        login=login,
        provider=var.provider,
        scopes=list(var.scopes),
        group=var.group,
        way=var.way,
    )


def _names(roots: list[RootRef]) -> list[str]:
    """``used_by`` as it reads: each root's name — ``project`` for what the project declared itself (a credential
    it authored, an entry of its ``flow.json``)."""
    return _union(PROJECT if r.kind in (ROOT_CREDENTIAL, ROOT_DEPENDENCY) else r.name for r in roots)


def _from_row(row: "CredentialStatusRowSpec", roots: list[RootRef], project: "Project") -> SetupRequirementSpec:
    always = skip_always_of(project, roots)
    # Required when any value is MUST or ONE_OF, and then only those are asked (a ONE_OF group as one choice);
    # a credential of OPTIONAL values alone is listed as optional, with those.
    must = [v for v in row.vars if v.is_must or v.is_one_of]
    return SetupRequirementSpec(
        typeid=row.typeid or str(project.typeid),
        declared=bool(row.typeid),
        kind=REQUIREMENT_PACK,
        name=row.name,
        title=row.title,
        setup=row.setup,
        help_url=row.help_url,
        setup_timeout_seconds=row.setup_timeout_seconds,
        **_why(row),
        vars=[_setup_var(v.env_var, v, login=v.login, present=v.present) for v in (must or row.vars)],
        setup_choice=row.setup_choice,
        ways=dict(row.ways),
        signin=row.signin,
        origin=_origin(row, project),
        satisfied=row.state == "connected",
        used_by=_names(roots),
        required=bool(must),
        note="" if row.setup.strip() else "no setup instructions: AI Assist unavailable",
        skipped=row.setup_skipped,
        has_test=row.has_test,
        test_result=row.test_result,
        **always,
    )


def _origin(row: "CredentialStatusRowSpec", project: "Project") -> AskOriginSpec:
    """Where the credential ``row`` is declared: this project (its name), another project, or the user's own."""
    pid = str(row.project_id or "")
    if not pid:
        return AskOriginSpec(label="Your credentials")
    name = project.name if pid == str(project.id) else ""
    return AskOriginSpec(label=name or "Project", project_id=pid, credential=row.typeid)


def _refused(req: SetupRequirementSpec, roots: list[RootRef], refused: dict[str, str]) -> SetupRequirementSpec:
    """A value credential a root source's login was refused with: every value asked again, the presence check off
    (``rejected``) — else "Set up again" finds them present, asks nothing and retries the same refused values."""
    why = next((refused[r.typeid] for r in roots if r.typeid in refused), "")
    if not why:
        return req
    vars = [v.model_copy(update={"present": False}) for v in req.vars]
    return req.model_copy(update={"vars": vars, "satisfied": False, "rejected": why})


def _project_skip_key(req: SetupRequirementSpec) -> str:
    """Project-local skip marks. Keep existing keys for ungrouped rows. A provider-wide mark cannot
    tell us which named group was skipped, so never apply it to a named group."""
    if req.kind == REQUIREMENT_DEPENDENCY:
        return req.name
    if req.is_oauth and req.group:
        return f"connection:{req.connection_key}"
    return f"{REQUIREMENT_TOOL}:{req.name}" if req.kind == REQUIREMENT_TOOL else f"credential:{req.name}"


def _from_template(template: "Credential", roots: list[RootRef], project: "Project") -> SetupRequirementSpec:
    """A need no row of the project holds yet: the shipped template says how to ask for it; the roots are why."""
    required = {name for name, var in (template.vars or {}).items() if var.is_must or var.is_one_of}
    setup = str(getattr(template, "setup", "") or "")
    return SetupRequirementSpec(
        typeid=str(template.typeid),
        required=bool(required),
        kind=REQUIREMENT_PACK,
        name=str(template.name),
        title=template.title or str(template.name),
        setup=setup,
        setup_timeout_seconds=getattr(template, "setup_timeout_seconds", None),
        help_url=template.help_url or "",
        declared=False,
        **_why(template),
        satisfied=False,
        used_by=_names(roots),
        vars=[
            _setup_var(name, var, login=var.login_command)
            for name, var in (template.vars or {}).items()
            if name in required
        ],
        ways=dict(getattr(template, "ways", None) or {}),
        origin=AskOriginSpec(label="Flowpad"),
        note="" if setup.strip() else "no setup instructions: AI Assist unavailable",
        **skip_always_of(project, roots),
    )


async def _connections(
    project: "Project", wanted: list[tuple[RequirementSpec, RootRef]], skips: dict
) -> list[SetupRequirementSpec]:
    """Check each group's required grant and any optional extras separately, using one read of all grants."""
    from flow_sdk.builtin.credential_service import _provider_title  # noqa: PLC0415
    from flow_sdk.builtin.credential_status import _grant_key, grant_states  # noqa: PLC0415
    from flow_sdk.builtin.readiness import merge  # noqa: PLC0415
    from flow_sdk.core.oauth.provider_registry import get_local_provider  # noqa: PLC0415

    if not wanted:
        return []
    roots: dict[tuple, list[RootRef]] = {}
    for conn, root in wanted:
        roots.setdefault((conn.key, conn.optional), []).append(root)
    connections = merge([conn for conn, _ in wanted])
    grants = await grant_states([_grant_key(c.name, c.scopes, c.group) for c in connections])
    out = []
    for conn in sorted(connections, key=lambda c: (c.name, c.group, c.optional)):
        provider = conn.name
        users = _union(roots[conn.key, conn.optional], _by_typeid)
        title = await _provider_title(provider)
        state, missing = grants.get(_grant_key(provider, conn.scopes, conn.group), ("missing", []))
        note = {
            "needs_reauth": f"Your {title} sign-in expired — connect again",
            "partial": grant_gap(missing, title),
        }
        req = SetupRequirementSpec(
            kind=REQUIREMENT_PACK,
            credential_kind="oauth",
            name=provider,
            requirement=conn,
            declared=False,
            required=not conn.optional,
            title=title,
            help_url=getattr(get_local_provider(provider), "manage_url", "") or "",
            typeid=str(project.typeid),
            satisfied=state == "connected",
            used_by=_names(users),
            note=note.get(state, ""),
            **skip_always_of(project, users),
        )
        out.append(req.model_copy(update={"skipped": skips.get(_project_skip_key(req))}))
    return out


def is_derived(row: Any) -> bool:
    """A credential a root installed (``derived``), not one the project declared itself. Only the marker says so:
    a row without it is the project's own, and setup never deletes it."""
    return bool(getattr(row, "derived", False))


def _undeclared_for_agents(
    name: str, roots: list[RootRef], rows: dict[str, "CredentialStatusRowSpec"]
) -> Optional[SetupRequirementSpec]:
    """An agent requires credential ``name`` (``REQUIREMENT_CREDENTIAL``) and the project does not declare it:
    an issue — its deployments get only what the project declares. A row in the user's own scope does not count.
    None when declared, or when nothing declares it at all (that gap is said once, by the caller)."""
    agents = [root for root in roots if root.kind == ROOT_AGENT]
    row = rows.get(name)
    if not agents or row is None or row.scope == "project":
        return None
    return SetupRequirementSpec(
        kind=REQUIREMENT_GAP,
        name=name,
        used_by=_names(agents),
        roots=agents,
        note=f"{', '.join(_names(agents))} requires {name}; this project does not declare it, "
        "so its machines start without it",
    )


async def _collect(project: "Project", deployment_id: str = "") -> tuple[list[SetupRequirementSpec], _Needs]:
    from flow_sdk.builtin import credential_service  # noqa: PLC0415
    from flow_sdk.builtin.credential_resolver import credentials_in_scope  # noqa: PLC0415
    from flow_sdk.builtin.credential_status import credentials_status  # noqa: PLC0415

    pairs, shipped = await asyncio.gather(credentials_in_scope(project), credential_service.shipped_templates())
    needs = await _needs_of_roots(project, known=(pairs, shipped))
    inline = [pack.inline for pack in needs.packs.values() if pack.inline]
    status = await credentials_status(project, deployment_id, pairs=pairs, inline=inline)
    rows: dict[str, "CredentialStatusRowSpec"] = {}
    for row in status.credentials:  # user first, then project: the project's own wins
        rows[row.name] = row
        # A project-authored credential is a root. A derived credential depends on its roots.
        if row.scope == "project" and not is_derived(row):
            own = RootRef(typeid=row.typeid, kind=ROOT_CREDENTIAL, name=row.name, asset_ref=row.asset_ref)
            needs.add_pack(row.name, own)

    templates = {str(t.name): t for t in shipped}
    skips = getattr(project, "setup_skipped", None) or {}
    out = await _connections(project, needs.oauth, skips)
    # A source whose provider refused its login: the values it read with are wrong, not merely present.
    refused = {
        str(s.typeid): str(s.error_detail or "the login was refused")
        for s in needs.sources
        if getattr(s, "error_code", None) == ACCESS_DENIED
    }
    for name, pack in needs.packs.items():
        roots = pack.roots
        if not pack.optional and (gap := _undeclared_for_agents(name, roots, rows)):
            out.append(gap)
        if name in rows:
            req = _refused(_from_row(rows[name], roots, project), roots, refused)
        elif name in templates:
            req = _from_template(templates[name], roots, project)
        else:
            req = SetupRequirementSpec(
                kind=REQUIREMENT_GAP,
                name=name,
                used_by=_names(roots),
                roots=roots,
                note=f"names the credential {name!r}, which is neither declared nor shipped as a template",
            )
        if pack.optional or not req.declared:
            req = req.model_copy(update={
                "required": req.required and not pack.optional,
                "skipped": req.skipped if req.declared else skips.get(_project_skip_key(req)),
            })
        out.append(req)
    # Connections before typed values, as before: a grant is one click, and a source needs it to verify at all.
    out.sort(key=lambda req: not req.is_oauth)
    # Required dependencies not on this machine come first: nothing in them runs until they are.
    # A dependency has no row of its own here (flow.json declares it), so the project carries its skip mark.
    from flow_sdk.builtin import project_dependencies  # noqa: PLC0415

    mount = str(getattr(project, "fs_storage_mount_path", "") or "")
    dependencies = []
    for dep in await project.dependencies():
        needs.updates += dep.behind > 0
        if dep.state not in _DEPENDENCY_STATE:
            continue
        key = project_dependencies.requirement_key(dep)
        # Declared in this project's flow.json — unless it came in through another dependency (``via``).
        root = RootRef(
            typeid=str(project.typeid),
            kind=ROOT_DEPENDENCY,
            name=key,
            asset_ref=str(Path(mount) / "flow.json") if mount and dep.via is None else "",
        )
        dependencies.append(
            SetupRequirementSpec(
                kind=REQUIREMENT_DEPENDENCY,
                name=key,
                title=dep.label or dep.source,
                typeid=str(project.typeid),
                satisfied=False,
                used_by=[PROJECT],
                required=dep.required,
                note=_said("Package", key, dep.reason, _DEPENDENCY_STATE[dep.state]),
                skipped=skips.get(key),
                **skip_always_of(project, [root]),
            )
        )
    # Checked on THIS computer, so a deployment's list has none: its machine installs its own.
    tools = [] if deployment_id else await _tool_rows(project, needs, skips)
    return dependencies + tools + _name_clashes(out, pairs) + needs.gaps, needs


def _name_clashes(reqs: list[SetupRequirementSpec], pairs: Any) -> list[SetupRequirementSpec]:
    """Two DIFFERENT Credentials (yours and the project's) declaring one variable name: the project's silently wins
    when a value is read, so setup says it on each, and asks for another name (saving refuses it within one scope)."""
    owners: dict[str, set[str]] = {}
    for spec, _scope in pairs:
        for var in spec.stored_var_names():
            owners.setdefault(var, set()).add(spec.name)
    out = []
    for req in reqs:
        others = sorted({o for v in req.vars for o in owners.get(v.env_var, ()) if o != req.name})
        if req.kind == REQUIREMENT_PACK and others:
            said = f"shares a variable name with {', '.join(others)}: give one of them another name"
            req = req.model_copy(update={"note": f"{req.note}; {said}" if req.note else said})
        out.append(req)
    return out


async def collect_requirements(project: "Project", deployment_id: str = "") -> list[SetupRequirementSpec]:
    """Everything ``project`` needs a person (or an agent) to provide, in the order to do it:
    connections first, then credentials, then what cannot be set up here. Read-only: nothing is declared.

    A need comes from a ROOT — an installed data source, agent, dependency, or a credential the project
    authored itself — and is derived again on every read, so it never outlives its root. A credential row a
    root installed (``derived``) is a need only while a root still needs it."""
    return (await _collect(project, deployment_id))[0]


# ── 2. compile ────────────────────────────────────────────────────────────────


def _flow(*args: str, platform: str) -> str:
    """This interpreter's ``flow`` — the checks must reach the same install and instance the CLI runs in."""
    return flow_command(*args, platform=platform)


def _cli(*args: str) -> dict[str, dict[str, str]]:
    return {"commands": {p: _flow(*args, platform=p) for p in ("darwin", "linux", "win32")}}


def _ask_prompt(req: SetupRequirementSpec, var: SetupVarSpec) -> str:
    """The question: the value's label (named for its credential unless it already says it) on the first line, then its hint and its OWN help link.
    The credential's help page is not this value's — glued under an address it sent the person to the
    app-password page. Why the credential is needed rides as the question's detail (``needed_for``)."""
    name, label = req.title or req.name, var.label or var.env_var
    lines = [label if name.lower() in label.lower() else f"{name}: {label}"]
    lines += [text for text in (var.hint, var.help_url) if text]
    return "\n".join(lines)


def _var_choice(var: SetupVarSpec) -> dict[str, Any]:
    return {
        "value": var.env_var,
        "label": var.label or var.env_var,
        "hint": var.hint,
        "help_url": var.help_url,
        "placeholder": var.placeholder,
        "secret": var.secret,
        "file": var.file,
        "command": var.login,
        "provider": var.provider,
        "scopes": list(var.scopes),
        "group": var.group,
    }


def _way_choice(way: str, members: list[SetupVarSpec], offer: Optional[CredentialWaySpec] = None) -> dict[str, Any]:
    """One way of a ONE_OF group as a choice: a single variable is the choice itself; several are one choice
    named by the way (offered as the credential's ``ways`` says), with a field each (answered together)."""
    if len(members) == 1:
        return _var_choice(members[0])
    label = (offer.label if offer else "") or way.replace("_", " ").capitalize()
    hint = offer.hint if offer else ""
    return {
        "value": way,
        "label": label,
        "hint": hint,
        "secret": any(v.secret for v in members),
        "fields": [_var_choice(v) for v in members],
    }


def _offered_ways(req: SetupRequirementSpec) -> dict[str, list[SetupVarSpec]]:
    """The ONE_OF ways still to choose from, each with its values. A sign-in with no command for this OS is not
    a way here."""
    one_of = {v.env_var: v for v in req.missing if v.is_one_of}
    return {
        way: [one_of[m] for m in members]
        for way, members in ways(one_of).items()
        if all(v.login or v.kind is not CredentialVarKind.CLI for v in (one_of[m] for m in members))
    }


async def sign_in_question(name: str, project: Optional["Project"], *, refused: str = "") -> SignInQuestionSpec:
    """The question setup asks for credential ``name``, for a screen that asks it before anything needs it.
    ``refused``: why what it holds does not do — it is then asked once more."""
    from flow_sdk.builtin.credential_resolver import credentials_in_scope  # noqa: PLC0415
    from flow_sdk.builtin.credential_service import template_named  # noqa: PLC0415
    from flow_sdk.builtin.credential_status import credentials_status  # noqa: PLC0415

    pairs = [(spec, scope) for spec, scope in await credentials_in_scope(project) if spec.name == name]
    if pairs:  # user first, then project: the project's own wins
        req = _from_row((await credentials_status(project, pairs=pairs)).credentials[-1], [], project)
    elif template := await template_named(name):
        req = _from_template(template, [], project)
    else:
        return SignInQuestionSpec()
    if refused:
        req = req.model_copy(update={"vars": [v.model_copy(update={"present": False}) for v in req.vars]})
    offered = _offered_ways(req) or ({name: req.missing} if req.missing else {})
    typed = any(not (v.login or v.provider) for members in offered.values() for v in members)
    return SignInQuestionSpec(
        ways=[AskChoiceSpec.model_validate(_way_choice(way, vars, req.ways.get(way))) for way, vars in offered.items()],
        guide=req.setup if typed else "",
        refused=refused,
    )


async def source_sign_in(provider: str, offer: str, owner: Any = None, answer: str = "") -> SignInQuestionSpec:
    """What a person still gives for the sign-in of a source being made from *provider*'s choice *offer* — the
    credential of the project it will read from. One the provider refuses is asked again, with why."""
    from flow_sdk.builtin.credential_service import set_credential_by_name  # noqa: PLC0415
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415
    from flow_sdk.builtin.source_requirements import driver_of  # noqa: PLC0415
    from flow_sdk.ingest.credentials import credentials_project  # noqa: PLC0415
    from flow_sdk.sources.errors import AccessDenied, SourceError  # noqa: PLC0415
    from flow_sdk.sources.protocols import Identified  # noqa: PLC0415

    driver = await driver_of(provider)
    draft = DataSource._draft_of(driver, offer, owner) if driver is not None else None
    name = getattr(draft._auth(), "credential", None) if draft is not None else None
    if not name or not isinstance(name, str):
        return SignInQuestionSpec()
    project = await credentials_project(draft)
    if given := [pair for line in answer.splitlines() if (pair := one_of_answer(line))[0]]:
        await set_credential_by_name(
            name,
            {var: value for var, value in given if value is not None},
            project_id=str(project.id) if project is not None else None,
            choice=next((var for var, value in given if value is None), ""),
        )
    question = await sign_in_question(name, project)
    if question.ways or not issubclass(driver.cls, Identified):
        return question
    try:
        async with await driver.open(draft) as source:
            await source.whoami()
    except AccessDenied as exc:
        return await sign_in_question(name, project, refused=exc.message)
    except SourceError:
        pass  # not reachable now says nothing about the sign-in: the form says it where a list is read
    return question


async def tool_specs(names: Iterable[str]) -> dict[str, ComputeOpSpec]:
    """The shipped install op of each tool in ``names``, by tool name — what ``compile_setup`` runs for it.
    Taken from ``tool_op`` alone: an op of the same name in a project is never one."""
    from flow_sdk.builtin.readiness import tool_op  # noqa: PLC0415

    ops = {name: await tool_op(name) for name in names}
    return {name: spec for name, op in ops.items() if op is not None and (spec := op.spec()) is not None}


def compile_setup(
    project_id: str,
    requirements: list[SetupRequirementSpec],
    *,
    ai: bool = True,
    deployment_id: str = "",
    connect_here: bool = True,
    vaults: tuple[str, ...] = (),
    tools: Optional[dict[str, ComputeOpSpec]] = None,
) -> tuple[WizardSpec, dict[str, ComputeOpSpec]]:
    """The wizard for ``requirements``, and the ops it calls by name. Every step continues on failure:
    one credential nobody can provide must not stop the next one. ``deployment_id``: store and check
    each value where that deployment keeps it (default: this computer). ``connect_here=False``: a
    connection step only CHECKS — the screen that started the run signs the person in itself (its own
    Connect button, in their browser), so the run never opens a second one on the backend's machine.
    ``vaults``: the project vaults the credential's variables point into — its values are FETCHED from them
    first (``flow secrets fetch``), and a question is asked only for what they could not give (this computer
    only). A fetch a vault refuses ends with code ``denied``: the screen offers Request access.
    ``tools``: each tool requirement's op (:func:`tool_specs`)."""
    target = ("--deployment", deployment_id) if deployment_id else ()
    where = f"deployment {deployment_id}" if deployment_id else "development"
    ops: dict[str, ComputeOpSpec] = {}
    steps: list[dict[str, Any]] = []

    def add(op: dict[str, Any], **step: Any) -> None:
        spec = ComputeOpSpec.model_validate(op)
        ops[spec.name] = spec
        steps.append({"id": spec.name, "ref": spec.name, "label": spec.label, "on_fail": "continue", **step})

    for req in requirements:
        if req.kind == REQUIREMENT_DEPENDENCY:
            add(
                {
                    "name": f"dependency-{req.name}",
                    "label": f"Fetch {req.name}",
                    "description": f"{req.name} ({req.title}) is on this machine and in the project's context.",
                    "subkind": "cli",
                    "exe_data": _cli("dep", "sync", "--project", project_id),
                    "completion_check": _cli("dep", "check", req.name, "--project", project_id),
                }
            )
        elif req.kind == REQUIREMENT_TOOL:
            if op := (tools or {}).get(req.name):
                if not ai:  # no agent rung: the person said no AI
                    op = op.model_copy(update={"attempts": [r for r in op.attempts if r.subkind != OpSubkind.AGENT]})
                add(op)
        elif req.is_oauth:
            provider = req.provider or req.name
            scopes = [arg for s in req.scopes for arg in ("--scope", s)]
            group = ["--group", req.group] if req.group else []
            # The scopes ride along: a sign-in that cannot do what its requesters need is not set up yet.
            checked_here = {"requirement_step": f"connection:{provider}:{req.group}:{','.join(req.scopes)}"}
            add(
                {
                    "name": req.connect_step,
                    "label": f"Connect {req.title or provider}",
                    "description": f"{provider} is connected and its grant covers what {', '.join(req.used_by)} need.",
                    "subkind": "cli",
                    # Checked here, in this backend, when a screen signs the person in: no CLI start, and its answer
                    # is a sentence ("Needs GitHub sign-in"), not the CLI's log.
                    "exe_data": _cli("connections", "connect", provider, *group, *scopes)
                    if connect_here
                    else checked_here,
                    "completion_check": _cli("connections", "test", provider, *group, *scopes)
                    if connect_here
                    else checked_here,
                }
            )
        elif req.kind == REQUIREMENT_PACK:
            # AI Assist on each question: the provisioner follows the credential's own setup.md and
            # answers the question — the person's other way to give the value, not a step of its own.
            assist = AI_AGENT if ai and req.setup.strip() else ""
            check = _cli("credentials", "check", req.name, "--project", project_id, *target)
            # A personal source already checked its own account and grant. A general presence check can
            # see a different account or skip the question for a value the driver just refused.
            asked = check if project_id and not req.rejected else None
            # The ONE_OF ways, asked FIRST as one choice; a way of several values is one choice with a field each.
            if vaults and not deployment_id and any(v.kind is not CredentialVarKind.CLI for v in req.missing):
                # The team's copy first: a full fetch satisfies the check, so every question below skips.
                add(
                    {
                        "name": f"fetch-{req.name}",
                        "label": f"{req.title or req.name}: fetch from {', '.join(vaults)}",
                        "description": f"{req.name}'s values are fetched from vault {', '.join(vaults)} into {where}.",
                        "subkind": "cli",
                        "exe_data": _cli("secrets", "fetch", req.name, "--project", project_id),
                        "completion_check": check,
                    }
                )
            offered = _offered_ways(req)
            if offered:
                # One question for the whole group: the person picks ONE way. A value way is answered
                # ``<VAR>=<value>`` (newline-joined, one line per field of a several-value way) and stored by
                # the next step; a sign-in way (cli) is done in a terminal, and the question closes by itself
                # once the credential's check holds; an oauth way is the screen's own Sign in (its provider and
                # scopes ride the choice), answered ``<VAR>`` once granted — the store step records the way
                # picked on the credential's row (``setup_choice``).
                add(
                    {
                        "name": f"ask-{req.name}-one-of",
                        "label": f"{req.title or req.name}: choose one way",
                        "subkind": "ask",
                        "output_spec_kind": "string",
                        "exe_data": {
                            "prompt": f"How should Flowpad sign in to {req.title or req.name}?",
                            "detail": req.needed_for,
                            "secret": True,
                            "auto_continue": any(v.login for vs in offered.values() for v in vs),
                            "choices": [
                                _way_choice(way, members, req.ways.get(way)) for way, members in offered.items()
                            ],
                            "origin": req.origin,
                        },
                        "setup": req.setup,
                        "setup_timeout_seconds": req.setup_timeout_seconds,
                        "completion_check": asked,
                    },
                    bind=input_name(req.name, ONE_OF_INPUT),
                )
            for var in req.missing:
                if var.is_one_of:
                    continue
                add(
                    {
                        "name": f"ask-{req.name}-{var.env_var}",
                        "label": f"{req.title or req.name}: {var.label or var.env_var}",
                        "subkind": "ask",
                        "output_spec_kind": "string",
                        "exe_data": {
                            "prompt": _ask_prompt(req, var),
                            "detail": req.needed_for,
                            "secret": var.secret,
                            "file": var.file,
                            "assist_agent": assist,
                        },
                        # The credential's own guide rides the question: the person sees how to obtain the
                        # value where they are asked for it.
                        "setup": req.setup,
                        "setup_timeout_seconds": req.setup_timeout_seconds,
                        # The goal's own check: a re-run (resume) asks nobody once the values are stored.
                        "completion_check": asked,
                    },
                    bind=input_name(req.name, var.env_var),
                )
            add(
                {
                    "name": f"store-{req.name}",
                    "label": f"Store {req.title or req.name}",
                    "description": f"{req.name} has every value it needs in {where}.",
                    "subkind": "cli",
                    "exe_data": _cli("credentials", "set", req.name, "--project", project_id, *target, "--from-inputs"),
                    "completion_check": asked,
                }
            )
    wizard = WizardSpec.model_validate(
        {
            "name": "project-setup",
            "description": "Set up this project's connections and credentials.",
            "icon": "KeyRound",
            "steps": steps,
        }
    )
    return wizard, ops


async def install_tools(names: list[str], *, root: str) -> dict[str, str]:
    """Install the tools ``names`` without asking anyone, where that was approved already: a machine the hub made
    (the deploy was its owner's approval), or a person's own machine whose owner pressed "Install it there" in the
    deploy dialog (:func:`prepare_tools`). The setup's own steps, walked as one node ``root``. A tool already
    there is left by its op's check. Returns why, for each tool that is still missing."""
    from flow_sdk.core.setup import SetupNode, execute_setup  # noqa: PLC0415

    specs = await tool_specs(names)
    problems = {n: f"{n} is not available: Flowpad has no installer for it" for n in names if n not in specs}
    if not specs:
        return problems
    wizard, ops = compile_setup("", [SetupRequirementSpec(kind=REQUIREMENT_TOOL, name=n) for n in specs], tools=specs)
    node = SetupNode(id=root, label="Tools", run=wizard)

    async def resolve_node(node_id: str) -> Optional[SetupNode]:
        return node if node_id == root else None

    async def resolve_op(name: str) -> Optional[Resolved]:
        return Resolved(ops[name], True) if name in ops else None

    result = await execute_setup(root, resolve_node=resolve_node, resolve_op=resolve_op, approved=True)
    answers = (result.root.run.steps if result.root is not None and result.root.run is not None else None) or {}
    for name, spec in specs.items():
        answer = answers.get(spec.name)
        if answer is None or not answer.ok:
            problems[name] = f"{name} could not be installed: {answer.detail if answer else result.detail}"
    return problems


async def prepare_tools(
    agent: "Agent", deployment_id: str, *, owner_approved: bool = False, worker_type: str = ""
) -> dict[str, str]:
    """Before deployment ``deployment_id`` answers on THIS machine, install what it needs where that was approved:
    on a machine the hub made for it, the declared tools; with ``owner_approved`` (a person's own machine whose owner
    pressed "Install it there"), what :func:`installable_missing` names for ``worker_type``; on any other, nothing.
    What is still missing is written on the deployment (``tool_problems``); what this run could not install (or, on
    no approval, what is missing) is returned."""
    from flow_sdk.builtin import readiness  # noqa: PLC0415
    from flow_sdk.builtin.deployment import HUB_MADE_PROVIDERS, Deployment  # noqa: PLC0415

    row = None if owner_approved else await Deployment.get_by_id(deployment_id)
    if owner_approved:
        names = await readiness.installable_missing(agent, worker_type)
    elif row is not None and row.machine_provider in HUB_MADE_PROVIDERS:
        names = readiness.declared_tools(agent)
    else:
        names = None
    if names is None:
        problems = {name: readiness.tool_fix(name, op) for name, op in await readiness.missing_tools(agent)}
    else:
        try:
            problems = await install_tools(names, root=f"deployment-{deployment_id}") if names else {}
        except Exception as exc:  # noqa: BLE001 -- the agent still answers; the owner is told
            logger.exception("installing %s failed", ", ".join(names))
            problems = {name: f"{name} could not be installed: {exc}" for name in names}
    if problems:
        logger.warning("deployment %s: %s", deployment_id, "; ".join(problems.values()))
    # A declared tool nothing here installs is still missing after an owner's install, though it was not asked for.
    missing = await readiness.missing_tools(agent) if owner_approved else []
    unsolved = {n: readiness.tool_fix(n, op) for n, op in missing if op is None}
    await readiness.record_tool_problems(deployment_id, {**unsolved, **problems})
    return problems


# ── 3. readiness, and the setup run the app starts ────────────────────────────

#: The runs this backend started, by project — one at a time per project (the slot says so too).
_RUNS: dict[tuple[str, str], "asyncio.Task"] = {}
#: Each run's live handle (``core/setup/walk.SetupControl``): a skip reaches the node the run is on.
_CONTROLS: dict[tuple[str, str], Any] = {}


def run_going(project_id: str, root: str) -> bool:
    """A run of ``root`` this backend started is still going."""
    task = _RUNS.get((project_id, root))
    return task is not None and not task.done()


def start_run(project_id: str, root: str, work: Callable[[], Awaitable[Any]], *on_done: Callable[[Any], Any]) -> bool:
    """Start ``work`` in the background as the run of ``root`` — the one registry a Set up is in, so a second ask
    joins it; ``on_done`` run when it ends. ``False``: one is going already, and ``work`` is not started. This registry and the run's setup lock
    (``core/setup/execute``) both die with the backend: after a restart nothing is going, so the next ask starts a new
    run. An own-machine install cut short by a restart never tells the hub it ended; the hub's row stays
    "installing" until the owner presses Install again."""
    if run_going(project_id, root):
        return False
    # Detached: the run takes minutes and may ask the person questions; a plain task
    # (and a plain done-callback) would hold the request that started it for all of it.
    task = create_detached_task(work(), name=f"project-setup:{project_id}:{root}")
    for callback in (_log_failure, *on_done):
        add_detached_done_callback(task, callback)
    _RUNS[(project_id, root)] = task
    return True


def unsatisfied(req: SetupRequirementSpec) -> bool:
    """Not set up yet, whether or not anyone must: what ``to_do`` asks, without the required/skipped filter."""
    if req.is_oauth:
        return req.satisfied is False
    if req.kind == REQUIREMENT_PACK:
        return bool(req.missing)
    if req.kind in (
        REQUIREMENT_DEPENDENCY,
        REQUIREMENT_SOURCE,
        REQUIREMENT_WEBAPP,
        REQUIREMENT_AUTOMATION,
        REQUIREMENT_TOOL,
    ):
        return req.satisfied is False
    return False


def to_do(req: SetupRequirementSpec) -> bool:
    """Still needs someone: a REQUIRED requirement nobody skipped, not set up yet.

    Skipped and optional requirements never count; they are listed beside (``ProjectReadinessSpec``).

    A pack is judged by its MUST values alone — ``satisfied`` (the credential's state) also waits on
    OPTIONAL ones when it has no MUST. A connection only its check can confirm (``None``) is left to
    the wizard's own check; a gap is nobody's to run."""
    return req.required and req.skipped is None and unsatisfied(req)


async def readiness_of(
    project: "Project", deployment_id: str = "", *, include_ready: bool = False
) -> ProjectReadinessSpec:
    """What the footer warning reads: ready, or what is left and what nobody can set up here.

    ``include_ready`` (the Project setup page) also lists what is set up (``set_up``) and names each step's
    tree node (``node``, the ``root`` that runs it alone) — work the footer's poll does not pay for."""
    requirements, needs = await _collect(project, deployment_id)
    if not deployment_id:  # what runs HERE: a source in setup, a web app that does not answer (and, asked, what does)
        running, automations = await asyncio.gather(
            _running_here(project, needs.sources, include_ready=include_ready),
            _automations_here(project, include_ready=include_ready),
        )
        requirements += _beyond_credentials(running, requirements) + automations
    if include_ready:
        from flow_sdk.core.setup.derive import requirement_node_id  # noqa: PLC0415 — derive imports this module

        # A gap and an automation have no tree node: nobody can run a gap, and an automation is a choice.
        requirements = [
            r
            if r.kind in (REQUIREMENT_GAP, REQUIREMENT_AUTOMATION)
            else r.model_copy(update={"node": requirement_node_id(r)})
            for r in requirements
        ]
    left = [r for r in requirements if to_do(r)]
    return ProjectReadinessSpec(
        project_id=str(project.id),
        ready=not left,
        to_do=left,
        updates=needs.updates,
        optional=[r for r in requirements if not r.required and r.skipped is None and unsatisfied(r)],
        skipped=[r for r in requirements if r.skipped is not None and r.kind != REQUIREMENT_GAP],
        gaps=[r for r in requirements if r.kind == REQUIREMENT_GAP],
        set_up=[
            r
            for r in requirements
            if r.skipped is None and r.kind != REQUIREMENT_GAP and r.satisfied and not unsatisfied(r)
        ]
        if include_ready
        else [],
    )


def _beyond_credentials(
    running: list[SetupRequirementSpec], listed: list[SetupRequirementSpec]
) -> list[SetupRequirementSpec]:
    """One row per need: a source still in setup because a credential (or connection) it uses is not set up is
    that credential's row ("Used by: <source>"), not a second row of its own. A source shows only when it owes
    something beyond what is listed."""
    owed_by = {root.typeid for req in listed if req.kind == REQUIREMENT_PACK and unsatisfied(req) for root in req.roots}
    return [r for r in running if not (r.kind == REQUIREMENT_SOURCE and r.typeid in owed_by)]


async def _running_here(
    project: "Project", sources: Optional[list] = None, *, include_ready: bool = False
) -> list[SetupRequirementSpec]:
    """What values cannot show: each source still in setup, each web app whose server does not answer.
    ``include_ready`` adds the ones that are fine too (``satisfied=True``) — the setup page lists them as Ready.

    Both are read, never probed hard — the row's status, one loopback request per app — so the
    "Setup required" button stays as cheap as the credential check it sits beside."""
    from flow_sdk.builtin.data_source import SourceStatus  # noqa: PLC0415
    from flow_sdk.builtin.faas.micro_app import WebApp  # noqa: PLC0415

    out = [
        SetupRequirementSpec(
            kind=REQUIREMENT_SOURCE,
            name=str(source.name or source.provider),
            satisfied=source.status != SourceStatus.SETUP.value,
            typeid=str(source.typeid),
            used_by=[PROJECT],
            note=_said("Data source", str(source.name or source.provider), source.setup_detail, "is not set up yet")
            if source.status == SourceStatus.SETUP.value
            else "",
            skipped=source.setup_skipped,
            **skip_always_of(project, [_root(source, ROOT_SOURCE)]),
        )
        for source in (sources if sources is not None else await project_sources(project))
        if include_ready or source.status == SourceStatus.SETUP.value
    ]
    from flow_sdk.core.webapp import readiness, record  # noqa: PLC0415

    apps = await WebApp.with_folder(str(project.id))
    # The app's record says whether it is up here (``core/webapp/readiness.quick``: its pids and health, no
    # process table) — the one rule, as cheap as the credential check beside it.
    records = [record.read(str(app.id), str(project.id)) for app in apps]
    answers = list(await asyncio.gather(*(readiness.quick(app, rec) for app, rec in zip(apps, records))))
    # Not up by its record (never brought up here, or its server died): one full check each, side by side, and an
    # app found up — started by hand, or before this backend — is adopted into its record, so the next poll is the
    # cheap one again.
    unsure = [i for i, ok in enumerate(answers) if not ok]
    verdicts = await asyncio.gather(*(readiness.ready(apps[i]) for i in unsure))
    for i, verdict in zip(unsure, verdicts):
        app = apps[i]
        if not verdict.ok:
            records[i] = records[i].model_copy(update={"detail": verdict.detail or records[i].detail})
            continue
        from flow_sdk.builtin.webapp_setup import _record_up  # noqa: PLC0415

        try:
            await _record_up(str(app.id), app, str(project.id), verdict)
        except Exception as exc:  # noqa: BLE001 — adopting is a convenience; the verdict stands
            logger.debug("adopting %s into its record failed: %s", app.name, exc)
        records[i], answers[i] = record.read(str(app.id)), True
    out += [
        SetupRequirementSpec(
            kind=REQUIREMENT_WEBAPP,
            name=str(app.name),
            satisfied=bool(ok),
            used_by=[PROJECT],
            note=_said("Web app", str(app.name), rec.detail, "is not running") if not ok else "up",
            typeid=str(app.typeid),
            skipped=app.setup_skipped,
            **skip_always_of(project, [_root(app, ROOT_WEBAPP)]),
        )
        for app, rec, ok in zip(apps, records, answers)
        if include_ready or not ok
    ]
    return out


async def _automations_here(project: "Project", *, include_ready: bool = False) -> list[SetupRequirementSpec]:
    """The automations the project RECOMMENDS, as setup rows to decide with Enable / Disable (``decide_automation``):
    one row per package (the agent or wizard whose folder holds them; on or off together), and one row per rule
    that has no parent. A row is left while any of its rules is undecided here (``Trigger.decided``);
    ``include_ready`` lists the decided ones as set up too. Flowpad's own, rules made here (no file) and ones the
    project does not recommend are never rows."""
    from flow_sdk.builtin.trigger import Trigger  # noqa: PLC0415

    rules = [
        rule
        for rule in await Trigger.get_all({"match": {"project_id": str(project.id)}})
        if rule.asset_ref and rule.recommended and not rule.is_builtin
    ]
    by_parent: dict[str, list] = {}
    for rule in rules:
        by_parent.setdefault(str(rule.parent_type_id or ""), []).append(rule)
    rows = [_automation_row(rule) for rule in by_parent.pop("", [])]
    rows += await asyncio.gather(*(_automation_group_row(p, group) for p, group in by_parent.items()))
    return [row for row in rows if include_ready or not row.satisfied]


def _decided_note(decided: bool, enabled: bool) -> str:
    """An automation row's line: the choice made on this computer, nothing while it is still open."""
    if not decided:
        return ""
    return "On for this computer" if enabled else "Off for this computer"


def _automation_row(rule: Any) -> SetupRequirementSpec:
    return SetupRequirementSpec(
        kind=REQUIREMENT_AUTOMATION,
        name=str(rule.name),
        title=str(rule.name),
        typeid=str(rule.typeid),
        used_by=[PROJECT],
        satisfied=bool(rule.decided),
        needed_for=str(rule.description or ""),
        note=_decided_note(rule.decided, rule.enabled),
    )


async def _automation_group_row(parent_typeid: str, rules: list) -> SetupRequirementSpec:
    """One setup step for a package (a parent's automations): its name and description; on/off together."""
    from flow_sdk.builtin.trigger import Trigger  # noqa: PLC0415

    parent = await Trigger.get_by_typeid(parent_typeid)
    decided = all(rule.decided for rule in rules)
    note = _decided_note(decided, all(rule.enabled for rule in rules))
    name = str(getattr(parent, "name", "") or parent_typeid)
    return SetupRequirementSpec(
        kind=REQUIREMENT_AUTOMATION,
        name=name,
        title=name,
        typeid=parent_typeid,
        used_by=[PROJECT],
        satisfied=decided,
        note=note,
        needed_for=str(getattr(parent, "description", "") or ""),
    )


async def decide_automation(project: "Project", typeid: str, on: bool) -> None:
    """Turn the project's automations on or off HERE — the setup window's Enable / Disable. ``typeid`` is one
    rule with no package, or a package (its parent): every rule of it, together."""
    from flow_sdk.builtin.trigger import Trigger, set_package_on, set_trigger_on  # noqa: PLC0415

    rule = await Trigger.get_by_typeid(typeid)
    if isinstance(rule, Trigger):
        if str(rule.project_id or "") != str(project.id):
            raise SkipRefused("That automation is not part of this project.")
        await set_trigger_on(rule, on)
    elif not await set_package_on(typeid, on, project_id=str(project.id)):
        raise SkipRefused("That automation is not part of this project.")


def setup_run_address(project_id: str, root: str = "") -> str:
    """The run's activity address — what its questions carry (``Question.run``) and a screen claims."""
    from flow_sdk.core.setup import setup_activity_path  # noqa: PLC0415

    return setup_activity_path(root or f"project-{project_id}")


async def start_source_setup(source: "DataSource", project: Optional["Project"] = None) -> str:
    """Start ONE source's setup and return its address — the one entry for a project's source (its node of the
    project's tree) and a person's own (``derive.SourceTree``, its own one-source tree): the same run either way."""
    from flow_sdk.core.setup.derive import SourceTree  # noqa: PLC0415

    # The app's Connect button signs the person in; the run only checks a connection (``connect_here``).
    if project is not None:
        return await start_setup(project, root=str(source.typeid), connect_here=False)
    tree = await SourceTree(source).load()
    return await start_setup(tree.project, root=tree.root, tree=tree, connect_here=False, load_after=False)


def source_setup_run(source: "DataSource", project: Optional["Project"]) -> dict[str, Any]:
    """Whether ``source``'s setup is running, and its tree so far — a project's source or a person's own."""
    return setup_run(str(project.id) if project is not None else "", str(source.typeid))


async def start_setup(
    project: "Project",
    *,
    ai: bool = True,
    root: str = "",
    tree: Any = None,
    load_after: bool = True,
    providers: Any = None,
    dependency_approval: bool = True,
    ancestors: tuple[str, ...] = (),
    connect_here: bool = True,
    load_only: bool = False,
) -> str:
    """Start the project's setup in the background and return its address at once.

    The setup is the project's TREE (``core/setup/derive.ProjectTree``): every dependency, connection,
    credential, data source (and its stages), web app and declared ``asset_setup``, each set up after
    what it needs. ``root`` sets up one node of it and what that node needs (a source's own Set up,
    a web app the display found down); empty = the whole project. Its questions reach the app
    (``ask_person`` → the open tab), not a terminal. A run already going for the same root is joined,
    never doubled. ``tree``: a resolver pair (``resolve_node`` / ``resolve_op``) built already — a load
    (``core/setup/load``) hands in the one-node tree it checked, so the project is not derived twice.

    Raises ``FirstRunPending`` until first-run setup has ended all green (``core/wizard/first_run``) —
    unless ``load_only``: a load starting what is already set up, which is not setup.
    """
    from flow_sdk.core.setup import execute_setup  # noqa: PLC0415
    from flow_sdk.core.setup.derive import ProjectTree  # noqa: PLC0415
    from flow_sdk.core.setup.walk import SetupControl  # noqa: PLC0415

    pid = str(project.id)
    key = (pid, root)
    if not run_going(pid, root):
        if not load_only:
            from flow_sdk.core.wizard.first_run import require_first_run  # noqa: PLC0415

            await require_first_run()
        tree = tree or await ProjectTree(project, ai=ai, connect_here=connect_here).load()
        control = _CONTROLS[key] = SetupControl()
        mount = str(getattr(project, "fs_storage_mount_path", "") or "")
        # The project is in scope whatever the run is rooted at: a run of one declared node (a dependency a
        # handling runs) names apps within THIS project, never the first of that name anywhere.
        scope = {"project": pid}

        async def run_setup():
            # The run's shell: what the setup does not answer itself runs here, one start per run.
            from flow_sdk.builtin.project_dependencies import required_projects  # noqa: PLC0415
            from flow_sdk.core.compute.shared_shell import SharedShell  # noqa: PLC0415
            from flow_sdk.core.setup.load import load_project  # noqa: PLC0415
            from flow_sdk.schema.data_spec.asset_setup_spec import (  # noqa: PLC0415
                LoadState,
                SetupState,
            )

            dependencies = (
                providers if providers is not None else (await required_projects(project) if not root else [])
            )
            # Best effort: a provider that is not ready is said, never a reason to stop setting this one up.
            held: list[str] = []
            for provider in dependencies:
                if str(provider.id) in ancestors:
                    continue
                child = await load_project(provider, approved=dependency_approval, ancestors=(*ancestors, pid))
                if child.state is LoadState.RUNNING:
                    task = _RUNS.get((str(provider.id), ""))
                    outcome = await asyncio.shield(task) if task is not None else None
                    if outcome is not None and outcome.ok:
                        continue
                elif child.state is LoadState.READY:
                    continue
                held.append(f"Dependency {provider.name}: {child.detail}")

            async with SharedShell() as base:
                result = await execute_setup(
                    root or tree.root,
                    resolve_node=tree.resolve_node,
                    resolve_op=tree.resolve_op,
                    subject_entity=f"project-{pid}" if pid else root,
                    cwd=Path(mount) if mount else None,
                    inputs=scope,
                    shell=functools.partial(_setup_shell, inner=base),
                    # A person pressed Set up on THIS project: every node in it is theirs to run.
                    approved=True,
                    control=control,
                )
                if load_after:
                    # Best effort: what IS set up loads (an app starts) even when something beside it is not.
                    # The setup's own verdict stays the answer when it fell short.
                    from flow_sdk.core.setup.load import LoadTree  # noqa: PLC0415

                    operational = LoadTree(tree)
                    loaded = await execute_setup(
                        root or tree.root,
                        resolve_node=operational.resolve_node,
                        resolve_op=operational.resolve_op,
                        subject_entity=f"project-{pid}",
                        cwd=Path(mount) if mount else None,
                        inputs=scope,
                        shell=functools.partial(_setup_shell, inner=base),
                        approved=True,
                        control=control,
                        # Its "done" (a source has nothing to load) must never stand in for a setup that fell
                        # short: the run's record stays the setup's own verdict.
                        record=result.ok,
                    )
                    result = loaded if result.ok else result
                if held and result.ok:
                    return result.model_copy(update={"state": SetupState.BLOCKED, "detail": "; ".join(held)})
                return result

        start_run(
            pid,
            root,
            run_setup,
            functools.partial(_release_control, key, control),
            functools.partial(_forget_load, pid, root),
            functools.partial(_status_after_run, pid),
        )
    return setup_run_address(pid, root)


async def requirement_step(project_id: str, which: str, *, check: bool) -> tuple[bool, str]:
    """What a setup requirement itself needs, for ``project_id`` — the nodes below a connection in the tree.

    * ``connection:<provider>:<scope group>:<scope>,...``: that sign-in works, and covers the scopes.
    * ``provider:<provider>``: a sign-in for the provider exists — shipped with this build, or on the hub.
    * ``group:<provider>:<scope group>``: the provider's sign-in offers that scope group.
    """
    # Scopes go last: one may hold a colon itself (GitHub's ``read:org``).
    kind, provider, named, scopes = (which.split(":", 3) + ["", "", ""])[:4]  # named: a project, or a scope group
    provider = provider.strip().lower()
    if kind == "provider":
        from flow_sdk.core.oauth.provider_registry import get_local_provider  # noqa: PLC0415

        if get_local_provider(provider) is not None:
            return True, "Ships with Flowpad"
        try:
            from flow_sdk.core.connections.specs import resolve_connection_spec  # noqa: PLC0415

            if await resolve_connection_spec(provider) is not None:
                return True, "Available on the hub"
        except Exception as exc:  # noqa: BLE001 — not knowing is said, never raised
            return False, f"Could not ask the hub about {provider}: {exc}"
        return False, f"No {provider} sign-in on this computer or on the hub"
    if kind == "connection":
        from flow_sdk.builtin.source_needs import connection_need  # noqa: PLC0415

        need = await connection_need(provider, group=named)
        if need is not None:
            return False, need.detail
        from flow_sdk.core.oauth.provider_registry import missing_granted  # noqa: PLC0415

        # Checked against what the provider GRANTED, when that is known: a read-only grant cannot write back.
        if missing := await missing_granted(provider, [s for s in scopes.split(",") if s], group=named):
            return False, grant_gap(missing)
        return True, "Connected"
    if kind == "group":
        from flow_sdk.core.oauth.hub_oauth import resolve_group  # noqa: PLC0415

        refusal = (await resolve_group(provider, named)).refusal
        return not refusal, refusal or "Available"
    return False, f"unknown requirement step {which!r}"


def _own_check(command: str) -> Optional[tuple[str, str, str]]:
    """``(name, project_id, deployment_id)`` when ``command`` is this interpreter's
    ``flow credentials check`` — the check a setup step runs before it asks — else None."""
    import re  # noqa: PLC0415
    import shlex  # noqa: PLC0415
    import sys  # noqa: PLC0415

    if command.startswith("& '"):  # Windows: flow_command's PowerShell spelling — the exe and each argument quoted
        exe, *args = [token.replace("''", "'") for token in re.findall(r"'((?:[^']|'')*)'", command)] or [""]
        argv = [exe, "-m", "flow_sdk.cli.flow_cli", *args] if " -m flow_sdk.cli.flow_cli " in command else []
    else:
        try:
            argv = shlex.split(command)
        except ValueError:
            return None
    if argv[:5] != [sys.executable, "-m", "flow_sdk.cli.flow_cli", "credentials", "check"] or len(argv) < 6:
        return None
    options = argv[6:]
    given = dict(zip(options[::2], options[1::2]))
    return argv[5], given.get("--project", ""), given.get("--deployment", "")


def setup_shell_answers(command: str) -> bool:
    """``command`` is a check the setup's shell answers in this process — its detail is a reason."""
    return _own_check(command) is not None


async def _setup_shell(
    command: str,
    *,
    timeout_seconds: float,
    workdir: Path,
    extra_env: Optional[dict] = None,
    platform: str = "",
    stop: Optional[asyncio.Event] = None,
    on_output=None,
    on_spawn=None,
    fresh: bool = False,
    inner=None,
):
    """The setup's shell: its own credential checks answered here, everything else run as usual.

    Every step checks its goal before it asks, and ``flow credentials check`` as a process imports
    the CLI and, with no backend to reach, opens the database — about a second before each question,
    measured, and 27 s on a loaded Windows machine (past the check's limit, so a connected credential
    read as missing). The setup runs inside the instance the check would ask, so it asks the same
    ``credentials_status`` directly: same row (the project's own before the user's), same verdict
    (``connected`` is ready), same exit codes, on every OS. Everything else goes to *inner*, the
    run's shell."""
    import json  # noqa: PLC0415
    import time  # noqa: PLC0415

    from flow_sdk.core.compute.exec import run_shell  # noqa: PLC0415

    own = _own_check(command)
    if own is None:
        return await (inner or run_shell)(
            command,
            timeout_seconds=timeout_seconds,
            workdir=workdir,
            extra_env=extra_env,
            platform=platform,
            stop=stop,
            on_output=on_output,
            on_spawn=on_spawn,
            fresh=fresh,
        )
    from flow_sdk.builtin.credential_status import credentials_status, why_not_ready  # noqa: PLC0415
    from flow_sdk.builtin.project import Project  # noqa: PLC0415
    from flow_sdk.schema.data_spec.returned_value_spec import CliResult, ExitCode  # noqa: PLC0415

    started = time.monotonic()
    name, project_id, deployment_id = own
    project = await Project.get_one({"id": project_id}) if project_id else None
    status = (await credentials_status(project, deployment_id)).model_dump(mode="json")
    rows = [row for row in status.get("credentials") or [] if row.get("name") == name]
    row = next((r for r in rows if r.get("scope") == "project"), rows[0] if rows else None)
    ready = row is not None and row.get("state") == "connected"
    said = json.dumps({"name": name, "declared": row is not None, "ready": ready})
    # Why it is not ready rides as the answer's detail: a step's check says it in its own words.
    return CliResult.of_process(
        command,
        0 if ready else int(ExitCode.NOT_YET),
        said,
        duration_s=time.monotonic() - started,
        detail=why_not_ready(row),
    )


def _release_control(key: tuple[str, str], control: Any, _task: "asyncio.Task") -> None:
    """A finished run's handle goes — unless a newer run of the same root already took its place."""
    if _CONTROLS.get(key) is control:
        del _CONTROLS[key]


def _forget_load(project_id: str, root: str, _task: "asyncio.Task") -> None:
    """A run of the project ended: the load verdicts it outdates go (``load.forget`` decides which)."""
    from flow_sdk.core.setup.load import forget  # noqa: PLC0415

    forget(project_id, root)


def _status_after_run(project_id: str, _task: "asyncio.Task") -> None:
    """A run of the project ended: what it set up (a sign-in among them) is read again."""
    from flow_sdk.builtin.credential_status import forget_signins  # noqa: PLC0415

    forget_signins()
    if project_id:  # a source's own run belongs to none
        _status_changed(project_id)


def _log_failure(task: "asyncio.Task") -> None:
    """A run that raised is recorded nowhere else — say it, rather than let it vanish."""
    if not task.cancelled() and task.exception() is not None:
        logger.error("project setup run failed", exc_info=task.exception())


async def stop_setup(project_id: str, root: str = "") -> bool:
    """Stop the run going for ``root`` (``SetupControl.stop``): the step it is on is cancelled the way a
    replaced wizard start is — its shells' process groups killed, its open question withdrawn — and the run
    is awaited until it has let go of its slot. Its record says STOPPED; starting again resumes, every step
    already done answering "already set up". ``False`` when nothing was running."""
    key = (project_id, root)
    task = _RUNS.get(key)
    if task is None or task.done():
        return False
    control = _CONTROLS.get(key)
    if control is None or not control.stop():
        task.cancel("stopped by a person")  # not in a step yet (still loading what it depends on)
    await asyncio.wait({task})
    return True


def setup_run(project_id: str, root: str = "") -> dict[str, Any]:
    """The run's live state: whether it is going, and its tree so far (recorded after every step)."""
    from flow_sdk.core.setup import read_setup  # noqa: PLC0415

    task = _RUNS.get((project_id, root))
    tree = read_setup(root or f"project-{project_id}")
    return {
        "run": setup_run_address(project_id, root),
        "running": task is not None and not task.done(),
        "tree": tree.model_dump(mode="json") if tree is not None else None,
    }


# ── 4. skipping ───────────────────────────────────────────────────────────────

SKIP_LOCAL = "local"
SKIP_ALWAYS = "always"


class SkipRefused(ValueError):
    """A skip that cannot be done — the message says why, in the person's words."""


async def requirement_of(
    project: "Project", typeid: str, name: str = "", group: Optional[str] = None
) -> SetupRequirementSpec:
    """Resolve one listed row. An explicit empty group selects the default connection. Older clients
    omit the group, so their request is safe only when it identifies a single row."""

    def match(reqs: list[SetupRequirementSpec]) -> Optional[SetupRequirementSpec]:
        matches = [r for r in reqs if r.typeid == typeid and (not name or r.name == name)]
        if group is not None:
            matches = [r for r in matches if r.is_oauth and r.group == group]
        if len(matches) > 1:
            raise SkipRefused(f"More than one setup row matches {name or typeid}. Select a specific requirement.")
        return matches[0] if matches else None

    # Connections are always declared. Only a missing source or web app needs a live probe.
    req = match(await collect_requirements(project))
    if req is None and group is None:
        req = match(await _running_here(project))
    if req is not None:
        return req
    raise SkipRefused(f"{name or typeid} is not something this project's setup lists")


def _marks_project(req: SetupRequirementSpec) -> bool:
    """A local skip kept in the project's own map: a dependency (flow.json is its record), a tool (no record of its
    own) and a need no row of the project holds yet (its template is every project's)."""
    return req.kind in (REQUIREMENT_DEPENDENCY, REQUIREMENT_TOOL) or (req.kind == REQUIREMENT_PACK and not req.declared)


async def _record_of(req: SetupRequirementSpec):
    from flow_sdk.core import Entity  # noqa: PLC0415

    if req.kind not in (REQUIREMENT_PACK, REQUIREMENT_SOURCE, REQUIREMENT_WEBAPP):
        raise SkipRefused(f"a {req.kind} cannot be skipped")
    record = await Entity.get_by_typeid(req.typeid)
    if record is None:  # every listed requirement IS an indexed row: a missing one is the index's to fix
        raise SkipRefused(f"{req.name} has no record here — index the project and try again")
    return record


async def skip_requirement(
    project: "Project",
    typeid: str,
    *,
    scope: str = SKIP_LOCAL,
    name: str = "",
    group: Optional[str] = None,
    note: str = "",
    by: str = "",
) -> None:
    """Skip a requirement of ``project``'s setup.

    * ``local`` — a mark on its own record, on this machine (``core/entity/setup_skip_mark``): it stops counting and its
      tree node settles SKIPPED. Undone by :func:`unskip_requirement`.
    * ``always`` — the requirement stops existing: its ROOTS are uninstalled (a source, an agent, a credential the
      project authored; a dependency leaves flow.json), with every credential they installed, and the removal is
      STAGED in git for the person to commit. Only when every root is the project's own (``can_skip_always``)."""
    import time  # noqa: PLC0415

    from flow_sdk.core.entity.setup_skip_mark import write_setup_skip  # noqa: PLC0415
    from flow_sdk.core.setup.derive import skip_detail  # noqa: PLC0415
    from flow_sdk.schema.data_spec.asset_setup_spec import SetupSkipSpec  # noqa: PLC0415

    req = await requirement_of(project, typeid, name, group)
    if scope == SKIP_ALWAYS:
        if not req.can_skip_always:
            raise SkipRefused(req.why_not_always or f"{req.name} cannot be removed from this project")
        await _uninstall(project, req.roots)
        _skip_live(project, req, "removed from the project")
        _status_changed(str(project.id))
        return
    if scope != SKIP_LOCAL:
        raise SkipRefused(f"skip {scope!r}? it is {SKIP_LOCAL!r} or {SKIP_ALWAYS!r}")
    mark = SetupSkipSpec(at=time.time(), by=by, note=note.strip())
    if _marks_project(req):
        await write_setup_skip(project, {**(project.setup_skipped or {}), _project_skip_key(req): mark})
    else:
        await write_setup_skip(await _record_of(req), mark)
    _skip_live(project, req, skip_detail(mark))
    _status_changed(str(project.id))


async def skip_asking(run: str, step: str, *, by: str = "") -> bool:
    """A setup question's own Skip: skip, on this machine, the ``step`` of setup run ``run`` that asked — the same
    local skip its row offers (undone from the setup list), so the run goes on without it. ``False`` when no
    setup run of that address is going."""
    from flow_sdk.builtin.project import Project  # noqa: PLC0415
    from flow_sdk.core.setup.derive import requirement_node_id  # noqa: PLC0415

    pid = next((pid for pid, root in _CONTROLS if setup_run_address(pid, root) == run), None)
    if pid is None:
        return False
    project = await Project.get_one({"id": pid})
    req = next((r for r in await collect_requirements(project) if requirement_node_id(r) == step), None)
    if req is None:
        raise SkipRefused("the step asking is not one this project's setup lists")
    await skip_requirement(project, req.typeid, name=req.name, group=req.group if req.is_oauth else None, by=by)
    return True


def _skip_live(project: "Project", req: SetupRequirementSpec, detail: str) -> None:
    """A run going for this project reads the skip now: its node settles SKIPPED, even the one it is on."""
    from flow_sdk.core.setup.derive import requirement_node_id  # noqa: PLC0415

    node_id, project_id = requirement_node_id(req), str(project.id)
    for (pid, _root), control in _CONTROLS.items():  # the runs going: a finished one is dropped
        if pid == project_id:
            control.skip(node_id, detail)


async def unskip_requirement(project: "Project", typeid: str, *, name: str = "", group: Optional[str] = None) -> None:
    """Undo a local skip: the requirement is listed and counted again."""
    from flow_sdk.core.entity.setup_skip_mark import write_setup_skip  # noqa: PLC0415

    req = await requirement_of(project, typeid, name, group)
    if _marks_project(req):
        key = _project_skip_key(req)
        await write_setup_skip(project, {k: v for k, v in (project.setup_skipped or {}).items() if k != key})
    else:
        await write_setup_skip(await _record_of(req), None)
    _status_changed(str(project.id))


def _status_changed(project_id: str) -> None:
    """What this project's setup status reads changed: its stored answer is refreshed (``core/project_status``)."""
    from flow_sdk.core.project_status import SETUP, mark_stale  # noqa: PLC0415

    mark_stale(project_id, [SETUP])


async def _delete_credential_staged(mount: Path, record: Any) -> None:
    """A credential goes with its values and this machine's store pins, the way it is always deleted; staged."""
    from flow_sdk.builtin.credential_service import delete_credential  # noqa: PLC0415

    if not (await delete_credential(str(record.typeid))).removed:
        raise SkipRefused(f"{record.name}'s values could not all be removed — delete it from Credentials")
    await _stage(mount, Path(str(record.asset_ref or "")))


async def _delete_source(mount: Path, record: Any) -> None:
    await type(record).delete_by_id(str(record.id))  # its own path: children, row, folder
    await _stage(mount, Path(str(record.asset_ref or "")))


async def _delete_folder_asset(mount: Path, record: Any) -> None:
    from flow_sdk.assets.asset import Asset  # noqa: PLC0415

    folder = Path(str(record.asset_ref or ""))
    if folder.exists():
        Asset.from_path(str(folder)).remove()
    await record.delete()
    await _stage(mount, folder)


#: How each kind of root is uninstalled — through its own delete, then staged.
_UNINSTALL = {
    ROOT_CREDENTIAL: _delete_credential_staged,
    ROOT_SOURCE: _delete_source,
    ROOT_AGENT: _delete_folder_asset,
    ROOT_WEBAPP: _delete_folder_asset,
}


async def _uninstall(project: "Project", roots: list[RootRef]) -> None:
    """ "Skip → Always": each root leaves the project folder and the index through its own delete, then every
    derived credential no remaining root needs; git stages each removal."""
    from flow_sdk.core import Entity  # noqa: PLC0415

    mount = Path(str(project.fs_storage_mount_path or ""))
    for root in roots:
        if root.kind == ROOT_DEPENDENCY:
            await project.remove_dependency(root.name)
            await _stage(mount, mount / "flow.json")
        elif (record := await Entity.get_by_typeid(root.typeid)) is not None:
            await _UNINSTALL[root.kind](mount, record)
    await _drop_orphans(project)


async def _drop_orphans(project: "Project") -> None:
    """The project's derived credentials no installed root needs any more — deleted, values and all, staged."""
    from flow_sdk.builtin.credential_resolver import credentials_in_scope  # noqa: PLC0415

    mount = Path(str(project.fs_storage_mount_path or ""))
    pairs = await credentials_in_scope(project)
    needs = await _needs_of_roots(project, known=(pairs, None))
    for spec, _ in pairs:
        if spec.scope == "project" and is_derived(spec) and not needs.needs_credential(spec):
            await _delete_credential_staged(mount, spec)


async def _stage(root: Path, path: Path) -> None:
    """Stage ``path``'s removal (or change) in the git repository holding it — never a commit; nothing when
    the project is not in git."""
    from flow_sdk.utils.git import _git, find_project_root  # noqa: PLC0415

    top = find_project_root(str(root))
    if top is None:
        return  # not a git checkout: the removal on disk is the whole change
    result = await _git(["git", "add", "-A", "--", str(path)], top)
    if result.returncode != 0:
        logger.warning("setup: could not stage %s: %s", path, (result.stderr or result.stdout or "").strip())

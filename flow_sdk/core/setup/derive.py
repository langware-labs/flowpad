"""A project's setup tree, derived: what every asset in it needs, as nodes the walk sets up leaf first.

Nothing here is new knowledge. Each node wraps a derivation that already exists, so the tree and the
places that answered these questions one at a time cannot disagree:

| node id | children | run |
|---|---|---|
| ``project-<id>`` (root) | its dependencies, connections and credentials nobody below uses, its sources, its web apps, what is declared for it | — |
| ``dependency:<name>`` | — | ``flow dep sync`` ✓ ``flow dep check`` (``project_setup.compile_setup``) |
| ``tool:<name>`` | — | this install's ``<name>-on-path`` op (same) |
| ``connection:<provider>[:<group>]`` | — | ``flow connections connect`` ✓ ``connections test`` (same) |
| ``credential:<name>`` | — | ask each missing value → ``credentials set`` ✓ ``credentials check`` (same) |
| ``data_source-<id>`` | the connections and credentials it needs, then its last setup stage | with no stages: its Verify, which holds unless a setup is owed |
| ``stage:<source>:<wizard>`` | the stage before it (a stage is never set up before the one it follows) | the driver's stage wizard, FOR the source — recorded where the stage list reads it |
| ``micro_app-<id>`` | attached declarations | install → build (``webapp_setup``); ``on_load`` starts its server and verifies its display |
| ``asset_setup:<name>`` | its declared children | its declared ``prepare`` / ``run`` wizards (and ``on_load``, run on display — ``core/setup/load``) |

A declared ``asset_setup`` attaches to the node it is for: its ``subject`` (a node id, or
``data_driver:<name>`` for every source of that driver), else the asset whose folder holds it — so a
connector ships the setup of what it needs (a bridge's container) inside its own folder.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from pathlib import Path
from typing import Any, Optional

from flow_sdk.core.setup.tree import SetupNode
from flow_sdk.core.wizard.runner import Resolved
from flow_sdk.schema.data_spec.compute_op_spec import ComputeOpSpec
from flow_sdk.schema.data_spec.returned_value_spec import WizardResult
from flow_sdk.schema.data_spec.wizard_spec import WizardSpec

logger = logging.getLogger(__name__)

PROJECT = "project"


def _op(name: str, label: str, step: str, *, kind: str = "webapp_step") -> ComputeOpSpec:
    """An in-process step of the run's web app (``webapp_step``) or source (``source_step``): the call is the
    step, the check is the same step in check mode. A web app's recovery is its coordinator's
    (``core/webapp/coordinator``), never a rung of the step."""
    return ComputeOpSpec.model_validate(
        {
            "name": name,
            "label": label,
            "subkind": "cli",
            "exe_data": {kind: step},
            "completion_check": {kind: step},
        }
    )


def _holder(asset_ref: str) -> str:
    """The node a declared ``asset_setup`` folder is for when it does not say: the asset folder that holds
    it (``data_driver:<name>`` inside a driver, ``data_source:<name>`` inside a source, ``webapp:<name>``
    inside a web app), else the project."""
    parts = Path(asset_ref).parts
    for family in ("data_source", "data_driver", "webapp"):
        for i in range(len(parts) - 2, -1, -1):
            if parts[i] == family and i + 1 < len(parts) and parts[i + 1] != "asset_setup":
                return f"{family}:{parts[i + 1]}"
    return PROJECT


def _declared_vaults(project: Any) -> dict[str, Any]:
    """The project's declared vaults (``secret_vaults`` in its manifest), by name; {} when it has none."""
    from flow_sdk.builtin.credential_store import vaults_of  # noqa: PLC0415

    return vaults_of(project)


class ProjectTree:
    """One project's derived setup tree. ``load()`` once, then hand ``resolve_node`` / ``resolve_op`` to
    ``execute_setup``. Built in memory per run, like the setup wizard it replaces — nothing is written."""

    def __init__(self, project: Any, *, ai: bool = True, display: str = "", connect_here: bool = True):
        self.project = project
        #: Whether a connection step signs the person in itself (the CLI), or only checks (a screen does it).
        self.connect_here = connect_here
        self.pid = str(project.id)
        self.root = f"project-{self.pid}"
        self.ai = ai
        self.display = display
        self.nodes: dict[str, SetupNode] = {}
        #: Each web app's node, by the app's name — where a declaration inside its folder attaches.
        self.webapp_nodes: dict[str, str] = {}
        self.ops: dict[str, ComputeOpSpec] = {}
        self.gaps: list = []
        #: A source's FIRST setup stage: what the source needs is set up before it, never beside it.
        self.first_stage: dict[str, str] = {}
        self._drivers: dict[str, Any] = {}
        self._wizards: dict[tuple[str, str], Any] = {}
        #: The project's declared vaults by name: a credential whose variables point into one fetches from it
        #: first, below that vault's own node (install → sign in → check).
        self.vaults = _declared_vaults(project)
        #: Each pack credential's vaults, by credential name (``Credential.vault_names``), read in ``load``.
        self._cred_vaults: dict[str, tuple[str, ...]] = {}
        #: Each tool requirement's shipped install op, by tool name, read in ``load``.
        self._tool_ops: dict[str, ComputeOpSpec] = {}

    async def _driver(self, provider: str) -> Any:
        """A driver once per tree, however many sources run it."""
        from flow_sdk.builtin.source_requirements import driver_of  # noqa: PLC0415

        if provider not in self._drivers:
            self._drivers[provider] = await driver_of(provider)
        return self._drivers[provider]

    async def _wizard(self, name: str, near: str = "") -> Any:
        """A Wizard row once per tree, however many sources' stages name it; the copy closest to
        ``near`` (the naming asset's folder) when two projects ship one by that name."""
        from flow_sdk.builtin.wizard import Wizard  # noqa: PLC0415

        if (name, near) not in self._wizards:
            self._wizards[(name, near)] = await Wizard.by_name(name, near=near)
        return self._wizards[(name, near)]

    # ── what the walk asks ─────────────────────────────────────────────────

    async def resolve_node(self, node_id: str) -> Optional[SetupNode]:
        return self.nodes.get(node_id)

    async def resolve_op(self, name: str) -> Optional[Resolved]:
        if name in self.ops:
            return Resolved(self.ops[name], True)
        from flow_sdk.core.wizard.execute import _resolve_op  # noqa: PLC0415

        return await _resolve_op(name)

    # ── building ───────────────────────────────────────────────────────────

    async def load(self) -> "ProjectTree":
        from flow_sdk.builtin.project_setup import collect_requirements, project_sources, tool_specs  # noqa: PLC0415
        from flow_sdk.schema.data_spec.project_setup_spec import REQUIREMENT_GAP  # noqa: PLC0415
        from flow_sdk.schema.data_spec.requirement_spec import REQUIREMENT_TOOL  # noqa: PLC0415

        requirements = await collect_requirements(self.project)
        self._tool_ops = await tool_specs(r.name for r in requirements if r.kind == REQUIREMENT_TOOL)
        if self.vaults:
            await self._read_credential_vaults(requirements)
        self.gaps = [r for r in requirements if r.kind == REQUIREMENT_GAP]
        sources = await project_sources(self.project)
        source_names = {str(s.name or s.provider): s for s in sources}

        under: dict[str, list[str]] = {self.root: []}
        for req in requirements:
            if req.kind == REQUIREMENT_GAP:
                continue  # nobody's to run: reported beside the tree, never a node that blocks it
            if not req.required and req.skipped is None:
                continue  # optional: set up from its own page when wanted, never a node a project waits on
            node_id = self._requirement_node(req)
            users = [who for who in req.used_by if who in source_names]
            for who in users:
                under.setdefault(str(source_names[who].typeid), []).append(node_id)
            if not users or set(req.used_by) - set(source_names):
                under[self.root].append(node_id)

        for source in sources:
            under[self.root].append(await self._source_node(source, under.get(str(source.typeid), [])))
        for app in await self._webapps():
            under[self.root].append(self._webapp_node(app))
        await self._declared(sources, under)

        self.nodes[self.root] = SetupNode(
            id=self.root,
            label=str(getattr(self.project, "name", "") or "Project"),
            children=tuple(dict.fromkeys(under[self.root])),
            inputs=(("project", self.pid),),
        )
        return self

    def _skipped(self, node_id: str, label: str, mark) -> bool:
        """A node skipped here (``mark`` set) settles SKIPPED: nothing of it compiles or runs."""
        if mark is None:
            return False
        self.nodes[node_id] = SetupNode(id=node_id, label=label, skipped=skip_detail(mark))
        return True

    def _requirement_node(self, req) -> str:
        from flow_sdk.builtin.project_setup import compile_setup  # noqa: PLC0415

        node_id = requirement_node_id(req)
        if node_id not in self.nodes:
            label = f"{req.title or req.name} sign-in" if req.is_oauth else (req.title or req.name)
            if self._skipped(node_id, label, req.skipped):
                return node_id
            vaults = self._cred_vaults.get(req.name, ())
            wizard, ops = compile_setup(
                self.pid, [req], ai=self.ai, connect_here=self.connect_here, vaults=vaults, tools=self._tool_ops
            )
            self.ops.update(ops)
            self.nodes[node_id] = SetupNode(
                id=node_id,
                label=label,
                run=wizard.model_copy(update={"name": node_id, "label": label}) if wizard.steps else None,
                children=self._connection_needs(req) if req.is_oauth else tuple(self._vault_node(v) for v in vaults),
            )
        return node_id

    async def _read_credential_vaults(self, requirements: list) -> None:
        """Which declared vaults each pack credential's variables point into. A credential that cannot be read
        here has none: its values are asked, as without a vault."""
        from flow_sdk.builtin.credential import Credential  # noqa: PLC0415
        from flow_sdk.schema.data_spec.project_setup_spec import REQUIREMENT_PACK  # noqa: PLC0415

        for req in requirements:
            if req.kind != REQUIREMENT_PACK or req.is_oauth or req.name in self._cred_vaults:
                continue
            try:
                cred = await Credential.get(req.name, self.project)
            except Exception:  # noqa: BLE001
                continue
            self._cred_vaults[req.name] = tuple(v for v in cred.vault_names() if v in self.vaults)

    def _vault_node(self, name: str) -> str:
        """``vault:<name>``: the vault's manager CLI is installed (skipped while it is on PATH), signed in
        (skipped while its check passes), then checked (the manager's own check; ``flow secrets check`` is the action) — so a credential below
        it fetches from a vault this machine can read. Built from the manager's commands for each OS."""
        node_id = f"vault:{name}"
        if node_id in self.nodes:
            return node_id
        vault = self.vaults[name]
        label = f"{name} vault"
        from flow_sdk.secrets.setup_wizard import vault_setup_wizard  # noqa: PLC0415

        built = vault_setup_wizard(self.pid, name, vault)
        if built is None:
            self.nodes[node_id] = SetupNode(
                id=node_id, label=label, problem=f"vault {name!r} names an unknown secret manager {vault.manager!r}"
            )
            return node_id
        wizard, ops = built
        self.ops.update(ops)
        self.nodes[node_id] = SetupNode(id=node_id, label=label, run=wizard.model_copy(update={"label": label}))
        return node_id

    def _connection_needs(self, req) -> tuple[str, ...]:
        """What a connection itself needs, as nodes below it: the provider's sign-in offers the scope group it is
        asked for, which needs the provider's sign-in to exist here or on the hub. Each is checked before the one
        above it — a sign-in never starts for a provider nobody has. No Credential is installed for it."""
        provider = req.provider or req.name
        title = req.title or provider

        def step(node_id: str, label: str, which: str, children: tuple[str, ...] = ()) -> str:
            if node_id not in self.nodes:
                op = _op(f"{node_id}:check", label, which, kind="requirement_step")
                self.ops[op.name] = op
                run = WizardSpec.model_validate(
                    {
                        "name": op.name,
                        "label": label,
                        "steps": [{"id": "check", "label": label, "kind": "compute", "ref": op.name}],
                    }
                )
                self.nodes[node_id] = SetupNode(id=node_id, label=label, run=run, children=children)
            return node_id

        available = step(f"provider:{provider}", f"{title} sign-in service", f"provider:{provider}")
        return (
            step(
                f"group:{provider}:{req.group}",
                f"{title} {req.group} access" if req.group else f"{title} access",
                f"group:{provider}:{req.group}",
                (available,),
            ),
        )

    async def _source_node(self, source, needs: list[str]) -> str:
        node_id = str(source.typeid)
        if self._skipped(node_id, str(source.name or source.provider), source.setup_skipped):
            return node_id
        inputs = (("source", str(source.id)), ("owner", str(source.owner or "")))
        driver = await self._driver(source.provider or "")
        needs = list(dict.fromkeys(needs))
        before = ""
        stages = getattr(driver, "setup_wizards", None) or []
        if stages and "credential" in getattr(stages[0], "provides", ()):
            # The first stage writes the driver's credential itself (its wizard asks for the values once the
            # thing they belong to exists): the credential is not a need before it.
            provided = credential_node_id(str(getattr(getattr(driver, "auth", None), "credential", "") or ""))
            needs = [n for n in needs if n != provided]
        for stage in stages:
            wizard = await self._wizard(
                stage.wizard, str(getattr(driver, "folder", "") or getattr(driver, "asset_ref", "") or "")
            )
            spec = wizard.spec() if wizard is not None else None
            if spec is None:
                logger.warning("setup: %s names the wizard %r, which is not indexed", source.provider, stage.wizard)
            stage_id = f"stage:{source.id}:{stage.wizard}"
            # The first stage needs what the source needs (its credentials, connections, a container); each
            # later one needs the stage before it.
            self.nodes[stage_id] = SetupNode(
                id=stage_id,
                label=stage.display_label,
                run=spec,
                trusted=bool(wizard and wizard.is_system()),
                children=(before,) if before else tuple(needs),
                inputs=inputs,
                record=_stage_recorder(wizard, node_id) if spec is not None else None,
            )
            if not before:
                self.first_stage[node_id] = stage_id
            before = stage_id
        # A source whose driver declares no stages still has to verify: the same check as its Verify
        # button (the source turns active when it passes) — else the tree calls "done" a source in setup.
        # Its check holds unless the source owes a setup (``DataSource.setup_owed``), so one just indexed
        # and still ``new`` does not hold the project up.
        verify = None
        if not before:
            op = _op(f"{node_id}:verify", "Check the connection", "verify", kind="source_step")
            self.ops[op.name] = op
            verify = WizardSpec.model_validate(
                {
                    "name": op.name,
                    "label": "Check the connection",
                    "steps": [{"id": "verify", "label": "Check the connection", "kind": "compute", "ref": op.name}],
                }
            )
        label = str(source.name or source.provider)
        hosted = len(await source.datasets())
        if hosted:  # a container of datasets reads as one: what setting it up is for
            label = f"{label} · hosts {hosted} dataset{'s' if hosted != 1 else ''}"
        self.nodes[node_id] = SetupNode(
            id=node_id,
            label=label,
            children=tuple([before] if before else needs),
            inputs=inputs,
            run=verify,
        )
        return node_id

    async def _webapps(self) -> list:
        from flow_sdk.builtin.faas.micro_app import WebApp  # noqa: PLC0415

        apps = await WebApp.get_all({"match": {"project_id": self.pid}})
        # A row whose folder is gone (an app removed, an old install's path) has nothing to set up here:
        # left in, each one failed forever and nothing could clear it.
        return [app for app in apps if app.is_file_backed() and app.on_disk()]

    def _webapp_node(self, app) -> str:
        node_id = str(app.typeid)
        self.webapp_nodes[str(app.name)] = node_id
        label = str(app.title or app.name) if hasattr(app, "title") else str(app.name)
        if self._skipped(node_id, label, app.setup_skipped):
            return node_id
        # ONE step: the app up and shown (``webapp_setup.UP``: install → build → start → verify, each only
        # when needed). Its check is the same step checking.
        # Recovery is the app's coordinator's (``core/webapp/coordinator``), never a rung of this step.
        op = _op(f"{node_id}:up", f"Start {label}", "up")
        self.ops[op.name] = op
        load = WizardSpec.model_validate(
            {
                "name": node_id,
                "label": f"Load {label}",
                "steps": [{"id": "up", "label": "Start", "kind": "compute", "ref": op.name}],
            }
        )
        setup = None
        # A stopped server is a LOAD, never a missing setup prerequisite.
        inputs = (("webapp", str(app.id)), ("display", self.display), ("project", self.pid))
        self.nodes[node_id] = SetupNode(
            id=node_id, label=label, inputs=inputs, run=setup, on_load=load, independent=True
        )
        return node_id

    async def load_one(self, asset: Any) -> "ProjectTree":
        """Include declarations attached to the project and the displayed asset.

        Deriving only the app row silently dropped its declared setup/on_load children.
        The project is the provider lifecycle boundary, even when a caller opens one app.
        """
        await self.load()
        if getattr(asset, "get_type", lambda: "")() == "micro_app" and str(asset.typeid) not in self.nodes:
            node_id = self._webapp_node(asset)
            root = self.nodes[self.root]
            self.nodes[self.root] = dataclasses.replace(root, children=(*root.children, node_id))
        return self

    async def _declared(self, sources: list, under: dict[str, list[str]]) -> None:
        """Every ``asset_setup`` the project's folder or its sources' drivers hold, attached where it is for."""
        from flow_sdk.builtin.asset_setup import AssetSetup  # noqa: PLC0415
        from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415
        from flow_sdk.fs_store.path_utils import asset_refs_under  # noqa: PLC0415

        roots = [str(getattr(self.project, "fs_storage_mount_path", "") or "")]
        for source in sources:
            driver = await self._driver(source.provider or "")
            folder = str(getattr(driver, "folder", "") or getattr(driver, "asset_ref", "") or "")
            if folder:
                roots.append(folder)
        roots = [r for r in roots if r]
        if not roots:
            return
        # Only what lives under the project's folder or its sources' driver folders — asked of the index,
        # never every setup on the machine filtered here.
        likes = [
            ExpressionNode(op=QueryOp.LIKE, operands=["asset_ref", pattern])
            for root in roots
            for pattern in asset_refs_under(root)
        ]
        match = likes[0] if len(likes) == 1 else ExpressionNode(op=QueryOp.OR, operands=likes)
        rows = [row for row in await AssetSetup.get_all(QueryFilter(match=match)) if row.asset_ref]
        by_name = {str(row.name): row for row in rows}

        async def wizard(name: str, near: str) -> Optional[WizardSpec]:
            row = await self._wizard(name, near) if name else None
            return row.spec() if row is not None else None

        for row in rows:
            spec = row.spec()
            node_id = f"asset_setup:{(spec.name if spec else '') or row.name}"
            if spec is None:
                self.nodes[node_id] = SetupNode(
                    id=node_id, label=str(row.name), problem=(f"{row.asset_ref}/asset_setup.json cannot be read")
                )
                continue
            prepare, run, load = await asyncio.gather(
                wizard(spec.prepare, row.asset_ref),
                wizard(spec.run, row.asset_ref),
                wizard(spec.on_load, row.asset_ref),
            )
            missing = [
                n for n, w in ((spec.prepare, prepare), (spec.run, run), (spec.on_load, load)) if n and w is None
            ]
            children = tuple(f"asset_setup:{c}" if c in by_name else c for c in spec.children)
            # A declaration that named THIS one as its subject before it was built waits in ``under``: it is a
            # child all the same, whatever order the index handed the rows in.
            children = tuple(dict.fromkeys((*under.get(node_id, []), *children)))
            self.nodes[node_id] = SetupNode(
                id=node_id,
                label=spec.label or spec.name or row.name,
                prepare=prepare,
                run=run,
                on_load=load,
                children=children,
                trusted=row.is_system(),
                inputs=tuple((str(k), str(v)) for k, v in (spec.inputs or {}).items()),
                problem=f"{spec.name} names the wizard {', '.join(map(repr, missing))}, which is not here"
                if missing
                else "",
            )
            for parent in self._attach_to(spec.subject or _holder(row.asset_ref), sources):
                # A source with stages needs it before its first stage; the stage is where it attaches.
                parent = self.first_stage.get(parent, parent)
                under.setdefault(parent, []).append(node_id)
                if parent in self.nodes and parent != self.root:
                    old = self.nodes[parent]
                    self.nodes[parent] = dataclasses.replace(old, children=(node_id, *old.children))

    def _attach_to(self, subject: str, sources: list) -> list[str]:
        if subject in (PROJECT, "", self.root):
            return [self.root]
        if subject.startswith("data_driver:"):
            driver = subject.split(":", 1)[1]
            return [str(s.typeid) for s in sources if s.provider == driver]
        if subject.startswith("webapp:"):
            node = self.webapp_nodes.get(subject.split(":", 1)[1])
            return [node] if node else [self.root]
        if subject.startswith("data_source:"):
            name = subject.split(":", 1)[1]
            return [str(s.typeid) for s in sources if str(s.name) == name or Path(str(s.asset_ref or "")).name == name]
        return [subject]


class SourceTree(ProjectTree):
    """The setup tree of ONE source no project holds (saved for Me): its sign-in, then its Verify. It is not a
    node of any project's tree, so nothing about a project is derived or declared for it."""

    def __init__(self, source: Any):
        from types import SimpleNamespace  # noqa: PLC0415

        super().__init__(SimpleNamespace(id="", name=""), connect_here=False)
        self.source = source
        self.root = str(source.typeid)

    async def load(self) -> "SourceTree":
        from flow_sdk.builtin.credential_service import _provider_title  # noqa: PLC0415
        from flow_sdk.builtin.source_requirements import (  # noqa: PLC0415
            connection_of,
            credential_sign_in,
            requirements_of_source,
        )
        from flow_sdk.schema.data_spec.project_setup_spec import (  # noqa: PLC0415
            REQUIREMENT_PACK,
            SetupRequirementSpec,
        )

        auth = getattr(await self._driver(self.source.provider or ""), "auth", None)
        provider = str(getattr(auth, "connector", "") or "")
        group, scopes = str(getattr(auth, "group", "") or ""), {}
        # A driver that names a Credential (Gmail): the connection that Credential offers to sign in with.
        if not provider and (way := await credential_sign_in(self.source)) is not None:
            provider, group, scopes = way[0], way[1], dict.fromkeys(way[2])
        needs = []
        if provider:
            from flow_sdk.schema.data_spec.requirement_spec import (  # noqa: PLC0415
                REQUIREMENT_CONNECTION,
                RequirementSpec,
            )

            grants = [g for r in await requirements_of_source(self.source) if (g := connection_of(r)) is not None]
            scopes = scopes or dict.fromkeys(s for name, wanted in grants if name == provider for s in wanted)
            req = SetupRequirementSpec(
                kind=REQUIREMENT_PACK,
                credential_kind="oauth",
                name=provider,
                requirement=RequirementSpec(
                    kind=REQUIREMENT_CONNECTION, name=provider, group=group, scopes=list(scopes)
                ),
                title=await _provider_title(provider),
                used_by=[str(self.source.name or self.source.provider)],
            )
            needs = [self._requirement_node(req)]
        await self._source_node(self.source, needs)
        return self


def skip_detail(mark) -> str:
    """What a node skipped here says (``mark``: its ``SetupSkipSpec``)."""
    note = str(getattr(mark, "note", "") or "").strip()
    return f"skipped on this computer — {note}" if note else "skipped on this computer"


def requirement_node_id(req) -> str:
    """The tree node a collected requirement is (``dependency:`` / ``tool:`` / ``connection:`` /
    ``credential:<name>``; a source or a web app is its own typeid)."""
    from flow_sdk.schema.data_spec.project_setup_spec import (  # noqa: PLC0415
        REQUIREMENT_DEPENDENCY,
        REQUIREMENT_SOURCE,
        REQUIREMENT_WEBAPP,
    )
    from flow_sdk.schema.data_spec.requirement_spec import REQUIREMENT_TOOL  # noqa: PLC0415

    if req.kind in (REQUIREMENT_SOURCE, REQUIREMENT_WEBAPP):
        return str(req.typeid)
    if req.is_oauth:
        return f"connection:{req.connection_key}"
    if req.kind == REQUIREMENT_DEPENDENCY:
        return f"dependency:{req.name}"
    if req.kind == REQUIREMENT_TOOL:
        return f"tool:{req.name}"
    return credential_node_id(req.name)


def credential_node_id(name: str) -> str:
    """The tree node of the credential ``name`` — the one spelling, whoever needs or provides it."""
    return f"credential:{name}"


def _stage_recorder(wizard, target: str):
    """A stage's run, written where ``stage_states`` reads it — so the stage list and the tree agree."""

    async def record(result: WizardResult) -> None:
        from flow_sdk.core.wizard.state import record_result, run_key  # noqa: PLC0415

        record_result(run_key(str(wizard.id), target), result)

    return record

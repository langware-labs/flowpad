"""Agent ``auto_open`` — what a new session as an agent opens with.

An entry is a place, a ``navigate`` op or a wizard (``auto_open_spec``). Every place
is shown AT ONCE (below); ops and wizards then run behind the landing
(``start_auto_open``), where a navigate op's ``attempts`` repair what it found — a
server that is down — and it opens again, which reloads the display. Each entry's
answer is kept on the session (``context_data.auto_open_results``).

``agent.json`` declares places as ``DockPointerSpec`` values (``Tab.pointer`` JSON);
a file is named relative to the agent's project (``vfs/project-<id>/<rel>``) so
the declaration travels with the repo. Opening a session rebases each one onto
this machine and writes the tabs on the backend — the single tab writer — so
every opener (Use, the project home page, auto-launch) gets the same tabs and
the frontend only renders them:

* the FIRST entry is the session's active display (``on_show`` → ``last_shown``,
  which the Vibe landing restores);
* the rest are workspace tabs under the session's own tab (``parent_tab_id``).
"""

from __future__ import annotations

import asyncio
import json
import logging
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from flow_sdk.api.api_types.vfs_path import VFSPath
from flow_sdk.fs_store.type_id import TypeId
from flow_sdk.schema.data_spec.dock_pointer_spec import PROJECT_VFS, DockPointerSpec, tab_pointer_json
from flow_sdk.schema.types import EntityType

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
    from flow_sdk.builtin.compute_op import ComputeOp
    from flow_sdk.builtin.project import Project
    from flow_sdk.builtin.wizard import Wizard
    from flow_sdk.schema.data_spec.returned_value_spec import ReturnedValue

logger = logging.getLogger(__name__)

#: The named id the frontend's file pointers use (``LOCAL_COMPUTE_NODE`` in
#: ``ui/src/.../asset-doc-types.ts``): a rebased pointer must match the tab the UI
#: would write for the same file byte for byte, or the two are different tabs.
LOCAL_COMPUTE_NODE = TypeId(type=EntityType.COMPUTE_NODE.value, id="@local")


@dataclass(frozen=True)
class AutoOpenTab:
    """One declared tab, rebased onto this machine."""

    #: ``Tab.pointer`` JSON as the frontend writes it for this file on this machine.
    pointer: str
    #: The file it shows; ``None`` for a screen (a pointer with no project file).
    path: Optional[Path] = None

    @property
    def address(self) -> str:
        """The dock address ``viewType/pointer`` this tab shows."""
        found = json.loads(self.pointer)
        return f"{found['viewType']}/{found.get('pointer') or ''}".rstrip("/")


def project_ids(entries: list[DockPointerSpec] | None) -> set[str]:
    """The literal project ids the declared files are rooted in."""
    return {found["project"] for spec in entries or [] if (found := PROJECT_VFS.search(spec.pointer))}


def rebase_auto_open(entries: list[DockPointerSpec] | None, *, roots: dict[str, str]) -> list[AutoOpenTab]:
    """Rebase declared tabs onto this machine; drop (and say why) what cannot open here.

    A ``vfs/project-<id>/<rel>`` segment becomes ``vfs/compute_node-@local/<abs>`` —
    the form the editor renders. ``roots`` maps the agent's OWN projects to their
    folders: the declaration names a literal project id, which only resolves where
    the project kept the id it was shared with — any other id is dropped, loudly.
    """
    tabs: list[AutoOpenTab] = []
    for spec in entries or []:
        found = PROJECT_VFS.search(spec.pointer)
        if found is None:
            tabs.append(AutoOpenTab(pointer=spec.to_json()))
            continue
        if found["project"] not in roots:
            logger.warning("auto_open %s names project %s, which this agent does not live in (%s) — dropped",
                           spec.pointer, found["project"], sorted(roots) or "none")
            continue
        base = Path(roots[found["project"]]).resolve()
        path = (base / found["rel"]).resolve()
        if not path.is_relative_to(base) or not path.is_file():
            logger.warning("auto_open %s: no file %s in the project — dropped", spec.pointer, path)
            continue
        local = VFSPath.from_machine_path(str(path), LOCAL_COMPUTE_NODE)
        pointer = f"{spec.pointer[:found.start()]}{found.group(1)}vfs/{local.abs_path}"
        # Plain JSON, not a DockPointerSpec: the rebased pointer names THIS machine,
        # which is exactly what a declared (travelling) pointer is refused for.
        tabs.append(AutoOpenTab(pointer=tab_pointer_json(spec.viewType, pointer), path=path))
    return tabs


async def open_auto_tabs(process: "AgenticProcess", tabs: list[AutoOpenTab]) -> None:
    """Open ``tabs`` as tabs of the session's Vibe workspace (children of its own tab).

    Each is an ordinary workspace tab, idempotent by identity, so a resumed session gets
    only what is not open yet. The first is SELECTED (shown) only when the session shows
    nothing yet: a resumed session keeps its display, and so does one that starts with a
    page of its own (a Vibe button's)."""
    if not tabs:
        return
    from flow_sdk.builtin.tab import broadcast_tabs_changed, ensure_tab  # noqa: PLC0415
    from flow_sdk.core.display_target import dock_target, resolve_display_target  # noqa: PLC0415

    # The session's own tab FIRST — as the Vibe workspace it is (the frontend's shape: viewType
    # vibe, keyed on the shell hash), so it hosts its children from the start. A child whose
    # parent row does not exist yet is orphaned by the next tab-list read.
    session = f"{process.get_type()}-{process.id}"
    anchor = await ensure_tab(
        json.dumps({"viewType": "vibe", "pointer": session, "tabHash": f"shell|{session}"}),
        target_type=process.get_type(),
        target_id=str(process.id),
        project_id=process.project_id,
    )
    # A resumed session may have explicitly left Vibe. Its configured pages can
    # still open beside it, but must not become children of a non-host.
    nested = anchor.vibe_mode == "on"
    for tab in tabs:
        await ensure_tab(
            workspace_tab_pointer(tab.pointer, session) if nested else tab.pointer,
            project_id=process.project_id, parent_tab_id=anchor.id if nested else None, name=await _tab_name(tab),
        )
    # What a Vibe worker is told is already open (``auto_open_prompt_block``).
    process.context_data = {**(process.context_data or {}), "auto_open": auto_open_commands(tabs)}
    if (process.context_data or {}).get("last_shown"):
        await process.save()
    else:
        first = tabs[0]
        if first.path is not None:
            target = await resolve_display_target(path=str(first.path))
        else:
            target = await dock_target(first.address)
        await process.on_show(target)  # saves
    await broadcast_tabs_changed()


def workspace_tab_pointer(pointer: str, session: str) -> str:
    """``pointer`` as a tab OF the Vibe workspace ``session``: its own row, apart from the same
    thing's top-level tab — the hash the frontend gives a hosted dock (``DockPointer.tabHash``)."""
    from flow_sdk.builtin.tab import _pointer_to_hash  # noqa: PLC0415

    found = json.loads(pointer)
    found["tabHash"] = f"{_pointer_to_hash(pointer)}|@{session}"
    return json.dumps(found)


async def _tab_name(tab: AutoOpenTab) -> str | None:
    """A file is named by its file name, an app by its title; anything else by its view's label."""
    if tab.path is not None:
        return tab.path.name
    found = json.loads(tab.pointer)
    pointer = str(found.get("pointer") or "")
    if found.get("viewType") == "app" and pointer.startswith("micro_app-"):
        from flow_sdk.builtin.faas.micro_app import WebApp  # noqa: PLC0415

        app = await WebApp.get_by_id(pointer.removeprefix("micro_app-"))
        if app is not None:
            return app.title or app.name
    return None


def auto_open_commands(tabs: list[AutoOpenTab]) -> list[str]:
    """The ``flow show`` that reopens each opened tab — what the worker is told
    (``auto_open_prompt_block``), kept on the session as ``context_data.auto_open``."""
    return [shlex.join(["flow", "show", "file", str(tab.path)] if tab.path is not None
                       else ["flow", "show", "view", tab.address]) for tab in tabs]


def auto_open_prompt_block(context_data: dict | None) -> str:
    """The system-prompt lines for a Vibe session that opened with ``auto_open``: what
    is already open, how to reopen it on need, and an alert per entry that failed.
    Empty when the session opened nothing — every other session pays no tokens."""
    data = context_data or {}
    commands = data.get("auto_open") or []
    if not commands:
        return ""
    lines = [
        "# Opened for you at session start",
        "Already open — don't reopen. If one is missing when you need it, run its command:",
        *(f"- `{c}`" for c in commands),
    ]
    for result in data.get("auto_open_results") or []:
        if not result.get("ok", True):
            reason = result.get("detail") or result.get("verdict") or "no detail"
            lines.append(f"⚠ {result.get('entry')} did not open: {reason} — tell the user if it matters.")
    return "\n".join(lines)


# ── ops and wizards: shown at once, repaired in the background ────────────────


@dataclass(frozen=True)
class AutoOpenRun:
    """One entry's background work, reported under ``entry``."""

    entry: str
    op: Optional["ComputeOp"] = None
    wizard: Optional["Wizard"] = None
    #: A plain place: already shown, probed once so its state is on record.
    place: Optional[DockPointerSpec] = None


@dataclass
class AutoOpenPlan:
    """What a session opens with: the places to show NOW (first = active display),
    the background runs, and the entries that name nothing here (already answers)."""

    places: list[DockPointerSpec] = field(default_factory=list)
    runs: list[AutoOpenRun] = field(default_factory=list)
    missing: list[dict] = field(default_factory=list)
    #: Where an op's calls run — the agent's project folder. A repair agent started
    #: anywhere else (the backend's own cwd) would fix the wrong checkout.
    workdir: Optional[Path] = None


def _record(entry: str, answer: "ReturnedValue") -> dict:
    """One entry's answer as ``context_data.auto_open_results`` keeps it."""
    return {
        "entry": entry,
        "exit_code": int(answer.exit_code),
        "ok": answer.ok,
        "verdict": getattr(answer, "verdict", None),
        "detail": answer.detail,
    }


async def find_in_roots(cls: type, type_name: str, name: str, roots: list[str], project: Optional["Project"]):
    """The ``cls`` asset named ``name`` in ``roots`` — the agent's own project and its
    direct context folders, the boundary ``auto_launch`` keeps. On a first open its row
    may not exist yet (the project's first index runs detached), so it is indexed then."""
    from flow_sdk.builtin.project import assets_under_roots  # noqa: PLC0415

    async def lookup():
        hits = assets_under_roots(await cls.get_all({"match": {"name": name}}), roots)
        return hits[0] if hits else None

    found = await lookup()
    if found is None and project is not None:
        await project.index_missing_assets(f"auto_open:{type_name}:{name}", {type_name}, lambda c: c.path.name == name)
        found = await lookup()
    return found


async def plan_auto_open(entries: list, *, roots: list[str], project: Optional["Project"]) -> AutoOpenPlan:
    """Resolve ``auto_open`` entries: what to show now, what to run, what is missing."""
    from flow_sdk.builtin.compute_op import ComputeOp  # noqa: PLC0415
    from flow_sdk.builtin.wizard import Wizard  # noqa: PLC0415
    from flow_sdk.schema.data_spec.auto_open_spec import AutoOpenOp, AutoOpenWizard  # noqa: PLC0415
    from flow_sdk.schema.data_spec.compute_op_spec import NavigateOp  # noqa: PLC0415
    from flow_sdk.schema.data_spec.returned_value_spec import NavigateResult  # noqa: PLC0415

    plan = AutoOpenPlan(
        workdir=Path(project.fs_storage_mount_path) if project is not None and project.fs_storage_mount_path else None
    )
    for entry in entries or []:
        if isinstance(entry, DockPointerSpec):
            plan.places.append(entry)
            plan.runs.append(AutoOpenRun(entry=entry.to_json(), place=entry))
        elif isinstance(entry, AutoOpenOp):
            op = await find_in_roots(ComputeOp, "compute_op", entry.op, roots, project)
            spec = op.spec() if op is not None else None
            if spec is None:
                plan.missing.append(_record(f"op:{entry.op}", NavigateResult.not_found(
                    f"No compute op {entry.op!r} in this agent's project.", verdict="not_found")))
                continue
            if isinstance(spec.exe_data, NavigateOp) and spec.exe_data.target is not None:
                plan.places.append(spec.exe_data.target)
            plan.runs.append(AutoOpenRun(entry=f"op:{entry.op}", op=op))
        elif isinstance(entry, AutoOpenWizard):
            wizard = await find_in_roots(Wizard, "wizard", entry.wizard, roots, project)
            if wizard is None:
                plan.missing.append(_record(f"wizard:{entry.wizard}", NavigateResult.not_found(
                    f"No wizard {entry.wizard!r} in this agent's project.", verdict="not_found")))
                continue
            plan.runs.append(AutoOpenRun(entry=f"wizard:{entry.wizard}", wizard=wizard))
    return plan


async def run_auto_open(process: "AgenticProcess", plan: AutoOpenPlan) -> list[dict]:
    """Run every entry's background work for *process*, in order, and keep the answers
    on the session (``context_data.auto_open_results``). A ``navigate`` op shows its
    place again when a repair made it usable — that is what reloads the display.

    Approved by declaration: the op or wizard lives in the agent's own project (see
    ``find_in_roots``) — the same trust ``auto_launch`` gives that project's agent and
    its auto prompt. Never raises: an entry that breaks is an answer, not a crash.
    """
    from flow_sdk.builtin.tab import broadcast_tabs_changed  # noqa: PLC0415
    from flow_sdk.core.navigate import navigate  # noqa: PLC0415
    from flow_sdk.schema.data_spec.returned_value_spec import ReturnedValue  # noqa: PLC0415

    subject = f"{process.get_type()}-{process.id}"
    results = list(plan.missing)
    for run in plan.runs:
        try:
            if run.op is not None:
                answer = await run.op.run(subject=subject, approved=True, workdir=plan.workdir)
            elif run.wizard is not None:
                # ``display``: a navigate step shows its place in THIS session, not wherever
                # the wizard's own subject would send it.
                answer = await run.wizard.run(approved=True, unattended=True, target=subject, inputs={"display": subject})
            else:
                answer = await navigate(run.place, process=process, show=False)
                if answer.verdict == "not_running" and await _started_its_app(run.place, process.project_id):
                    answer = await navigate(run.place, process=process, show=False)
        except Exception as exc:  # noqa: BLE001 -- one entry cannot stop the others
            logger.warning("auto_open %s failed", run.entry, exc_info=True)
            answer = ReturnedValue.not_yet(f"{run.entry}: {exc}")
        results.append(_record(run.entry, answer))
        logger.info("auto_open %s → %s %s", run.entry, answer.exit_code.name, answer.detail)
    await _keep_results(process, results)
    await broadcast_tabs_changed()
    return results


async def _started_its_app(place, project_id) -> bool:
    """A place that is a dead address on this machine, whose port an app of the session's project
    declares: that app, started.
    This run is in the background, so it can wait for a server to come up."""
    from flow_sdk.core.navigate import start_app_at, web_url_from_pointer  # noqa: PLC0415
    from flow_sdk.schema.data_spec.returned_value_spec import ExitCode  # noqa: PLC0415

    url = web_url_from_pointer(place.pointer) if place.viewType == "web-app" else None
    started = await start_app_at(url, project_id) if url else None
    return started is not None and started[0] is ExitCode.OK


async def _keep_results(process: "AgenticProcess", results: list[dict]) -> None:
    """Write the answers on the freshest row — a normal save, which keeps the display
    keys as ``on_show`` left them (``_preserve_latest_display_pin``)."""
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415

    fresh = await AgenticProcess.get_by_id(process.id) or process
    fresh.context_data = {**(fresh.context_data or {}), "auto_open_results": results}
    await fresh.save()


def start_auto_open(process: "AgenticProcess", plan: AutoOpenPlan) -> "Optional[asyncio.Task]":
    """``run_auto_open`` detached from the request that opened the session: the person
    lands at once, and a repair that takes minutes runs behind them."""
    if not plan.runs and not plan.missing:
        return None
    from flow_sdk.request_context.detached import create_detached_task  # noqa: PLC0415

    return create_detached_task(run_auto_open(process, plan), name=f"auto_open:{process.id}")

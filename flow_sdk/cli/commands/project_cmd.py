"""``flow project ...`` — the working directory's project.

    flow project setup              — walk through every connection and credential it needs
    flow project setup --dry-run    — only list them, and which already hold
    flow project setup --no-ai      — never hand a value to AI Assist
    flow project register <dir>     — make <dir> a project

``setup`` collects what the project needs (``builtin/project_setup``), compiles it into a wizard
held in memory, and runs it HERE with the stock runner: each question is asked on this terminal
(a secret masked), each value is stored through ``flow credentials set``, and a question of a
credential that carries ``setup`` instructions left empty goes to AI Assist — the ``provisioner``
agent answers it (``_assist_at_backend``). Running it again is the resume: whatever holds is skipped.

Exit codes are ``ExitCode``'s: 0 when everything the project needs holds; 1 when something does
not yet (the output says what); 2 when there is no project here.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Optional

import typer
from typing_extensions import Annotated

from flow_sdk.cli.commands._common import EXIT_INVALID_ARG, fail
from flow_sdk.schema.data_spec.project_setup_spec import REQUIREMENT_GAP
from flow_sdk.schema.data_spec.returned_value_spec import ExitCode

if TYPE_CHECKING:
    from flow_sdk.schema.data_spec.compute_op_spec import AskItemSpec
    from flow_sdk.schema.data_spec.project_setup_spec import SetupRequirementSpec

project_app = typer.Typer(
    name="project",
    help="The working directory's project.",
    add_completion=False,
    no_args_is_help=True,
)

EXIT_NOT_YET = int(ExitCode.NOT_YET)

#: Seams a test replaces: how a step's shell command runs, and how an agent op is launched.
#: ``None`` is the runner's own default.
_shell: Optional[Callable[..., Any]] = None
_launch: Optional[Callable[..., Any]] = None


def _read(prompt: str, secret: bool) -> str:
    """One answer from the person at this terminal. A secret is never echoed; a closed stdin is empty.
    The question goes to stderr, so ``--json`` output stays one line."""
    typer.echo("", err=True)
    if secret and sys.stdin.isatty():
        import getpass  # noqa: PLC0415

        try:
            return getpass.getpass(prompt + "\n> ")
        except EOFError:
            return ""
    typer.echo(prompt + "\n> ", nl=False, err=True)
    return (sys.stdin.readline() or "").rstrip("\r\n")


def _read_items(items: "list[AskItemSpec]") -> dict:
    """Everything a run needs, asked at once: one line per item. A confirm takes y; anything else
    takes its value. Left empty, the item is declined."""
    from flow_sdk.core.compute_op import ask  # noqa: PLC0415

    def read(item: "AskItemSpec") -> Any:
        must = " (required)" if item.required else ""
        said = _read(f"{item.prompt}{must}" + (" [y/N]" if item.is_approval else ""), item.secret).strip()
        if item.is_approval:
            return {} if said.lower() in ("y", "yes") else None
        return said or None

    return ask.answer_items(items, read)


async def _answer_questions(stop: asyncio.Event) -> None:
    """The terminal side of every ``ask`` step: take each open question, one at a time, and answer it.

    A late answer (the op already gave up) is refused by ``ask.answer`` — the step reported its own
    timeout, and the next run asks again.
    """
    from flow_sdk.core.compute_op import ask  # noqa: PLC0415

    seen: set[str] = set()
    while not stop.is_set():
        for question in ask.open_questions():
            if question.id in seen:
                continue
            seen.add(question.id)
            if question.items:
                ask.answer(question.id, await asyncio.to_thread(_read_items, question.items))
                continue
            offer = "\n(Leave it empty for AI Assist.)" if question.assist_agent else ""
            value: Any = (await asyncio.to_thread(_read, question.prompt + offer, question.secret)).strip()
            if not value and question.assist_agent:
                typer.echo("AI Assist is working on it…", err=True)
                # The setup's own span from here, as in the app.
                ask.extend(question.id, question.setup_timeout)
                value = await _assist(question)
            ask.answer(question.id, value)
        await asyncio.sleep(0.05)


async def _assist_at_backend(question: Any) -> Any:
    """AI Assist for a question this terminal holds: the agent answers with ``flow ask answer``, which
    reaches the backend — so the same question is raised THERE with its assist started, and what the
    agent answers is this question's answer. Empty when it did not answer (why is said, never a value)."""
    from flow_sdk.core.compute_op import ask  # noqa: PLC0415

    said = await ask.ask_through_backend(
        question.op_name,
        question.prompt,
        question.shape,
        timeout=question.setup_timeout,
        label=question.prompt.splitlines()[0] if question.prompt else question.op_name,
        secret=question.secret,
        file=question.file,
        guide=question.guide,
        assist_agent=question.assist_agent,
        setup_timeout=question.setup_timeout,
        workdir=question.workdir,
        assist_now=True,
    )
    if not said.ok:
        typer.echo(f"AI Assist: {said.detail}", err=True)
        return ""
    return said.value


#: How an empty answer reaches AI Assist — a seam a test replaces.
_assist: Callable[[Any], Any] = _assist_at_backend


def _state(req: "SetupRequirementSpec") -> str:
    if req.kind == REQUIREMENT_GAP:
        return "cannot be set up here"
    if req.satisfied is None:
        return "checked when run"
    if req.satisfied:
        return "ready"
    if req.is_oauth:
        return f"not connected ({req.note})" if req.note else "not connected"
    ways = " or ".join(v.env_var for v in req.missing if v.is_one_of)
    names = ", ".join([v.env_var for v in req.missing if not v.is_one_of] + ([ways] if ways else []))
    return f"missing {names}" if names else "missing"


def _connect_command(req: "SetupRequirementSpec") -> str:
    """The exact command that connects a setup row's sign-in: its provider, group and scopes."""
    need = req.requirement
    provider = (need.name if need is not None else "") or req.provider or req.name
    parts = ["flow connections connect", provider]
    if need is not None and need.group:
        parts.append(f"--group {need.group}")
    parts += [f"--scope {scope}" for scope in (need.scopes if need is not None else [])]
    return " ".join(parts)


def _describe(req: "SetupRequirementSpec") -> dict[str, Any]:
    return {
        "kind": req.kind,
        "credential_kind": req.credential_kind,
        "required": req.required,
        "name": req.name,
        "state": _state(req),
        "used_by": req.used_by,
        "missing": [v.env_var for v in req.missing],
        "ai_setup": bool(req.setup.strip()),
        "note": req.note,
        **({"command": _connect_command(req)} if req.is_oauth else {}),
    }


def _print_plan(requirements: list["SetupRequirementSpec"]) -> None:
    for req in requirements:
        label = "connection" if req.is_oauth else {REQUIREMENT_GAP: "gap", "tool": "tool"}.get(req.kind, "credential")
        users = f"  (for {', '.join(req.used_by)})" if req.used_by else ""
        typer.echo(f"  {label:<10} {req.name:<24} {_state(req)}{users}")
        if req.note:
            typer.echo(f"             {req.note}")
        if req.is_oauth and not req.satisfied:
            typer.echo(f"             {_connect_command(req)}")


def _step_line(label: str, answer: Any, *, asked: bool = False) -> str:
    """One step's outcome. An ask step's value never appears — only whether one was given."""
    if answer is None:
        return f"  ·  {label}: not reached"
    if asked and answer.ok:
        return f"  ✓  {label}: answered" if answer.value else f"  ·  {label}: left empty"
    if answer.ok and not answer.ran:
        return f"  ✓  {label}: already done"
    if answer.ok:
        return f"  ✓  {label}: done"
    return f"  ✗  {label}: {(answer.detail or 'failed').removeprefix(label + ': ')}"


def _requirement_done(req: "SetupRequirementSpec", steps: dict[str, Any]) -> bool:
    """Whether a requirement ended holding: its connect / store / AI step reached the goal."""
    if not req.required:
        return bool(req.satisfied)
    if req.kind == REQUIREMENT_GAP:
        return False
    step = steps.get(req.connect_step if req.is_oauth else f"store-{req.name}")
    return step is not None and step.ok


async def _run(project_id: Optional[str], *, dry_run: bool, ai: bool, as_json: bool, deployment_id: str = "") -> int:
    from flow_sdk.builtin.project import Project  # noqa: PLC0415
    from flow_sdk.builtin.project_setup import collect_requirements, compile_setup  # noqa: PLC0415
    from flow_sdk.core.wizard.runner import Resolved, run_wizard  # noqa: PLC0415

    project = await (Project.get_by_id(project_id) if project_id else Project.find_by_cwd(os.getcwd()))
    if project is None:
        fail(EXIT_INVALID_ARG, "NO_PROJECT", "no project here: cd into a project folder or pass --project")

    requirements = await collect_requirements(project, deployment_id)
    if not as_json:
        typer.echo(f"{project.name or project.id}: {len(requirements)} to set up")
        _print_plan(requirements)
    if dry_run:
        if as_json:
            typer.echo(
                json.dumps(
                    {"ok": True, "project_id": str(project.id), "requirements": [_describe(r) for r in requirements]}
                )
            )
        return int(ExitCode.OK)

    if not deployment_id:
        return await _run_tree(project, requirements, ai=ai, as_json=as_json)

    required = [r for r in requirements if r.required]
    wizard, ops = compile_setup(str(project.id), required, ai=ai, deployment_id=deployment_id)
    steps: dict[str, Any] = {}
    if wizard.steps:

        async def resolve(name: str) -> Optional[Resolved]:
            return Resolved(ops[name], True) if name in ops else None

        async with _terminal_answers() as seams:
            result = await run_wizard(
                wizard,
                activity_path=f"project-setup/{project.id}",
                trusted=True,
                workdir=Path(project.fs_storage_mount_path or os.getcwd()),
                resolve_op=resolve,
                **seams,
            )
        steps = dict(result.steps or {})
        asks = {name for name, op in ops.items() if op.subkind == "ask"}
        if not as_json:
            typer.echo("")
            for step in wizard.steps:
                typer.echo(_step_line(step.display_label, steps.get(step.id), asked=step.id in asks))

    outcome = [{**_describe(r), "done": _requirement_done(r, steps)} for r in requirements]
    left = [o["name"] for o in outcome if o["required"] and not o["done"]]
    ready = not left
    if as_json:
        typer.echo(json.dumps({"ok": ready, "project_id": str(project.id), "requirements": outcome}))
    else:
        typer.echo("")
        typer.echo(
            "Everything is set up." if ready else f"Not set up yet: {', '.join(left)}. Run it again to continue."
        )
    return int(ExitCode.OK if ready else ExitCode.NOT_YET)


@contextlib.asynccontextmanager
async def _terminal_answers():
    """The questions a setup asks are asked on THIS terminal — held here, never at a backend or in a browser
    window — and answered by ``_answer_questions`` while it runs. Yields the test seams (``_shell``/``_launch``)."""
    from flow_sdk.core.compute_op import ask  # noqa: PLC0415

    no_browser = os.environ.get("FLOWPAD_NO_BROWSER")
    os.environ["FLOWPAD_NO_BROWSER"] = "1"
    stop = asyncio.Event()
    answerer = asyncio.create_task(_answer_questions(stop))
    try:
        with ask.answered_here():
            yield {k: v for k, v in (("shell", _shell), ("launch", _launch)) if v is not None}
    finally:
        stop.set()
        answerer.cancel()
        if no_browser is None:
            os.environ.pop("FLOWPAD_NO_BROWSER", None)


async def _run_tree(project, requirements: list, *, ai: bool, as_json: bool) -> int:
    """This computer's setup: the project's whole tree (``core/setup``) — its credentials and connections,
    its sources and their stages, its web apps — each after what it needs, questions on this terminal."""
    from flow_sdk.core.setup import execute_setup  # noqa: PLC0415
    from flow_sdk.core.setup.derive import ProjectTree, requirement_node_id  # noqa: PLC0415

    tree = await ProjectTree(project, ai=ai).load()
    async with _terminal_answers() as seams:
        # The same slot as the app's Set up (``execute_setup`` locks per root, across processes): a CLI run
        # while the app's is going answers "held" instead of setting the same things up twice.
        result = await execute_setup(
            tree.root,
            resolve_node=tree.resolve_node,
            resolve_op=tree.resolve_op,
            approved=True,
            cwd=Path(project.fs_storage_mount_path or os.getcwd()),
            **seams,
        )

    states: dict[str, Any] = {}
    asks = {name for name, op in tree.ops.items() if op.subkind == "ask"}

    def walk(node) -> None:
        """Each node's own steps, the way the one-wizard setup printed them; then its children's."""
        if node.shared or node.id in states:
            return
        states[node.id] = node
        spec = tree.nodes.get(node.id)
        for slot, answers in (("prepare", node.prepare), ("run", node.run)):
            wizard = getattr(spec, slot, None) if spec is not None else None
            if not as_json and wizard is not None:
                steps = dict(answers.steps or {}) if answers is not None else {}
                for step in wizard.steps:
                    typer.echo(_step_line(step.display_label, steps.get(step.id), asked=step.ref in asks))
            if slot == "prepare":
                for child in node.children:
                    walk(child)

    if result.state.value == "held":
        typer.echo(
            result.detail
            if not as_json
            else json.dumps(
                {"ok": False, "project_id": str(project.id), "setup": {"state": "held", "detail": result.detail}}
            )
        )
        return int(ExitCode.NOT_YET)
    if not as_json:
        typer.echo("")
    if result.root is not None:
        walk(result.root)
    outcome = [
        {
            **_describe(r),
            "done": bool(r.satisfied) if not r.required else (
                r.kind != REQUIREMENT_GAP and bool((n := states.get(requirement_node_id(r))) is not None and n.ok)
            ),
        }
        for r in requirements
    ]
    ready = result.ok
    if as_json:
        typer.echo(
            json.dumps(
                {
                    "ok": ready,
                    "project_id": str(project.id),
                    "requirements": outcome,
                    "setup": {"state": result.state.value, "detail": result.detail},
                }
            )
        )
    else:
        left = [o["name"] for o in outcome if not o["done"]] or [result.detail]
        typer.echo("")
        typer.echo(
            "Everything is set up." if ready else f"Not set up yet: {', '.join(left)}. Run it again to continue."
        )
    return int(ExitCode.OK if ready else ExitCode.NOT_YET)


@project_app.command("setup")
def setup_project(
    project: Annotated[
        Optional[str], typer.Option("--project", help="Project id (default: the working directory's).")
    ] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Only list what is needed, and what already holds.")
    ] = False,
    no_ai: Annotated[bool, typer.Option("--no-ai", help="No AI Assist: a value left empty stays missing.")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="One JSON line; no values in it.")] = False,
    deployment: Annotated[
        Optional[str],
        typer.Option("--deployment", help="Set up the values a deployment keeps (default: this computer's)."),
    ] = None,
) -> None:
    """Set up every connection and credential the project needs, one step at a time."""
    code = asyncio.run(_run(project, dry_run=dry_run, ai=not no_ai, as_json=as_json, deployment_id=deployment or ""))
    if code:
        raise typer.Exit(code)


@project_app.command("register")
def register_project(
    folder: Annotated[str, typer.Argument(help="The project's folder.")],
) -> None:
    """Register FOLDER as a Flowpad project, named after it, and print its id; a folder that already is one
    answers that project. Goes through the CLI's gated transport, so it works on a gated instance."""
    from flow_sdk.cli.commands._common import caller_abs_path, discover_port, ok, project_for_path  # noqa: PLC0415

    path = caller_abs_path(folder)
    ok({"project_id": project_for_path(discover_port(), path, create=True), "path": path})


@project_app.command("load")
def load_project_cmd(
    project: Annotated[
        Optional[str], typer.Option("--project", help="Project id (default: the working directory's).")
    ] = None,
    asset: Annotated[str, typer.Option("--asset", help="The app to load, as a TypeId (micro_app-<uuid>).")] = "",
    approve: Annotated[bool, typer.Option("--approve", help="Run owed setup, then load.")] = False,
    wait: Annotated[bool, typer.Option("--wait", help="Follow a running load to its verdict.")] = False,
) -> None:
    """Load a project (or one of its apps) through the same gate as opening it, and print the verdict.

    The verdict carries ``asset_folder`` — the app's own folder — so a caller never builds a backend URL
    to find it. Exit 0 on ``ready``, NOT_YET otherwise."""
    import time  # noqa: PLC0415

    from flow_sdk.cli.commands._common import (  # noqa: PLC0415
        discover_port,
        get_graph_json,
        graph_url,
        ok,
        post_graph_json,
    )
    from flow_sdk.cli.commands.dep_cmd import _project, _refused  # noqa: PLC0415

    port = discover_port(required=True)
    pid = _project(port, project)
    result = (
        post_graph_json(
            graph_url(port, f"project/{pid}/load"), {"approved": approve, "asset": asset}, on_error=_refused
        )
        or {}
    )
    while wait and result.get("state") == "running":
        time.sleep(2)
        state_url = graph_url(port, f"project/{pid}/load-state") + (f"?asset={asset}" if asset else "")
        result = get_graph_json(state_url, on_error=_refused) or result
    if asset and "-" in asset:
        kind, _, uid = asset.partition("-")
        row = get_graph_json(graph_url(port, f"{kind}/{uid}"), on_error=lambda *_: None) or {}
        result["asset_folder"] = row.get("asset_ref")
    if result.get("state") != "ready":
        fail(
            int(ExitCode.NOT_YET),
            str(result.get("state") or "failed").upper(),
            result.get("detail") or "Not ready",
            result,
        )
    ok(result)

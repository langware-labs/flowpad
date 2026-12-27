"""`flow icons check` -- does an icon tag resolve, and are the icon packs here valid?

Runs in-process against the same registry the backend serves: the built-in
packs, the shipped assistant project's packs, and every ``icon_pack`` asset in
the scopes above ``--path`` (default: the current directory). No server needed.

    flow icons check                         # validate the packs this directory can see
    flow icons check acme-vendors.sonos     # ... and these tags must resolve exactly

Exit codes: 0 everything resolves and every pack is clean; 1 otherwise.

`flow icons draft` / `flow icons save` -- the Icon Builder page beside the chat this
runs in: put drawings on it, and save the one that was chosen.

    flow icons draft round-robot.svg speech-robot.svg             # the page shows both
    flow icons draft round-robot.svg --for agent-<id> --tab       # opens the page, for that agent's tab
    flow icons draft --icon brands.slack                          # one Flowpad already has
    flow icons save 2 --to project
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

import typer
from typing_extensions import Annotated

icons_app = typer.Typer(
    name="icons",
    help="Check icon tags and packs; draw an icon for something.",
    add_completion=False,
    no_args_is_help=True,
)


@icons_app.command("check")
def check(
    tags: Annotated[Optional[List[str]], typer.Argument(help="Icon tags that must resolve exactly.")] = None,
    path: Annotated[Path, typer.Option("--path", help="Where to look for icon pack assets (scopes above it).")] = Path("."),
) -> None:
    from flow_sdk.icons.registry import asset_pack_folders, check_tags, icons  # noqa: PLC0415

    icons.add_near(path.resolve())
    failed = False
    for parent in (path.resolve(), *path.resolve().parents):
        for folder in asset_pack_folders(parent):
            problems = icons.problems(folder)
            pack = icons.asset_pack(folder)
            kind = pack.spec.kind if pack is not None and pack.spec is not None else folder.name
            typer.echo(f"{'FAIL' if problems else 'ok  '} pack {kind} ({folder})")
            for problem in problems:
                typer.echo(f"       {problem}")
            failed = failed or bool(problems)
    for tag, problem in check_tags(tags or []).items():
        typer.echo(f"{'FAIL' if problem else 'ok  '} {tag}" + (f": {problem}" if problem else ""))
        failed = failed or bool(problem)
    raise typer.Exit(1 if failed else 0)


@icons_app.command("draft")
def draft(
    drawings: Annotated[
        Optional[List[Path]],
        typer.Argument(help="The drawings, .svg files named for what they show: `round-robot.svg`.", exists=True, dir_okay=False),
    ] = None,
    icon: Annotated[Optional[List[str]], typer.Option("--icon", help="An icon Flowpad has, by its tag: `brands.slack`.")] = None,
    target: Annotated[
        Optional[str],
        typer.Option("--for", help="What the icon is for, a TypeId (`agent-<id>`). Default: what the page is already for."),
    ] = None,
    tab: Annotated[bool, typer.Option("--tab", help="With --for: for the thing's tab, not the thing itself.")] = False,
) -> None:
    """Put drawings, or icons that exist, on the Icon Builder page beside this chat. Saves nothing."""
    drafts = [{"name": file.stem.replace("-", " ").capitalize(), "svg": file.read_text(encoding="utf-8")} for file in drawings or []]
    drafts += [{"name": tag.rsplit(".", 1)[-1].replace("-", " ").capitalize(), "icon": tag} for tag in icon or []]
    said = {"drafts": drafts} if target is None else {"drafts": drafts, "target": target.strip(), "tab": tab}
    _ask_this_chat("icon-drafts", said)


@icons_app.command("save")
def save(
    number: Annotated[int, typer.Argument(help="The number of the icon on the page.")],
    to: Annotated[Optional[str], typer.Option("--to", help="mine | project. Default: the first place the page offers.")] = None,
) -> None:
    """Save one of the page's icons and put it on what it was made for, as its Save button does."""
    _ask_this_chat("icon-save", {"number": number, "to": to})


def _ask_this_chat(action: str, payload: dict) -> None:
    from flow_sdk.cli.commands._common import ok, resolve_process_id  # noqa: PLC0415
    from flow_sdk.cli.commands.record_cmd import _post_action  # noqa: PLC0415

    ok(_post_action(action, f"agentic_process-{resolve_process_id(None)}", payload))

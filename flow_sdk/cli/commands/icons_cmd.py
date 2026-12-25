"""`flow icons check` -- does an icon tag resolve, and are the icon packs here valid?

Runs in-process against the same registry the backend serves: the built-in
packs, the shipped assistant project's packs, and every ``icon_pack`` asset in
the scopes above ``--path`` (default: the current directory). No server needed.

    flow icons check                         # validate the packs this directory can see
    flow icons check acme-vendors.sonos     # ... and these tags must resolve exactly

Exit codes: 0 everything resolves and every pack is clean; 1 otherwise.

`flow icons places` / `flow icons save` -- where an icon made for something can be
saved, and saving it there. These two ask the running Flowpad.

    flow icons places agent-<id>                                  # the default place first
    flow icons save rocket.svg --name rocket --for agent-<id>     # save there, and set it
    flow icons save rocket.svg --name rocket --for agent-<id> --tab --to project
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

import typer
from typing_extensions import Annotated

icons_app = typer.Typer(
    name="icons",
    help="Check icon tags and packs; save an icon somebody made.",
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


_FOR = "What the icon is for, as a TypeId: `agent-<id>`, `micro_app-<id>`, `tag-<id>`, `annotation-<id>` (a quick prompt)."
_TAB = "For the thing's tab, not the thing itself."


@icons_app.command("places")
def places(
    target: Annotated[str, typer.Argument(help=_FOR)],
    tab: Annotated[bool, typer.Option("--tab", help=_TAB)] = False,
) -> None:
    """Where an icon made for this can be saved, the default first. Writes nothing."""
    from flow_sdk.cli.commands._common import ok  # noqa: PLC0415
    from flow_sdk.cli.commands.record_cmd import _post_action  # noqa: PLC0415

    ok(_post_action("icon-places", target.strip(), {"tab": tab}))


@icons_app.command("save")
def save(
    svg: Annotated[Path, typer.Argument(help="The drawing, an .svg file.", exists=True, dir_okay=False)],
    name: Annotated[str, typer.Option("--name", help="What it shows, in a word or two: `paper plane`.")],
    target: Annotated[str, typer.Option("--for", help=_FOR)],
    tab: Annotated[bool, typer.Option("--tab", help=_TAB)] = False,
    to: Annotated[Optional[str], typer.Option("--to", help="mine | project. Default: the first of `flow icons places`.")] = None,
) -> None:
    """Save a drawing as an icon and put it on what it was made for."""
    from flow_sdk.cli.commands._common import ok  # noqa: PLC0415
    from flow_sdk.cli.commands.record_cmd import _post_action  # noqa: PLC0415

    ok(_post_action("icon-save", target.strip(), {"svg": svg.read_text(encoding="utf-8"), "name": name, "to": to, "tab": tab}))

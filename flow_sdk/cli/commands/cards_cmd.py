"""`flow cards` -- typed card blocks in markdown docs, and the tree of index tables over them.

    flow cards check [<root index.md>]       # every table, link and card under the root
    flow cards tree  [<root index.md>]       # the tree, one line per file
    flow cards show  <doc.md>[#<id>]         # a doc's cards (or one), and what links to the doc
    flow cards put   --doc <doc.md> --id <id> --kind <kind> --json '{"field": "value"}'
    flow cards drop  --doc <doc.md> --id <id>

The root defaults to ``./index.md``. Kinds are ``data_schema`` kinds; a bare name a schema of the
project defines works. In-process, no server. Exit codes: 0 done; 1 a problem was found or the write
was refused; 2 bad arguments. See ``flow_sdk/cards/__init__.py``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer
from typing_extensions import Annotated

cards_app = typer.Typer(help="Typed card blocks in markdown docs, and the index tables over them.", no_args_is_help=True)

_Index = Annotated[Optional[Path], typer.Argument(help="The root index.md (default: ./index.md).")]


def _schemas(start: Path) -> Optional[Path]:
    from flow_sdk.assets.project_manifest import project_root_of  # noqa: PLC0415

    return project_root_of(start)


def _short(path: Path) -> str:
    from flow_sdk.lw.collection import short  # noqa: PLC0415

    return short(path)


@cards_app.command("check")
def check(index: _Index = None) -> None:
    """Every table, link and card under the root index."""
    from flow_sdk.cards.tree import walk  # noqa: PLC0415

    root = (index or Path("index.md")).resolve()
    tree = walk(root, _schemas(root))
    for problem in tree.problems:
        typer.echo(str(problem))
    cards = sum(len(n.cards) for n in tree.nodes.values())
    typer.echo(f"{'FAIL' if tree.problems else 'OK'}: {len(tree.nodes)} files, {cards} cards, {len(tree.problems)} problems")
    raise typer.Exit(1 if tree.problems else 0)


@cards_app.command("tree")
def tree_cmd(index: _Index = None) -> None:
    """The tree, one line per file: an index with its row count, a doc with its cards."""
    from flow_sdk.cards.tree import walk  # noqa: PLC0415

    root = (index or Path("index.md")).resolve()
    tree = walk(root, _schemas(root))
    children: dict = {}
    for path, node in tree.nodes.items():
        children.setdefault(node.parent, []).append(path)

    def emit(path: Path, depth: int) -> None:
        node = tree.nodes[path]
        what = f"{len(node.table.rows)} rows" if node.table else ", ".join(f"{c.kind}:{c.id}" for c in node.cards) or "no cards"
        typer.echo(f"{'  ' * depth}{_short(path)}  ({what})")
        for child in children.get(path, []):
            emit(child, depth + 1)

    if root in tree.nodes:
        emit(root, 0)


@cards_app.command("show")
def show(target: Annotated[str, typer.Argument(help="<doc.md> or <doc.md>#<id>")], index: Annotated[Optional[Path], typer.Option("--root")] = None) -> None:
    """A doc's cards (or the one with ``#id``), and the files that link to the doc."""
    from flow_sdk.cards.blocks import parse_cards, render_card  # noqa: PLC0415
    from flow_sdk.cards.tree import walk  # noqa: PLC0415
    from flow_sdk.lw.collection import _read  # noqa: PLC0415

    name, _, card_id = target.partition("#")
    doc = Path(name).resolve()
    if not doc.is_file():
        typer.echo(f"{name} does not exist")
        raise typer.Exit(1)
    schemas = _schemas(doc)
    cards = [c for c in parse_cards(_read(doc)[0], doc, schemas) if not card_id or c.id == card_id]
    if card_id and not cards:
        typer.echo(f"no card has the id '{card_id}' in {name}")
        raise typer.Exit(1)
    for card in cards:
        typer.echo(f"# {_short(doc)}:{card.line}")
        typer.echo(render_card(card.id, card.kind, card.data))
        for problem in card.problems:
            typer.echo(f"  problem: {problem}")
    if index is not None:
        for source in walk(index.resolve(), schemas).backlinks.get(doc, []):
            typer.echo(f"referenced by: {_short(source)}")


@cards_app.command("put")
def put(
    doc: Annotated[Path, typer.Option("--doc")],
    card_id: Annotated[str, typer.Option("--id")],
    kind: Annotated[str, typer.Option("--kind")],
    body: Annotated[str, typer.Option("--json", help="The kind's fields, as a JSON object.")],
) -> None:
    """Write one card: replace the card with that id, or add it at the end of the doc."""
    from flow_sdk.cards.blocks import put_card  # noqa: PLC0415

    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        typer.echo(f"--json is not valid JSON: {exc}")
        raise typer.Exit(2) from exc
    if not isinstance(data, dict):
        typer.echo("--json must be an object")
        raise typer.Exit(2)
    problems = put_card(doc, card_id, kind, data, _schemas(doc.resolve()))
    for problem in problems:
        typer.echo(str(problem))
    typer.echo("refused" if problems else f"wrote {card_id} in {_short(doc.resolve())}")
    raise typer.Exit(1 if problems else 0)


@cards_app.command("drop")
def drop(doc: Annotated[Path, typer.Option("--doc")], card_id: Annotated[str, typer.Option("--id")]) -> None:
    """Delete one card from a doc."""
    from flow_sdk.cards.blocks import drop_card  # noqa: PLC0415

    problems = drop_card(doc, card_id)
    for problem in problems:
        typer.echo(str(problem))
    raise typer.Exit(1 if problems else 0)

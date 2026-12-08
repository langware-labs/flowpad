"""The tree a root ``index.md`` makes: every row link followed, every card read, every problem found.

* A row's first-cell link points to a child: a doc of cards, or a folder (its ``index.md``).
* Every markdown file under the root's folder is reached from the root exactly once.
* A card's field naming a ``.md`` path is a cross-link: it must resolve, and it is a backlink of
  its target ("referenced by"). Cross-links do not count as "reached" — the tree is the folders.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from flow_sdk.cards.blocks import Card, parse_cards
from flow_sdk.cards.table import Table, read_table
from flow_sdk.lw.collection import Problem, _read

INDEX = "index.md"


@dataclass
class Node:
    path: Path
    parent: Optional[Path]
    table: Optional[Table] = None  # an index
    cards: list[Card] = field(default_factory=list)  # a doc


@dataclass
class Tree:
    root: Path
    nodes: dict[Path, Node] = field(default_factory=dict)
    backlinks: dict[Path, list[Path]] = field(default_factory=dict)  # target -> files naming it
    problems: list[Problem] = field(default_factory=list)


def resolve(target: str, base: Path) -> Optional[Path]:
    """A relative link from the file at ``base`` -> the markdown file it names; None for a web link
    or an anchor. A folder means its ``index.md``."""
    target = target.split("#", 1)[0]
    if not target or "://" in target or target.startswith("mailto:"):
        return None
    path = (base.parent / target).resolve()
    return path / INDEX if path.is_dir() or not path.suffix else path


def _md_values(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value] if value.split("#", 1)[0].endswith(".md") and "://" not in value else []
    if isinstance(value, list):
        return [v for item in value for v in _md_values(item)]
    if isinstance(value, dict):
        return [v for item in value.values() for v in _md_values(item)]
    return []


def walk(root_index: Path, schemas: Optional[Path] = None) -> Tree:
    """Read the tree under ``root_index``. ``schemas`` is where project ``data_schema`` kinds live."""
    root_index = Path(root_index).resolve()
    tree = Tree(root_index)
    queue: deque[tuple[Path, Optional[Path]]] = deque([(root_index, None)])
    while queue:
        path, parent = queue.popleft()
        if path in tree.nodes:
            tree.problems.append(Problem(parent or path, 1, f"{path.name} is reached twice; a file has one parent"))
            continue
        if not path.is_file():
            tree.problems.append(Problem(parent or path, 1, f"links to {path}, which does not exist"))
            continue
        text, _ = _read(path)
        node = Node(path, parent)
        tree.nodes[path] = node
        if path.name == INDEX:
            node.table = read_table(text)
            tree.problems += [Problem(path, line, msg) for line, msg in node.table.problems]
            if not node.table.line:
                tree.problems.append(Problem(path, 1, "an index holds one table; none found"))
            for row in node.table.rows:
                child = resolve(row.link[1], path) if row.link else None
                if child is not None:
                    tree.backlinks.setdefault(child, []).append(path)
                    queue.append((child, path))
        else:
            node.cards = parse_cards(text, path, schemas)
            tree.problems += [Problem(path, c.line, f"card {c.id or '?'}: {p}") for c in node.cards for p in c.problems]
    for node in list(tree.nodes.values()):
        for card in node.cards:
            for value in _md_values(card.data):
                target = resolve(value, node.path)
                if target is None:
                    continue
                if not target.is_file():
                    tree.problems.append(Problem(node.path, card.line, f"card {card.id}: links to {value}, which does not exist"))
                else:
                    tree.backlinks.setdefault(target, []).append(node.path)
    folder = root_index.parent
    for md in sorted(folder.rglob("*.md")):
        if md.resolve() not in tree.nodes and not any(part.startswith(".") for part in md.relative_to(folder).parts):
            tree.problems.append(Problem(md, 1, "not reached from the root index"))
    return tree

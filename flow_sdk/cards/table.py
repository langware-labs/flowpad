"""The one table of an ``index.md``, read strictly (GitHub-flavored, one line per row)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

#: The divider under the header: cells of dashes, each with an optional ``:`` at either end.
_DIVIDER = re.compile(r"^\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?$")
#: A markdown link: ``[text](target)``. The target is the part a row points to.
_LINK = re.compile(r"\[([^\]]*)\]\(([^)\s]+)\)")


@dataclass
class Row:
    line: int  # 1-based line in the file
    cells: list[str]
    link: Optional[tuple[str, str]] = None  # (text, target) of the first cell's link


@dataclass
class Table:
    line: int = 0  # the header's line; 0 when the file holds no table
    header: list[str] = field(default_factory=list)
    rows: list[Row] = field(default_factory=list)
    problems: list[tuple[int, str]] = field(default_factory=list)


#: A backslash escape CommonMark allows: any ASCII punctuation. Editors write them (``not\\_supported``).
_ESCAPE = re.compile(r"\\([!-/:-@\[-`{-~])")
#: What an editor writes for an empty cell.
_EMPTY = {"<br>", "<br/>", "<br />"}


def _cell(raw: str) -> str:
    """A cell's text as it reads: escapes undone, an editor's ``<br />`` placeholder read as empty.
    A link keeps its markup, so its target can still be read."""
    text = raw.strip()
    return "" if text in _EMPTY else _ESCAPE.sub(r"\1", text)


def split_row(line: str) -> list[str]:
    """The cells of one table line: outer pipes dropped, cells trimmed and read (``_cell``)."""
    body = line.strip()
    body = body[1:] if body.startswith("|") else body
    body = body[:-1] if body.endswith("|") and not body.endswith("\\|") else body
    return [_cell(cell) for cell in re.split(r"(?<!\\)\|", body)]


def link_of(cell: str) -> Optional[tuple[str, str]]:
    found = _LINK.search(cell)
    return (found.group(1), found.group(2)) if found else None


def read_table(text: str) -> Table:
    """The file's table. A row with too few or too many cells, and a second table, are problems —
    GitHub would pad or drop them silently."""
    lines = text.split("\n")
    table = Table()
    i = 0
    while i < len(lines) - 1:
        if lines[i].lstrip().startswith("|") and _DIVIDER.match(lines[i + 1].strip()):
            if table.line:
                table.problems.append((i + 1, "a second table; an index holds exactly one"))
                break
            table.line, table.header = i + 1, split_row(lines[i])
            i += 2
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                cells = split_row(lines[i])
                if len(cells) != len(table.header):
                    table.problems.append((i + 1, f"{len(cells)} cells; the header has {len(table.header)}"))
                table.rows.append(Row(i + 1, cells, link_of(cells[0]) if cells else None))
                i += 1
            continue
        i += 1
    return table

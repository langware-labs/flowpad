"""Filesystem contracts independent of application entities."""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from flow_sdk.schema.data_spec.skill_spec import SkillSpec

_WIKI_LINK_RE = re.compile(r"\[\[([^\]]+)\]\]")


def _extract_wiki_links(body: str) -> list[str]:
    """Extract [[wiki link]] inner text from markdown body.

    Returns the raw inner text — for ``[[target|alias]]`` this is
    ``target|alias``. Downstream callers (resolver/wiki) split the alias.
    """
    return [m.group(1).strip() for m in _WIKI_LINK_RE.finditer(body) if m.group(1).strip()]


_DIR_TO_ASSET_TYPE: dict[str, str] = {
    "workflows": "workflow",
    "skills": "skill",
    "agents": "subagent",
    "memory": "memory",
    "docs": "doc",
    "templates": "template",
}


def _derive(data: dict, root: Path, header_raw: dict, *, titled: bool) -> None:
    """The facts a markdown file's PATH and BODY carry that its frontmatter does
    not: the asset type (from the parent directory), the title (the stem), the
    name, the wiki-links scraped from the body, and the folder containment the
    wiki tree renders from."""
    if not data.get("asset_type"):
        data["asset_type"] = "skill" if root.name == SkillSpec.main_file else _DIR_TO_ASSET_TYPE.get(root.parent.name, "doc")
    if titled:
        data["title"] = data.get("title") or root.stem
        body = data.get("body") or ""
        links = _extract_wiki_links(body) if body else []
        links.extend(data.get("links") or [])
        data["links"] = links
    data["name"] = data.get("title") or root.stem
    try:
        data["parent_path"] = str(root.resolve().parent)
    except OSError:
        pass


_HEADING_RE = re.compile(r"^# +(.+?)(?: +#+)? *$", re.MULTILINE)


def _in_words(title: str) -> str:
    """A title as it reads in a list: ``[[link]]`` as its words, a tag as its last part, like the editor draws them."""
    from flow_sdk.tags.grammar import to_tag  # noqa: PLC0415

    def words(link: re.Match[str]) -> str:
        name, _, alias = link.group(1).partition("|")
        return alias.strip() or (name.rpartition(".")[2] if to_tag(name) == name else name.strip())

    return _WIKI_LINK_RE.sub(words, title)


def statement_doc_of(body: str, root: Path) -> dict:
    """What the doc's row keeps about its ``statements`` blocks (``StatementDocSpec``). Always a value, never
    None: a None is dropped on the way to the row, and a doc whose last block was removed would keep it."""
    from flow_sdk.schema.data_spec.lw_spec import STATEMENTS  # noqa: PLC0415
    from flow_sdk.schema.data_spec.statement_doc_spec import (  # noqa: PLC0415
        StatementBlockSummarySpec,
        StatementDocSpec,
    )

    blocks = []
    if STATEMENTS in body:  # most docs stop here, unparsed
        from flow_sdk.lw.blocks import parse_blocks  # noqa: PLC0415

        try:
            for block in parse_blocks(body, root):
                if block.kind == STATEMENTS:
                    basis = Counter(statement.basis or "unmarked" for statement in block.items)
                    blocks.append(StatementBlockSummarySpec(tag=block.tag, **basis))
        except ValueError:  # YAML the reader cannot build (a date like 2026-99-99) never costs the doc its row
            blocks.append(StatementBlockSummarySpec())
    heading = _HEADING_RE.search(body) if blocks else None
    return StatementDocSpec(heading=_in_words(heading.group(1)) if heading else "", blocks=blocks).model_dump()


def derive_markdown(data: dict, root: Path, header_raw: dict) -> None:
    _derive(data, root, header_raw, titled=True)
    data["statement_doc"] = statement_doc_of(data.get("body") or "", root)


def derive_claude_md(data: dict, root: Path, header_raw: dict) -> None:
    _derive(data, root, header_raw, titled=False)

"""Tag binding readers — the carriers ARE the edge store.

One reader per carrier, each returning ALL bindings (optionally filtered to a
tag subtree). Consumed by both the context route (``flow tag get``) and
the tag graph projection, so the derivation logic lives exactly once.

Carriers:
* an entity's ``tags`` field — ANY type (a doc's and a skill's come from the
  file header, every other type's from the row; see ``Entity.set_tags``)
* a doc's statement blocks, each with its own ``tag`` (``Docs.statement_doc``)
* source-file ``tag`` capsules — filesystem scan under a root
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator, Optional

from flow_sdk.tags.definitions import definitions, ontologies, rows_of, uses
from flow_sdk.tags.grammar import normalize_tag, tag_is_within, to_tags

_CAPSULE_MARKER = "flowpad:capsule tag"
_MAX_SCAN_FILE_BYTES = 2_000_000


def _matched(tags: object, name: Optional[str]) -> list[str]:
    valid = sorted(to_tags(tags))
    if name is None:
        return valid
    return [t for t in valid if tag_is_within(t, name)]


async def _tagged_rows(*, only_type: Optional[str] = None) -> list[tuple[str, str, dict[str, Any]]]:
    """Every row that carries a tag, in ONE scan — ``[(type, id, data), ...]``."""
    rows = await rows_of(
        "SELECT type, id, data FROM entities WHERE (json_array_length(json_extract(data, '$.tags')) > 0"
        " OR json_array_length(json_extract(data, '$.statement_doc.blocks')) > 0)"
        + (" AND type = :only_type" if only_type else ""), **({"only_type": only_type} if only_type else {}))
    out: list[tuple[str, str, dict[str, Any]]] = []
    for row_type, row_id, raw in rows:
        try:
            out.append((row_type, row_id, raw if isinstance(raw, dict) else json.loads(raw or "{}")))
        except (TypeError, ValueError):
            continue
    return out


def _binding(row_type: str, row_id: str, data: dict[str, Any], name: Optional[str]) -> Optional[dict[str, Any]]:
    blocks = (data.get("statement_doc") or {}).get("blocks") or []
    matched = _matched([*to_tags(data.get("tags")), *(block["tag"] for block in blocks)], name)
    if not matched:
        return None
    binding = {
        "type": row_type,
        "id": row_id,
        "title": data.get("title") or data.get("name") or "",
        "asset_ref": data.get("asset_ref") or "",
        "project_id": data.get("project_id"),
        "tags": matched,
    }
    if blocks:
        from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

        binding |= {"shown_as": SchemaRegistry.shown_type(row_type, data), "statement_doc": data["statement_doc"]}
    return binding


def _by_title(bindings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(bindings, key=lambda b: (b["type"], b["title"], b["id"]))


async def all_doc_bindings(name: Optional[str] = None) -> list[dict[str, Any]]:
    """Markdown docs carrying a tag (optionally within ``name``), each with its
    stored ``body`` — what ``flow tag get`` summarises."""
    out = []
    for row_type, row_id, data in await _tagged_rows(only_type="markdown"):
        binding = _binding(row_type, row_id, data, name)
        if binding is not None:
            out.append({**binding, "body": data.get("body")})
    return _by_title(out)


async def all_entity_bindings(
    name: Optional[str] = None, *, include_assets: bool = True
) -> dict[str, list[dict[str, Any]]]:
    """The defined tags and every tagged entity — ``{tags, entities}``.

    A tag is under the name a view of all projects shows; ``full`` is the one it is defined by.
    Tree-only projections pass ``include_assets=False`` to read the definitions only.
    """
    defined = (await definitions()).everywhere(await ontologies())
    tags = [
        {"name": tag_name, "full": row["name"], "system": bool(row.get("system")),
         **{key: row.get(key) for key in ("id", "title", "description", "color", "icon_key", "status")}}
        for tag_name, row in defined.items()
    ]
    rows = await _tagged_rows() if include_assets else []
    found = [binding for row in rows if row[0] != "tag" and (binding := _binding(*row, name)) is not None]
    return {"tags": tags, "entities": _by_title(found)}


def _read_blocks(docs: list[dict[str, Any]]) -> list[tuple[dict[str, Any], Any]]:
    """The valid ``statements`` blocks of each doc, read from its file: ``[(doc, block spec), ...]``."""
    from flow_sdk.lw.blocks import parse_blocks  # noqa: PLC0415
    from flow_sdk.schema.data_spec.lw_spec import STATEMENTS  # noqa: PLC0415

    found = []
    for doc in docs:
        path = Path(doc["asset_ref"])
        try:
            blocks = parse_blocks(path.read_text(encoding="utf-8", errors="replace"), path)
        except (OSError, ValueError):  # gone since it was indexed, or YAML the reader cannot build
            continue
        found += [(doc, block.spec) for block in blocks if block.kind == STATEMENTS and block.spec]
    return found


async def project_blocks(project_id: Optional[str]) -> tuple[list[Any], list[str]]:
    """Every ``statements`` block of one project (``PlacedBlockSpec``), and the ``depends_on`` tags that lead nowhere.

    The index says which docs hold blocks; what they say is read from the files, so a link just saved counts
    before its doc is indexed again. A link may name a block or a doc's own tag. One to another project
    (``--<ns>--``) is not looked up here, so it is never called missing.
    """
    import asyncio  # noqa: PLC0415

    from flow_sdk.schema.data_spec.statement_doc_spec import PlacedBlockSpec  # noqa: PLC0415
    from flow_sdk.tags.grammar import split_namespace  # noqa: PLC0415

    docs = [doc for doc in await all_doc_bindings() if doc["project_id"] == project_id]
    placed = await asyncio.to_thread(_read_blocks, [doc for doc in docs if doc.get("statement_doc")])
    # A doc's row also lists its blocks' tags, as they were when it was indexed: only its own tags count.
    known = {spec.tag for _, spec in placed}
    for doc in docs:
        known.update(set(doc["tags"]) - {block["tag"] for block in (doc.get("statement_doc") or {}).get("blocks", [])})
    links = {tag for _, spec in placed for tag in spec.depends_on}
    return (
        [
            PlacedBlockSpec(doc_id=doc["id"], doc_title=doc["statement_doc"].get("heading") or doc["title"], block=spec)
            for doc, spec in placed
        ],
        sorted(tag for tag in links - known if not split_namespace(tag)[0]),
    )


async def tag_names(*, mentioned_in: Optional[str] = None) -> list[str]:
    """Every tag name worth suggesting where a person classifies something: the ones in
    use and the ones a person blessed. The shipped system vocabulary is left out — it is
    mostly event names (``entity.created``), which nobody tags a thing with.

    ``mentioned_in``: the names ``[[name]]`` means as a tag in a doc of that project. A page of the project with
    the same name wins, so its name is left out."""
    world = await ontologies()
    defined = (await definitions()).everywhere(world)
    used = {name for counts in (await uses(world)).values() for name in counts}
    names = sorted(used | {name for name, row in defined.items() if not row.get("system")})
    if not mentioned_in:
        return names
    from flow_sdk.wiki.service import page_words  # noqa: PLC0415

    pages = await page_words(mentioned_in, names)
    return [name for name in names if name not in pages]


def files_with_notes(root: Path, name: str = "") -> Iterator[Path]:
    """The source files under ``root`` with a ``tag`` note (and, anywhere in them, ``name``): never an ignored one,
    nor one over 2 MB."""
    from flow_sdk.capsules.line_comment import COMMENT_LEADERS  # noqa: PLC0415
    from flow_sdk.fs_store.gitignore import FlowIgnore, is_ignored_below  # noqa: PLC0415
    from flow_sdk.fs_store.indexer.walk import gitignore_walk  # noqa: PLC0415
    from flow_sdk.utils.git import _run_git  # noqa: PLC0415

    if not root.is_dir():
        return
    if (root / ".git").exists():  # git reads a big checkout in a fraction of what walking it takes
        found = _run_git(["git", "grep", "-l", "-z", "-i", "--untracked", "-F", "--all-match", "-e", _CAPSULE_MARKER,
                          *(["-e", name] if name else []), "--", *(f":(icase)*{end}" for end in COMMENT_LEADERS)], str(root))
        if found.returncode in (0, 1):
            ignored = FlowIgnore()
            for path in (root / rel for rel in found.stdout.split("\0") if rel):
                if not is_ignored_below(path, False, [], root) and not ignored.excludes(path, False) and _small(path):
                    yield path
            return
    for _dir, _subdirs, files in gitignore_walk(root):
        for path in files:
            if path.suffix.casefold() in COMMENT_LEADERS and _small(path):
                try:
                    content = path.read_bytes().lower()
                except OSError:
                    continue
                if _CAPSULE_MARKER.encode() in content and name.encode() in content:
                    yield path


def _small(path: Path) -> bool:
    try:
        return path.stat().st_size <= _MAX_SCAN_FILE_BYTES
    except OSError:
        return False


def scan_code_capsules(root: Path, name: Optional[str] = None) -> list[dict[str, Any]]:
    """Source files under ``root`` carrying ``tag`` capsules (optionally
    filtered to tags within ``name``).
    Returns ``[{path, line, tags: {name: one_liner}}]`` (path root-relative).

    ONE ENTRY PER BLOCK, not per file: ``tag`` is a repeatable capsule name, so
    a test module annotates each test it carries a breadcrumb for and every
    block reports its own marker line.
    """
    from flow_sdk.capsules.line_comment import LineCommentCapsule  # noqa: PLC0415

    out: list[dict[str, Any]] = []
    for path in files_with_notes(root):
        try:
            blocks = LineCommentCapsule(path).read_all("tag")
        except Exception:  # noqa: BLE001 — a malformed capsule never breaks reads
            continue
        for block in blocks:
            bindings = block.data.data.get("tags")
            if not isinstance(bindings, dict):
                continue
            matched: dict[str, Any] = {}
            for raw_tag, one_liner in sorted(bindings.items()):
                if not isinstance(raw_tag, str):
                    continue
                try:
                    tag = normalize_tag(raw_tag)
                except (TypeError, ValueError):
                    continue
                if name is None or tag_is_within(tag, name):
                    matched[tag] = one_liner
            if matched:
                out.append({"path": str(path.relative_to(root)), "line": block.line, "tags": matched})
    out.sort(key=lambda item: (item["path"], item["line"]))
    return out


async def tag_mentions(tag_id: str) -> list[Any]:
    """Wiki backlinks pointing at a blessed tag. Best-effort: mentions are
    garnish, never load-bearing, so an indexing hiccup returns nothing rather
    than failing the caller."""
    from flow_sdk.wiki import backlinks  # noqa: PLC0415

    try:
        return await backlinks("tag", tag_id)
    except Exception:  # noqa: BLE001
        return []

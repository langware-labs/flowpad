"""The places a tag's name is kept. Counting where a tag is used and renaming it walk the same carriers, so what
a person is told and what changes cannot differ.

Here: the ``tags`` of any item, the text of a doc, and the notes in source code. The places of the Stream Inbox
(messages, automations, the classifier) are in ``stream_inbox/tag_carriers.py``.
"""

from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable, Iterable, Optional

from flow_sdk.capsules.atomic import atomic_write, capsule_lock
from flow_sdk.tags.definitions import Ontologies, bare, rows_of
from flow_sdk.tags.doc_text import rewrite_doc, rewrite_notes
from flow_sdk.tags.ontology import TagMove, TagOntology


@dataclass(frozen=True)
class TagPlace:
    """One thing that keeps the name."""

    kind: str  # an entity type, ``message``, ``automation``, ``code`` or ``setting``
    id: str
    at: TagOntology
    #: The file to change, when the name is in one: files are changed after every row is, one by one, and a
    #: failure names it.
    path: str = ""
    #: Why it cannot be changed; a rename with such a place is refused.
    locked: str = ""
    #: False = it follows along, but is not a use a person would count.
    counted: bool = True
    #: The mentions here that lead to a page of that name, not to the tag.
    pages: frozenset[str] = frozenset()


class TagCarrier:
    """One kind of place: ``find`` where ``move`` reaches, and ``rewrite`` one of them."""

    async def find(self, move: TagMove, world: Ontologies) -> list[TagPlace]:
        raise NotImplementedError

    async def rewrite(self, place: TagPlace, move: TagMove) -> None:
        """Raises ``OSError`` or ``ValueError`` when the place cannot be changed."""
        raise NotImplementedError


def moved(names: Iterable[str], move: TagMove, at: TagOntology) -> list[str]:
    return list(dict.fromkeys(move.written(name, at) for name in names))


@lru_cache(maxsize=1)
def header_types() -> tuple[str, ...]:
    """The types whose tags live in the header of their markdown file: a doc, a skill, an agent."""
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    return tuple(
        name for name in SchemaRegistry.get_all_types()
        if (info := SchemaRegistry.get(name)) and (spec := getattr(info, "asset_spec", None))
        and not info.owns_main_ref and "tags" in spec.model_fields
    )


class ItemTags(TagCarrier):
    """The ``tags`` a row keeps: a chart's, a session's, and a doc's or a task's that has no file yet."""

    async def find(self, move: TagMove, world: Ontologies) -> list[TagPlace]:
        rows = await rows_of(
            "SELECT DISTINCT e.type, e.id, json_extract(e.data, '$.project_id'), json_extract(e.data, '$.asset_ref'), j.value"
            " FROM entities e, json_each(e.data, '$.tags') j WHERE json_array_length(e.data, '$.tags') > 0"
            " AND e.type NOT IN ('tag', 'flow_message') AND instr(j.value, :name) > 0", name=bare(move.old))
        found = {}
        for kind, row_id, project_id, ref, name in rows:
            at = world.get(row_id if kind == "project" else project_id)
            if at is not None and not (ref and kind in header_types()) and move.reaches(name, at):
                found[row_id] = TagPlace(kind, row_id, at)
        return list(found.values())

    async def rewrite(self, place: TagPlace, move: TagMove) -> None:
        from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

        item = await SchemaRegistry.get_entity_cls(place.kind).get_by_id(place.id)
        if item is not None:
            item.tags = moved(item.tags, move, place.at)
            await item.save()


def _change_file(path: Path, change: Callable[[str], str]) -> None:
    with capsule_lock(path):
        before = path.read_bytes().decode("utf-8")
        after = change(before)
        if after != before:
            atomic_write(path, after.encode("utf-8"))


async def _pages(project_id: Optional[str], words: set[str]) -> frozenset[str]:
    """Those of ``words`` a mention leads to a page with, not to the tag."""
    if not words:
        return frozenset()
    if project_id:
        from flow_sdk.wiki.service import page_words  # noqa: PLC0415

        return frozenset(await page_words(project_id, sorted(words)))
    from flow_sdk.wiki.store import get_async_default_store  # noqa: PLC0415

    store = get_async_default_store()
    return frozenset([word for word in words
                      if any(kind != "tag" for kind, _ in await store.find_entities_by_uname_or_name(word))])


class DocText(TagCarrier):
    """A doc's text: its header, its statement blocks and its ``[[mentions]]``."""

    async def find(self, move: TagMove, world: Ontologies) -> list[TagPlace]:
        owner = next((at for at in world.values() if at.owns(move.old)), None)
        types = header_types()
        rows = await rows_of(
            "SELECT type, id, json_extract(data, '$.project_id'), json_extract(data, '$.asset_ref'),"
            " json_extract(data, '$.tags') FROM entities"
            f" WHERE type IN ({', '.join(repr(name) for name in types)})"
            " AND NOT COALESCE(json_extract(data, '$.system'), 0)")
        docs = [(kind, row_id, at, ref, json.loads(tags or "[]")) for kind, row_id, project_id, ref, tags in rows
                if ref and (at := world.get(project_id)) and move.spelled(at)]
        read = await asyncio.to_thread(self._holding, docs, move)
        words = {bare(name) for _place, _text, mentions in read for name in mentions}
        pages = await _pages(owner.project_id if owner else None, words)
        pages |= {owner.full(word) for word in pages} if owner else set()
        return [
            TagPlace(place.kind, place.id, place.at, place.path, pages=pages)
            for place, text, _mentions in read
            if self._names(text, move, place.at, pages)
        ]

    @staticmethod
    def _names(text: str, move: TagMove, at: TagOntology, pages: frozenset[str] = frozenset()) -> set[str]:
        """The tags in ``text`` that ``move`` reaches."""
        seen: set[str] = set()
        rewrite_doc(text, lambda name: seen.add(name) or name, pages=pages)
        return {name for name in seen if move.reaches(name, at)}

    def _holding(self, docs: list[tuple], move: TagMove) -> list[tuple[TagPlace, str, set[str]]]:
        """The docs with the name in their text, each with the text and the names in it that ``move`` reaches."""
        from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

        found = []
        for kind, row_id, at, ref, tags in docs:
            path = SchemaRegistry.get(kind).layout_of(Path(ref)).body
            try:
                text = path.read_text(encoding="utf-8") if path else ""
            except (OSError, UnicodeDecodeError):  # gone since it was indexed, or not text
                continue
            # The row knows a tag the header spells loosely: ``Meeting Notes`` is ``meeting-notes``.
            maybe = move.spelled(at) in text.lower() or any(move.reaches(name, at) for name in tags)
            if maybe and (names := self._names(text, move, at)):
                found.append((TagPlace(kind, row_id, at, str(path)), text, names))
        return found

    async def rewrite(self, place: TagPlace, move: TagMove) -> None:
        def change(text: str) -> str:
            return rewrite_doc(text, lambda name: move.written(name, place.at), pages=place.pages)

        await asyncio.to_thread(_change_file, Path(place.path), change)


class CodeNotes(TagCarrier):
    """The ``flowpad:capsule tag`` notes in a project's source files."""

    async def find(self, move: TagMove, world: Ontologies) -> list[TagPlace]:
        # Code is always in a project, so a name with no namespace there is that project's, never the person's own.
        projects = [at for at in world.values() if at.ns and at.root and move.spelled(at)]
        with ThreadPoolExecutor(8) as pool:
            loop = asyncio.get_running_loop()
            found = await asyncio.gather(*(loop.run_in_executor(pool, self._in, at, move) for at in projects))
        return [place for places in found for place in places]

    @staticmethod
    def _in(at: TagOntology, move: TagMove) -> list[TagPlace]:
        from flow_sdk.capsules.line_comment import COMMENT_LEADERS  # noqa: PLC0415

        places = []
        for path in _files_with_notes(Path(at.root), move.spelled(at)):
            if path.suffix.casefold() not in COMMENT_LEADERS:
                continue
            names: set[str] = set()
            try:
                rewrite_notes(path.read_text(encoding="utf-8"), lambda name: names.add(name) or name)
            except (OSError, UnicodeDecodeError):
                continue
            if any(move.reaches(name, at) for name in names):
                places.append(TagPlace("code", str(path), at, str(path)))
        return places

    async def rewrite(self, place: TagPlace, move: TagMove) -> None:
        def change(text: str) -> str:
            return rewrite_notes(text, lambda name: move.written(name, place.at))

        await asyncio.to_thread(_change_file, Path(place.path), change)


def _files_with_notes(root: Path, name: str) -> list[Path]:
    """The files under ``root`` that hold a tag note and, anywhere, ``name``."""
    from flow_sdk.fs_store.indexer.walk import gitignore_walk  # noqa: PLC0415
    from flow_sdk.utils.git import _run_git  # noqa: PLC0415

    if not root.is_dir():
        return []
    if (root / ".git").exists():  # git reads a big checkout in a fraction of what walking it takes
        found = _run_git(["git", "grep", "-l", "-z", "--untracked", "-F", "--all-match",
                          "-e", "flowpad:capsule tag", "-e", name], str(root))
        if found.returncode in (0, 1):
            return [root / name for name in found.stdout.split("\0") if name]
    marked = []
    for _dir, _subdirs, files in gitignore_walk(root):
        for path in files:
            try:
                content = path.read_bytes()
                if b"flowpad:capsule tag" in content and name.encode() in content:
                    marked.append(path)
            except OSError:
                continue
    return marked


async def reindex(places: Iterable[TagPlace]) -> None:
    """The docs just changed, read again, so their rows and links say the new name."""
    from flow_sdk.fs_store.reindex import reindex_paths  # noqa: PLC0415

    paths = [place.path for place in places if place.path and place.kind in header_types()]
    if paths:
        await reindex_paths(paths, mint=False)

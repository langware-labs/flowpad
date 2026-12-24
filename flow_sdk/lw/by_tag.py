"""A tag's block in one project, found and written by the tag alone: the caller names no doc.

What the ``tag`` entity's statement actions run (``flow_sdk/builtin/tag.py``). The writes are
``collection.put`` and ``collection.remove``, as for ``flow tag put|drop``; this adds which doc, a new doc
when no doc carries the tag, and the refusal of a write made on an older version of the doc."""

from __future__ import annotations

from pathlib import Path
from typing import NamedTuple, Optional

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.assets.document import DocumentConflict, content_revision
from flow_sdk.assets.frontmatter import merge_frontmatter
from flow_sdk.lw.blocks import Block, parse_blocks
from flow_sdk.lw.collection import Problem, docs_in, load, put, remove
from flow_sdk.schema.data_spec.lw_spec import ExceptionSpec, StatementSpec


class TagDoc(NamedTuple):
    """The doc that carries a tag, and the tag's block when the doc holds one."""

    path: Path
    revision: str
    block: Optional[Block]


class TagWrite(NamedTuple):
    path: Path
    problems: list[Problem]
    #: Each exception the old block held and the new one does not, with its statement.
    removed: list[tuple[StatementSpec, ExceptionSpec]]


def find_doc(project: Path, tag: str) -> Optional[Path]:
    """The doc in the project's lw that holds the tag's block, else the one whose header lists the tag."""
    collection = load(docs_in(project))
    block = collection.by_tag().get(tag)
    return block.path if block else collection.doc_tags.get(tag)


def read_doc(path: Path, tag: str) -> TagDoc:
    data = path.read_bytes()
    text = data.decode("utf-8", errors="replace").replace("\r\n", "\n")
    return TagDoc(path, content_revision(data), next((b for b in parse_blocks(text, path) if b.tag == tag), None))


def put_block(
    project: Path, tag: str, kind: str, body: dict, *, title: str, expected_revision: Optional[str]
) -> TagWrite:
    """``put`` into the doc that carries the tag, or into a new one in the project's ``docs``.
    ``expected_revision`` None says the caller read that no doc carries the tag. Raises
    ``DocumentConflict`` when what the caller read is no longer so."""
    # Picked before the lookup: a doc another writer creates in between is then met at this path, as a conflict.
    new_doc = _free_path(project.resolve() / "docs", tag)
    doc = _expected_doc(project, tag, expected_revision)
    removed: list[tuple[StatementSpec, ExceptionSpec]] = []
    if doc is None:
        starting_text = merge_frontmatter(f"# {title}\n", {"id": mint_uuid(), "title": title})
        problems = put(new_doc, kind, tag, body, docs_in(project), starting_text=starting_text)
    else:
        problems = put(doc, kind, tag, body, docs_in(project), removed, expected_revision=expected_revision)
    return TagWrite(doc or new_doc, problems, removed)


def drop_block(project: Path, tag: str, *, expected_revision: Optional[str]) -> TagWrite:
    """``remove`` from the doc that carries the tag. Raises ``DocumentConflict`` as ``put_block`` does."""
    doc = _expected_doc(project, tag, expected_revision)
    if doc is None:
        problems = [Problem(docs_in(project), 1, f"no doc carries the tag '{tag}'")]
    else:
        problems = remove(doc, tag, docs_in(project), expected_revision=expected_revision)
    return TagWrite(doc or docs_in(project), problems, [])


def _expected_doc(project: Path, tag: str, expected_revision: Optional[str]) -> Optional[Path]:
    """The tag's doc, when there being one (or none) is what the caller read."""
    doc = find_doc(project, tag)
    if (doc is None) != (expected_revision is None):
        raise DocumentConflict(doc or docs_in(project), content_revision(doc.read_bytes()) if doc else None)
    return doc


def _free_path(folder: Path, tag: str) -> Path:
    """``<tag>.md``, or ``<tag>-2.md`` and on when another doc has that name."""
    path, number = folder / f"{tag}.md", 2
    while path.exists():
        path, number = folder / f"{tag}-{number}.md", number + 1
    return path

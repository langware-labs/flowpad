"""Doc folders: which one owns a file, and the document files under a root — shared by
the markdown indexer and the asset routes.
"""
from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from pathlib import Path

from flow_sdk.assets.scanning import is_in_doc_dir
from flow_sdk.fs_store.gitignore import _WALK_IGNORED
from flow_sdk.instance_settings import get_instance_settings


def owning_doc_dir(target: Path) -> Path | None:
    """The docs folder that owns the resolved path ``target``, or None.

    Tried in this order: the user's and the assistant's docs, a ``docs`` folder at most two levels
    inside a Claude project, the same inside the server's cwd, a folder in ``FLOWPAD_DOC_DIRS``;
    within a kind the outermost wins. Runs once per indexed file on the event loop, so it looks at
    the file's own ancestors only: listing the docs folders of every project takes seconds.
    """
    from flow_sdk.config import flowpad_assistant_project_root  # noqa: PLC0415

    lineage = [*reversed(target.parents), target]

    def named(folders: Iterable[Path]) -> Path | None:
        return next((folder for folder in (f.resolve() for f in folders) if folder in lineage), None)

    def inside(is_root: Callable[[Path], bool]) -> Path | None:
        for docs in (folder for folder in lineage if folder == folder.parent / "docs"):
            above = docs.parent
            if is_root(docs) or is_root(above) or (above.name not in _WALK_IGNORED and is_root(above.parent)):
                return docs
        return None

    return (
        named([get_instance_settings().user_docs_dir, flowpad_assistant_project_root() / "docs"])
        or inside(_is_claude_project)
        or inside(lambda folder: folder == Path.cwd())
        or named(Path(extra.strip()) for extra in os.environ.get("FLOWPAD_DOC_DIRS", "").split(":") if extra.strip())
    )


def _is_claude_project(folder: Path) -> bool:
    """Whether Claude has run in ``folder`` and scans take it (not a temp or protected one)."""
    from flow_sdk.assets.types.claude_project_path import encode_claude_project_dir  # noqa: PLC0415
    from flow_sdk.fs_store.path_utils import is_indexable_project_folder  # noqa: PLC0415

    sessions = get_instance_settings().claude_projects_dir / encode_claude_project_dir(folder)
    # Not Path.is_dir: that one raises on a name too long for the file system.
    return os.path.isdir(sessions) and is_indexable_project_folder(folder)


# The Documents tree lists markdown and the read-only document files
# (DOCUMENT_FILE: .docx / .txt) of the same docs folders.
def _doc_tree_exts() -> tuple[str, ...]:
    from flow_sdk.assets.types.document_file import DOCUMENT_FILE_EXTS  # noqa: PLC0415

    return (".md", *DOCUMENT_FILE_EXTS)


def walk_markdown_files(root: Path, under: str | None = None) -> list[str]:
    """Recursively collect the document files (``.md``, ``.docx``, ``.txt``) under
    ``root``'s doc folders, honoring ``.gitignore``.

    Only files inside a ``docs``/``doc`` folder count (see :func:`is_in_doc_dir`)
    — or every file, when ``root`` is itself one. Returns sorted relative POSIX
    paths from ``root``. Delegates to the shared :func:`gitignore_walk`
    (:mod:`flow_sdk.fs_store.indexer.walk`): ``_WALK_IGNORED`` fast-path,
    ``.claude/`` force-include, nested ``.gitignore`` stack (monotonic across
    nested files — a child ``!`` re-include of something an ancestor
    ``.gitignore`` ignored is NOT honored; negation within a single file
    works). Symlinked directories are not followed; unreadable directories
    are skipped, never fatal.

    ``under`` (a folder relative to ``root``) lists only that subtree — the same
    files the full walk lists there, without walking the rest of ``root``: what
    a change in one folder needs. A folder that is missing, outside ``root`` or
    ignored lists nothing.
    """
    from flow_sdk.fs_store.indexer.walk import gitignore_walk  # noqa: PLC0415

    try:
        root = root.resolve()
        top = (root / under).resolve() if under else root
    except OSError:
        return []

    exts = _doc_tree_exts()
    out = [
        f.relative_to(root).as_posix()
        for dir_path, _subdirs, files in (gitignore_walk(root) if top == root else _walk_below(root, top))
        if is_in_doc_dir(dir_path, root)
        for f in files
        if f.name.lower().endswith(exts)
    ]
    out.sort()
    return out


def _walk_below(root: Path, top: Path):
    """``gitignore_walk(root)``, for the folder ``top`` inside it only: the same rules decide,
    the ``.gitignore`` files above ``top`` included, so what they exclude is never entered."""
    from flow_sdk.fs_store.gitignore import (  # noqa: PLC0415
        FlowIgnore,
        is_ignored,
        load_gitignore_stack,
        push_gitignore,
    )
    from flow_sdk.fs_store.indexer.walk import walk_entries  # noqa: PLC0415

    if not top.is_dir() or root not in top.parents:
        return
    above = load_gitignore_stack(root)
    for folder in [*reversed([p for p in top.parents if root in p.parents]), top]:
        if is_ignored(folder, True, above, root):
            return
        if folder != top:  # top's own file is the walk's to read
            push_gitignore(above, folder)
    flow = FlowIgnore()
    for dir_path, subdirs, files, _error in walk_entries(
        top, gitignore=True, include_files=True,
        skip=lambda path, is_dir, stack: is_ignored(path, is_dir, above + stack, root, flow),
    ):
        yield dir_path, subdirs, files

"""Doc directory discovery — shared by markdown indexer and asset routes.

Lifted from the old ``markdown_record.py`` so consumers can resolve the
doc-search dirs without instantiating any Record subclass.
"""
from __future__ import annotations

import functools
import os
import stat
import time
from pathlib import Path

from flow_sdk.assets.scanning import is_in_doc_dir
from flow_sdk.fs_store.gitignore import _WALK_IGNORED
from flow_sdk.instance_settings import get_instance_settings

_DOCS_WALK_MAX_DEPTH = 3


def _find_docs_subdirs(root: Path) -> list[Path]:
    """All directories named 'docs' under root, capped at _DOCS_WALK_MAX_DEPTH.

    Pruned at the LAST level that can match, not one past it: ``os.walk`` lists
    a directory before yielding it, so clearing ``dirnames`` only once inside a
    too-deep directory still lists every one of them. On a Flowpad instance
    dir (a Claude project whenever a session ran there) that is each
    ``records/<type>/<id>`` home — 77,815 listings and 5s for the 234 that can
    hold a ``docs`` dir. The first markdown indexed pays it while its batch
    holds the SQLite writer lock, so every other writer waited it out.
    """
    found: list[Path] = []
    root_depth = len(root.parts)
    try:
        for dirpath, dirnames, _ in os.walk(root, topdown=True):
            p = Path(dirpath)
            if p.name == "docs":
                found.append(p)
            if len(p.parts) - root_depth >= _DOCS_WALK_MAX_DEPTH - 1:
                dirnames.clear()
                continue
            dirnames[:] = [d for d in dirnames if d not in _WALK_IGNORED]
    except PermissionError:
        pass
    return found


# A directory's mtime is only as fine as its filesystem's clock (1s on HFS+, 2s on
# FAT). One changed inside that window may change again without its mtime moving,
# so a listing taken that soon after a change is never reused.
_COARSE_MTIME_NS = 2_000_000_000

# ``(stamp, names)`` of the last Claude projects listing — see ``_claude_project_names``.
_project_names: tuple[tuple, tuple[str, ...]] | None = None


def _claude_project_names(proj_dir: Path) -> tuple[str, ...]:
    """Sorted entry names of the Claude projects dir, re-listed only when it changed.

    ``doc_search_dirs`` is asked once per indexed markdown file, and its
    fingerprint used to LIST this directory every time: 412 entries per file,
    82,400 for a 200-file index run. Adding, removing or renaming an entry moves
    the directory's own mtime, so one ``stat`` answers "is the last listing still
    right" — the names, and so the fingerprint, are exactly what a fresh listing
    would give. Nothing is kept on a clock: every call stats.
    """
    global _project_names
    try:
        st = os.stat(proj_dir)
        if not stat.S_ISDIR(st.st_mode):
            return ()
        stamp = (str(proj_dir), st.st_dev, st.st_ino, st.st_mtime_ns)
        cached = _project_names
        if cached is not None and cached[0] == stamp:
            return cached[1]
        names = tuple(sorted(os.listdir(proj_dir)))
    except OSError:
        return ()
    if time.time_ns() - st.st_mtime_ns > _COARSE_MTIME_NS:
        _project_names = (stamp, names)
    return names


def _fingerprint() -> tuple:
    try:
        projects = _claude_project_names(get_instance_settings().claude_projects_dir)
    except OSError:
        projects = ()
    return (os.getcwd(), os.environ.get("FLOWPAD_DOC_DIRS", ""), projects)


@functools.lru_cache(maxsize=4)
def _doc_search_dirs_cached(_fp: tuple) -> tuple[Path, ...]:
    dirs: list[Path] = []
    seen: set[Path] = set()

    def _add(p: Path) -> None:
        try:
            rp = p.resolve()
        except OSError:
            return
        if rp in seen or not rp.is_dir():
            return
        seen.add(rp)
        dirs.append(rp)

    _add(get_instance_settings().user_docs_dir)

    try:
        from flow_sdk.config import flowpad_assistant_project_root
        _add(flowpad_assistant_project_root() / "docs")
    except Exception:
        pass

    try:
        from flow_sdk.fs_store.indexer.functions._claude_projects import iter_claude_project_paths
        for real in iter_claude_project_paths():
            for d in _find_docs_subdirs(real):
                _add(d)
            _add(real / "docs")
            _add(real / ".claude" / "docs")
    except Exception:
        pass

    _add(Path(os.getcwd()) / "docs")
    _add(Path(os.getcwd()) / ".claude" / "docs")
    for d in _find_docs_subdirs(Path(os.getcwd())):
        _add(d)

    for extra in os.environ.get("FLOWPAD_DOC_DIRS", "").split(":"):
        if extra.strip():
            _add(Path(extra.strip()))

    return tuple(dirs)


def doc_search_dirs() -> tuple[Path, ...]:
    """Return resolved doc search directories. Memoised on an input fingerprint."""
    return _doc_search_dirs_cached(_fingerprint())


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

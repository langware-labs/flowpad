"""Project-scope folder walker — gitignore-aware DFS that emits FOLDER refs.

Registered on REAL_PROJECT_CWD and CWD_ROOT. Fires once per project root and
delegates the tree walk to the shared :func:`gitignore_walk`
(:mod:`flow_sdk.fs_store.indexer.walk`), which honors (in order):

  1. ``_FORCE_INCLUDE`` — ``.claude/`` is always traversed.
  2. ``_WALK_IGNORED`` — hardcoded basename denylist (``.git``, ``node_modules``,
     build/cache dirs). Pruned without parsing any .gitignore.
  3. ``.gitignore`` stack — when ``opts.gitignore`` is True. Specs are pushed
     as the walker enters a directory containing one, popped on the way out.

With ``opts.gitignore=False`` the walk is a pure pass-through (legacy
behavior: even the denylist is skipped; only symlink/unreadable dirs drop).

Emits one ``FSRef(record_type=FOLDER, parent=<root_node>)`` per surviving
directory (including the root itself). FOLDER is a transient scaffold type —
no record_cls registered, never persisted. Downstream functions register
on FOLDER and filter by predicate (e.g. ``markdown_in_folder_fn``).
"""

from __future__ import annotations

from pathlib import Path

from flow_sdk.assets.placement import AGENTIC_ASSETS_DIR
from flow_sdk.fs_store.fs_ref import FSRef
from flow_sdk.fs_store.gitignore import FlowIgnore, GitignoreStack, is_ignored
from flow_sdk.fs_store.indexer.index_function import IndexerOptions
from flow_sdk.fs_store.indexer.walk import walk_entries
from flow_sdk.fs_store.record_types import RecordType


def project_folder_walker_fn(
    nodes: list[FSRef], opts: IndexerOptions,
) -> list[FSRef]:
    """Walk each project root, emit one FOLDER FSRef per surviving directory."""
    import os  # noqa: PLC0415

    from flow_sdk.fs_store.indexer.special_folders import (  # noqa: PLC0415
        FolderKind,
        classify_special_folder,
        mark_denied,
    )

    out: list[FSRef] = []
    for node in nodes:
        root_path = Path(node.path)
        if not root_path.is_dir():
            continue
        # A protected-folder root only reaches here when it was explicitly
        # allowed / opened. The FIRST real read is where macOS shows its prompt;
        # if the user clicks "Don't Allow", the read raises EPERM. Detect that
        # once, mark the folder ``denied`` (so we never re-read → never re-prompt),
        # and skip — instead of letting gitignore_walk swallow it silently and
        # re-prompt on every future scan.
        _sf = classify_special_folder(root_path)
        if _sf is not None and _sf.kind is FolderKind.TRISTATE:
            try:
                with os.scandir(root_path) as _it:
                    next(_it, None)
            except PermissionError:
                mark_denied(root_path)
                continue
            except OSError:
                continue
        staged = _stage1_folders(node, root_path, opts)
        if staged is not None:
            out.extend(staged)
            continue
        # ``agentic-assets/`` belongs to ``repo_assets_fn`` (all REPO types, any depth); skipping it avoids
        # fanning tens of thousands of asset folders out to FOLDER walkers that do not own them.
        if opts.gitignore:
            flow = FlowIgnore()

            def skip(path: Path, is_dir: bool, stack: GitignoreStack) -> bool:
                return (is_dir and path.name == AGENTIC_ASSETS_DIR) or is_ignored(
                    path, is_dir, stack, root_path, flow
                )
        else:
            def skip(path: Path, is_dir: bool, _stack: GitignoreStack) -> bool:
                return is_dir and path.name == AGENTIC_ASSETS_DIR
        for dir_path, _subdirs, _files, _error in walk_entries(
            root_path,
            gitignore=opts.gitignore,
            include_files=False,
            skip=skip,
        ):
            out.append(FSRef(dir_path, record_type=RecordType.FOLDER, parent=node, resolved=True))
    return out


def _stage1_folders(node: FSRef, root_path: Path, opts: IndexerOptions) -> list[FSRef] | None:
    """The same FOLDER refs from the diskio stage-1 scan, or None to walk in-process
    (``stage1_items`` answers None whenever Python would do the work).

    One request answers both the walk AND every per-folder declared scan, so each
    FOLDER ref carries what was found in it (``FSRef.stage1_scan``) and ``layout_walker``
    reads that instead of scanning the folder again.
    """
    from flow_sdk.diskio.contract import WalkEntry  # noqa: PLC0415
    from flow_sdk.diskio.python.declared_scanner import folder_scan_specs  # noqa: PLC0415
    from flow_sdk.diskio.stage1 import stage1_items  # noqa: PLC0415

    # Only the folder-rooted walks: root-kind scans stay with their own walkers.
    items = stage1_items(str(root_path), gitignore=opts.gitignore, denylist=opts.gitignore,
                         file_exts=(), specs=folder_scan_specs())
    if items is None:
        return None
    out: list[FSRef] = []
    skip_current = False
    for item in items:
        if isinstance(item, WalkEntry):
            # Below the root only: a project may itself sit inside an asset folder.
            if AGENTIC_ASSETS_DIR in Path(item.dir).relative_to(root_path).parts:
                skip_current = True
                continue
            skip_current = False
            ref = FSRef(item.dir, record_type=RecordType.FOLDER, parent=node, resolved=True)
            ref.stage1_scan = _NOTHING_FOUND
            out.append(ref)
        elif not skip_current and out:
            ref = out[-1]
            if ref.stage1_scan is _NOTHING_FOUND:
                ref.stage1_scan = {}
            ref.stage1_scan.setdefault(item.type_name or "", []).append(item)
    return out


#: Shared by every folder the scan found nothing in — almost all of them.
_NOTHING_FOUND: dict = {}

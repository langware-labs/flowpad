"""Filesystem candidate walks and diagnostics, without index scheduling or records."""
from __future__ import annotations

import logging
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

from flow_sdk.assets.layout import File, Folder, Layout, LayoutKind
from flow_sdk.assets.placement import AGENTIC_ASSETS_DIR, mount_matches, scan_mounts
from flow_sdk.schema.data_spec import DataSpec

logger = logging.getLogger(__name__)


def _is_link(entry: Path | os.DirEntry) -> bool:
    """A symlink or, on Windows, any other reparse point (a junction is not a symlink): a path through
    one still has to be resolved."""
    if entry.is_symlink():
        return True
    if os.name != "nt":
        return False
    try:
        info = entry.stat(follow_symlinks=False) if isinstance(entry, os.DirEntry) else os.lstat(entry)
    except OSError:
        return True
    return bool(info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _has_document(path: str, info: TypeInfo, result: AssetScanResult) -> bool:
    """Whether the file *path* is there. A folder that cannot be read is reported, not skipped in silence."""
    try:
        found = stat.S_ISREG(os.stat(path).st_mode)
    except (FileNotFoundError, NotADirectoryError):
        found = False
    except OSError as error:
        result.issues.append(AssetScanIssue(path=Path(path).parent, message=str(error), type_name=info.type_name))
        found = False
    return found

if TYPE_CHECKING:
    from flow_sdk.assets.asset import Asset
    from flow_sdk.fs_store.schema_registry import TypeInfo


@dataclass(frozen=True)
class AssetCandidate:
    path: Path
    type_name: str
    layout: Layout
    traversal_parent: Path | None = None
    included: bool = True
    asset: Asset | None = None
    is_resolved: bool = False


class AssetScanIssue(DataSpec):
    """One thing the scan could not read. A value that travels, so a spec.

    Was a bare ``@dataclass``: it rode inside ``AssetCatalog`` (a ``DataSpec``)
    and so made its container unable to say what it looks like.
    """

    path: Path
    message: str
    type_name: str | None = None
    #: The retired main document (``agent.md``) this folder still carries instead of its current one.
    retired: str | None = None


@dataclass
class AssetScanResult:
    candidates: list[AssetCandidate] = field(default_factory=list)
    issues: list[AssetScanIssue] = field(default_factory=list)

    @property
    def assets(self) -> list[Asset]:
        return [candidate.asset for candidate in self.candidates if candidate.asset is not None]


def classify_candidate(path: Path, info: TypeInfo, *, parent: Path | None = None,
                       included: bool = True) -> AssetCandidate | None:
    layout = info.layout_of(path, verify=True)
    if layout.kind is LayoutKind.NONE:
        return None
    return AssetCandidate(layout.root, info.type_name, layout, parent, included)


# Folder names whose markdown is a project's documentation. Project markdown is
# indexed ONLY under one of these — a README, CHANGELOG or a stray note at the
# project root or inside ``src/`` is code-adjacent text, not a document.
DOC_DIR_NAMES = frozenset({"docs", "doc"})
#: A directory's POSIX link count when it has no subdirectories ('.' and its parent entry).
LEAF_DIR_LINK_COUNT = 2


def is_in_doc_dir(folder: Path, root: Path | None = None) -> bool:
    """True when ``folder`` is a ``docs``/``doc`` dir or lies under one.

    Only the segments from ``root`` down count (``root`` itself included), so a
    project checked out under ``~/doc/`` doesn't make every folder in it a docs
    folder. With no ``root`` every segment of ``folder`` counts.
    """
    parts = folder.parts
    if root is not None:
        try:
            parts = (root.name, *folder.relative_to(root).parts)
        except ValueError:
            pass
    return any(part.lower() in DOC_DIR_NAMES for part in parts)


def is_appledouble(name: str) -> bool:
    return name.startswith("._")


def first_seen(seen: set[str], path: Path, *, resolve: bool = False) -> bool:
    key = str(path.resolve()) if resolve else os.path.normcase(str(path))
    if key in seen:
        return False
    seen.add(key)
    return True


def directory_candidates(mount: Path, shape: File | Folder, *, recursive: bool) -> list[Path]:
    """The entries a scan considers under *mount*.

    Listed through the extended-length form (a no-op off Windows): a shipped asset nested deep inside the
    install (the smart-navigator dataset's nested data_specs did) passes Windows' 260-char MAX_PATH, and ``listdir``
    fails there although ``is_dir`` succeeds. A folder that still cannot be read is skipped, not raised:
    one unreadable folder used to abort the whole system-assets index, so no data driver loaded at all.
    """
    from flow_sdk.assets.materialize import extended_length_path  # noqa: PLC0415

    if not mount.is_dir():
        return []
    try:
        if recursive:
            pattern = f"*{shape.ext}" if isinstance(shape, File) else "*"
            return sorted(mount.rglob(pattern))
        if isinstance(shape, File):
            if shape.names:
                allowed = {n.lower() for n in shape.names}
                return sorted(
                    mount / name
                    for name in os.listdir(extended_length_path(mount))
                    if name.lower() in allowed
                )
            exts = shape.exts
            return sorted(
                mount / name
                for name in os.listdir(extended_length_path(mount))
                if name.lower().endswith(exts)
            )
        return sorted(mount / name for name in os.listdir(extended_length_path(mount)))
    except OSError as exc:
        logger.warning("asset scan: cannot read %s, skipping it: %s", mount, exc)
        return []


def scan_declared(info: TypeInfo, root: Path, root_type: str) -> AssetScanResult:
    result = AssetScanResult()
    seen: set[str] = set()
    shape = info.shape

    def emit(path: Path, *, resolve: bool = False) -> bool:
        candidate = classify_candidate(path, info, parent=root)
        if candidate is None:
            return False
        if first_seen(seen, candidate.path, resolve=resolve):
            result.candidates.append(candidate)
        return True

    def under_mount(path: Path) -> bool:
        return any(mount_matches(path.parent.parts, Path(mount).parts) for mount in info.scan_mounts)

    for walk in info.walk:
        if root_type not in walk.roots:
            continue
        if walk.anywhere:
            if isinstance(shape, Folder) and shape.main and root.name.lower() != shape.main.lower():
                # ``Path.is_file``, not ``os.path.isfile``: a folder this user cannot enter raises
                # its EACCES to the caller instead of reading as a folder without the document.
                if not (root / shape.main).is_file():
                    continue
            entries = [root] if isinstance(shape, Folder) else directory_candidates(root, shape, recursive=False)
            for entry in entries:
                if not is_appledouble(entry.name) and not under_mount(entry):
                    emit(entry)
            continue
        for mount in walk.mounts or scan_mounts(*info._resolved_layout):
            mounts = sorted(p for p in root.glob(mount) if p.is_dir()) if "*" in mount else [root / mount]
            for directory in mounts:
                try:
                    entries = directory_candidates(directory, shape, recursive=walk.recursive)
                except OSError as error:
                    result.issues.append(AssetScanIssue(path=directory, message=str(error), type_name=info.type_name))
                    continue
                for entry in entries:
                    if is_appledouble(entry.name):
                        continue
                    if (not emit(entry, resolve=directory.is_symlink()) and not walk.recursive
                            and isinstance(shape, Folder) and not entry.name.startswith(".") and entry.is_dir()):
                        result.issues.append(AssetScanIssue(
                            path=entry,
                            message=f"directory in {directory.name}/ without {shape.main}",
                            type_name=info.type_name,
                        ))
    return result


@dataclass(frozen=True)
class FamilyScan:
    """One ``agentic-assets/<family>/`` folder being read."""

    family: Path
    info: TypeInfo
    parent: Path
    included: bool
    #: The family's path holds no link, so an entry that is none either needs no ``resolve``.
    is_resolved: bool
    result: AssetScanResult
    #: Reads the assets nested under an asset folder.
    walk_into: Callable[[Path], None]


def _report_retired_document(scan: FamilyScan, folder: Path, retired: str) -> None:
    info = scan.info
    scan.result.issues.append(AssetScanIssue(
        path=folder,
        message=f"{retired} is a retired {info.type_name} document; run {info.retired_migration}",
        type_name=info.type_name, retired=retired))


def _add_candidate(scan: FamilyScan, candidate: AssetCandidate, listed: Path | os.DirEntry) -> None:
    if scan.is_resolved and not _is_link(listed) and candidate.path == Path(listed):
        candidate = replace(candidate, is_resolved=True)
    scan.result.candidates.append(candidate)
    if candidate.layout.kind is LayoutKind.FOLDER:
        scan.walk_into(candidate.path)


def _is_leaf_folder(entry: os.DirEntry) -> bool:
    """Whether the link count of the folder *entry* proves it has no subfolder, read from its inode alone.

    False means unknown: a link, Windows, or a filesystem that does not count subfolders (btrfs and merged
    overlay folders report 1, macOS counts files too)."""
    is_leaf = False
    if os.name == "posix" and not _is_link(entry):
        try:
            is_leaf = entry.stat(follow_symlinks=False).st_nlink == LEAF_DIR_LINK_COUNT
        except OSError:
            is_leaf = False
    return is_leaf


def _may_hold_assets(entry: os.DirEntry) -> bool:
    """Whether the folder *entry* can have an ``agentic-assets/`` of its own, so a leaf is not asked.

    A symlinked agentic-assets/ adds no link, so it is asked for by name."""
    return not _is_leaf_folder(entry) or os.path.islink(os.path.join(entry.path, AGENTIC_ASSETS_DIR))


def _scan_listed_folder(scan: FamilyScan, shape: Folder, entry: os.DirEntry) -> None:
    # An excluded folder is read only for the assets nested in it. Looking for a symlinked agentic-assets/
    # in a leaf would read every such folder from the disk, so only a scan that includes the family does.
    if not scan.included and _is_leaf_folder(entry):
        return
    info = scan.info
    layout = shape.locate_entry(entry, lambda document: _has_document(document, info, scan.result))
    if layout.kind is LayoutKind.NONE:
        retired = next((name for name in info.retired_mains
                        if _has_document(os.path.join(entry.path, name), info, scan.result)), None)
        if retired is not None:
            _report_retired_document(scan, Path(entry.path), retired)
        return
    scan.result.candidates.append(AssetCandidate(layout.root, info.type_name, layout, scan.parent, scan.included,
                                                 is_resolved=scan.is_resolved and not _is_link(entry)))
    if _may_hold_assets(entry):
        scan.walk_into(layout.root)


def _scan_listed_family(scan: FamilyScan, shape: Folder) -> None:
    """The fast path for a family of folders with a main document: one ``os.scandir`` answers what each
    entry is, so a subfolder costs no stat beyond its document's."""
    try:
        with os.scandir(scan.family) as listing:
            entries = sorted(listing, key=lambda e: e.name)
    except OSError as error:
        scan.result.issues.append(AssetScanIssue(path=scan.family, message=str(error), type_name=scan.info.type_name))
        return
    main_lower = shape.main.lower()
    for entry in entries:
        try:
            is_subfolder = entry.is_dir() and entry.name.lower() != main_lower
        except OSError:
            continue
        if is_subfolder:
            _scan_listed_folder(scan, shape, entry)
            continue
        candidate = classify_candidate(Path(entry.path), scan.info, parent=scan.parent, included=scan.included)
        if candidate is not None:
            _add_candidate(scan, candidate, entry)


def _scan_family(scan: FamilyScan) -> None:
    """Any other family: each entry is asked through its type's own layout."""
    info = scan.info
    try:
        entries = [scan.family] if info.singleton else sorted(scan.family.iterdir())
    except OSError as error:
        scan.result.issues.append(AssetScanIssue(path=scan.family, message=str(error), type_name=info.type_name))
        return
    for entry in entries:
        candidate = classify_candidate(entry, info, parent=scan.parent, included=scan.included)
        if candidate is None:
            retired = next((name for name in info.retired_mains if (entry / name).is_file()), None)
            if retired is not None and entry.is_dir():
                _report_retired_document(scan, entry, retired)
            continue
        ported = next(((name, how) for name, how in info.retired_files if (candidate.path / name).is_file()), None)
        if ported is not None:
            scan.result.issues.append(AssetScanIssue(
                path=candidate.path,
                message=f"{ported[0]} belongs to a retired {info.type_name} runtime — {ported[1]}",
                type_name=info.type_name, retired=ported[0]))
            continue
        _add_candidate(scan, candidate, entry)


def scan_repo_tree(root: Path, infos: dict[str, TypeInfo], *, types: set[str] | None = None) -> AssetScanResult:
    result = AssetScanResult()
    renamed = {old: info for info in infos.values() for old in info.retired_families}

    def scan(container: Path, parent: Path, ancestors: frozenset[Path]) -> None:
        directory = container / AGENTIC_ASSETS_DIR
        if not os.path.isdir(directory):
            return
        resolved = container.resolve()
        if resolved in ancestors:
            return
        ancestry = ancestors | {resolved}
        dir_resolved = (resolved == container) and not _is_link(directory)
        try:
            families = sorted(directory.iterdir())
        except OSError as error:
            result.issues.append(AssetScanIssue(path=directory, message=str(error)))
            return
        for family in families:
            if only is not None and container == root and family.name != only:
                continue
            info = infos.get(family.name)
            if info is None and family.name in renamed and family.is_dir():
                now = renamed[family.name]
                result.issues.append(AssetScanIssue(
                    path=family, type_name=now.type_name,
                    message=f"{family.name}/ is a retired family name and is not read: rename it to "
                            f"{now.family}/ and each {family.name}.json in it to {now.family}.json "
                            f'(with "type": "{now.type_name}")'))
                continue
            if info is None or not family.is_dir():
                continue
            family_scan = FamilyScan(
                family, info, parent,
                included=types is None or info.type_name in types,
                is_resolved=dir_resolved and not _is_link(family),
                result=result,
                walk_into=lambda nested: scan(nested, nested, ancestry),
            )
            shape = info.shape
            if not info.singleton and isinstance(shape, Folder) and shape.main and not info.retired_files:
                _scan_listed_family(family_scan, shape)
            else:
                _scan_family(family_scan)
    # A root that IS the assets folder, or one family folder in it, is read from its
    # container: `<container>/agentic-assets/<family>/<entry>` is the only shape there is.
    # What it finds still hangs under the root the caller named (``traversal_parent``).
    only: str | None = None
    given = root
    if root.name == AGENTIC_ASSETS_DIR:
        root = root.parent
    elif root.parent.name == AGENTIC_ASSETS_DIR and (root.name in infos or root.name in renamed):
        only, root = root.name, root.parent.parent
    scan(root, given, frozenset())
    return result

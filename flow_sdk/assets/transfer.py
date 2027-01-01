"""Portable asset bundle byte operations; no message or entity dependencies."""

import filecmp
import json
import logging
import shutil
from collections.abc import Collection
from pathlib import Path, PurePosixPath
from typing import NamedTuple

from flow_sdk.assets.layout import LayoutKind
from flow_sdk.assets.materialize import materialize_asset_sync, prune_empty_dirs
from flow_sdk.assets.placement import AGENTIC_ASSETS_DIR

logger = logging.getLogger(__name__)


class AssetTransferConflict(FileExistsError):
    def __init__(self, conflicts: list[dict]):
        self.conflicts = conflicts
        super().__init__("Asset destination contains conflicting files")


# Build/environment artifacts that must never ride inside a shared asset
# bundle. They are regenerable cruft, not skill source, and their deeply
# nested trees (a `.venv` ships `…/site-packages/pip/_internal/…/__pycache__/
# *.pyc`) blow past Windows' 260-char MAX_PATH on the receiver's extractall —
# which silently aborts the whole download. Keep this in sync with the spirit
# of a `.gitignore`: ship source, not built environments.
# Build/environment cruft — type-agnostic, never worth shipping.
ASSET_PACK_PATTERNS: tuple[str, ...] = (
    ".venv",
    "venv",
    "env",
    "__pycache__",
    "*.pyc",
    "*.pyo",
    "node_modules",
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".DS_Store",
)
_ASSET_PACK_IGNORE = shutil.ignore_patterns(*ASSET_PACK_PATTERNS)


def is_pack_cruft(rel_path: str) -> bool:
    """Whether a pack drops ``rel_path`` anyway: any of its components is build/environment cruft."""
    import fnmatch  # noqa: PLC0415

    return any(fnmatch.fnmatch(part, pat) for part in PurePosixPath(rel_path).parts for pat in ASSET_PACK_PATTERNS)


def _pack_ignore(type_name: str | None, root: Path | str):
    """The copytree filter for a folder-backed asset of ``type_name``.

    Global cruft everywhere, plus that type's ``TypeInfo.pack_exclude`` — per-type
    file policy is declared on the type, not branched on at this call site. A
    task's inner ``spec.md`` (the plan) is the motivating case: the folder is
    copied verbatim, so without this the plan rode along with every share.

    ``pack_exclude`` applies ONLY at the asset folder's own root, never deeper.
    A nested CHILD ENTITY can have the same filename — a ``spec`` entity parented
    to a task is literally a ``spec.md``, one level down under the task's folder —
    and dropping that would break the bundle's nested-entity contract (it did:
    ``test_bundle_entity_envelope_matrix`` caught it). Root-only keeps the
    distinction the filename alone can't carry: the task's own plan vs somebody
    else's entity that happens to live inside.
    """
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    extra = tuple(getattr(SchemaRegistry.get(type_name), "pack_exclude", ()) or ()) if type_name else ()
    if not extra:
        return _ASSET_PACK_IGNORE
    root_str = str(root)
    at_root = shutil.ignore_patterns(*ASSET_PACK_PATTERNS, *extra)

    def _ignore(src_dir, names):
        return (at_root if str(src_dir) == root_str else _ASSET_PACK_IGNORE)(src_dir, names)

    return _ignore


def pack_tree(source: Path, destination: Path, *, type_name: str | None = None) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        shutil.copytree(source, destination, dirs_exist_ok=True, ignore=_pack_ignore(type_name, source))
    else:
        materialize_asset_sync(source, destination, overwrite=True)


def restore_tree(
    entry_dir: Path,
    project_root: Path,
    *,
    overwrite: bool,
    placed: list[Path] | None = None,
    kept: list[Path] | None = None,
) -> bool:
    """Copy every file under ``attachment/<type>-@<id>/`` into ``project_root``.

    The in-bundle relpath is already the canonical ``<main_subdir>/<leaf>``
    (the packer stores it that way), so this is an anchor-free verbatim mirror
    — no per-type knowledge. Returns True when ≥1 file was restored. Raises
    ``FlowMessageExistsError`` on a genuine collision when overwrite=False;
    a byte-identical existing file is an idempotent no-op (re-receive).

    ``placed`` collects each destination now holding its file (copied or
    already identical) — only paths that passed the traversal guards. ``kept``
    collects the identical ones: they were here first, so removing this copy
    leaves them (``remove_transferred_tree``).
    """
    from flow_sdk.fs_store.origin.git_origin import is_safe_rel_path  # noqa: PLC0415

    conflicts: list[dict] = []
    pending: list[tuple[Path, Path]] = []
    root_resolved = project_root.resolve()
    for src in entry_dir.rglob("*"):
        if not src.is_file():
            continue
        rel = src.relative_to(entry_dir)  # "<main_subdir>/<leaf>..." or "<rel_path>/..."
        # Path-traversal guard: the in-bundle relpath is sender-controlled (git
        # origins key the subtree by rel_path). Gate on the SAME named guard the
        # packer uses (anti-drift), then keep the resolve check as defense in depth
        # against symlink escapes a string check can't see.
        dest = project_root / rel
        if not is_safe_rel_path(rel.as_posix()):
            logger.warning("[bundle] skipping unsafe attachment path %s", rel)
            continue
        try:
            dest.resolve().relative_to(root_resolved)
        except ValueError:
            logger.warning("[bundle] skipping unsafe attachment path %s (escapes project root)", rel)
            continue
        if dest.is_file() and filecmp.cmp(src, dest, shallow=False):
            for already_here in (placed, kept):
                if already_here is not None:
                    already_here.append(dest)
            continue  # same asset already present — no-op
        if dest.exists() and not overwrite:
            conflicts.append({"path": str(dest)})
            continue
        pending.append((src, dest))
    if conflicts:
        raise AssetTransferConflict(conflicts)
    for src, dest in pending:
        materialize_asset_sync(src, dest, overwrite=overwrite)
    if placed is not None:
        placed.extend(dest for _, dest in pending)
    return bool(pending)


def remove_transferred_tree(entry_dir: Path, root: Path, *, keep: Collection[str] = ()) -> None:
    """Remove only manifest-listed entries, keeping unrelated files, the root and ``keep`` (paths under it)."""
    from flow_sdk.fs_store.origin.git_origin import is_safe_rel_path

    root = root.resolve()
    parents: set[Path] = set()
    for source in entry_dir.rglob("*"):
        if not source.is_file():
            continue
        relative = source.relative_to(entry_dir)
        destination = root / relative
        if not is_safe_rel_path(relative.as_posix()) or not destination.parent.resolve().is_relative_to(root):
            continue
        if relative.as_posix() not in keep and (destination.is_file() or destination.is_symlink()):
            destination.unlink()
            parents.add(destination.parent)
            if destination.suffix == ".py":  # what Python wrote beside it when it was run (a skill's own script)
                for compiled in (destination.parent / "__pycache__").glob(f"{destination.stem}.*.pyc"):
                    compiled.unlink()
                    parents.add(compiled.parent)
    for parent in sorted(parents, key=lambda p: len(p.parts), reverse=True):
        prune_empty_dirs(parent, root)


def portable_rel_path(src_root: Path, info) -> PurePosixPath:
    """The scope-relative path an on-disk asset travels at in a bundle.

    ``<main_subdir>/<leaf>`` — unless the asset is a REPO asset nested inside
    another repo asset's folder (``<outer>/agentic-assets/<family>/<leaf>``, e.g.
    a credential its one driver owns). Then it is the enclosing asset's own
    portable path plus that tail, recursively, so the receiver restores it where
    it lived instead of minting a flattened second copy at its type's top level.
    """
    canonical = PurePosixPath(info.main_subdir) / src_root.name
    enclosing = _enclosing_repo_asset(src_root, info)
    if enclosing is None:
        return canonical
    outer_root, outer_info = enclosing
    tail = src_root.relative_to(outer_root / AGENTIC_ASSETS_DIR)
    return portable_rel_path(outer_root, outer_info) / AGENTIC_ASSETS_DIR / PurePosixPath(tail.as_posix())


def _enclosing_repo_asset(root: Path, info) -> "tuple[Path, object] | None":
    """``(folder, TypeInfo)`` of the repo asset whose ``agentic-assets/`` holds
    ``root``, or None when ``root`` sits in a plain scope (a project, a home)."""
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    family_dir = root if getattr(info, "singleton", False) else root.parent
    if (
        not getattr(info, "family", None)
        or family_dir.name != info.family
        or family_dir.parent.name != AGENTIC_ASSETS_DIR
    ):
        return None
    container = family_dir.parent.parent
    families = SchemaRegistry.repo_family_to_info()
    # The container is itself an asset when it sits in a family dir (or IS a
    # singleton's family dir) and that type's shape recognizes it.
    for outer_family_dir, candidate in ((container.parent, container), (container, container)):
        outer = families.get(outer_family_dir.name)
        if outer is None or outer_family_dir.parent.name != AGENTIC_ASSETS_DIR:
            continue
        if (outer_family_dir is container) != bool(outer.singleton):
            continue
        layout = outer.layout_of(candidate, verify=True)
        if layout.kind is LayoutKind.FOLDER and layout.root == candidate:
            return candidate, outer
    return None


def portable_asset_name(name: str) -> str:
    """A portable rendered filename, preserving the sender's display spelling."""
    return "".join(character if character.isalnum() or character in "-_." else "_" for character in name) or "asset"


def materialize_rendered_asset(info, folder: Path, name: str, content: str, typeid) -> Path | None:
    """Place one rendered bundle main document and identity, without scaffolds."""
    from flow_sdk.assets.directory import AssetDir
    from flow_sdk.assets.layout import Folder

    if isinstance(info.shape, Folder):
        if not info.shape.main:
            return None
        relative = Path(name) / info.shape.main
    else:
        relative = Path(f"{name}{info.shape.ext}")
    destination = AssetDir(folder).load_asset(relative, content=content)
    _mint_rendered_asset_identity(info, destination, typeid.type, typeid.id)
    return destination


def _mint_rendered_asset_identity(info, body_path: Path, entry_type: str, entry_id: str) -> str:
    """Persist identity for a source-less body through the type's sole seam.

    Existing-source bundles never call this helper: their files and folder
    capsules are copied byte-for-byte. A rendered fallback is newly
    materialized, so TypeInfo may safely persist the proposed bundle id after
    the body exists (``AssetCapsule.from_path`` accepts existing paths only).
    """
    from flow_sdk.fs_store.fs_ref import FSRef  # noqa: PLC0415
    from flow_sdk.fs_store.record_types import RecordType  # noqa: PLC0415

    asset_path = info.layout_of(body_path).root
    ref = FSRef(asset_path, record_type=RecordType(entry_type))
    return info.stamp_id(ref, entry_id)


class AttachmentSnapshot(NamedTuple):
    """What a staged asset says of itself: the name it goes by, and what people read."""

    name: str | None
    title: str | None
    description: str | None


def _attachment_snapshot(entry_dir: Path, entry_type: str) -> AttachmentSnapshot:
    """Best-effort snapshot for a staged attachment's chip/modal.

    Taken from the bundle at unpack time so the staged MessageAttachment can
    render without the asset entity existing locally: leaf folder/file name,
    refined by the main document's YAML frontmatter when present.
    """
    from flow_sdk.assets.frontmatter import _extract_frontmatter, _yaml_load  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    info = SchemaRegistry.get(entry_type)
    # The main document the type's shape names (``SKILL.md``, ``agent.json``) —
    # without it an agent was named after the first ``*.md`` it carried, its
    # ``system_prompt``.
    shape = getattr(info, "shape", None) if info else None
    main_file = getattr(shape, "main", None) if shape is not None else None
    # Early-stop lookups (no full-tree listing): an attachment carrying a large
    # resource tree must not be walked whole on the sync path.
    main_path = None
    name: str | None = None
    if main_file:
        main_path = next((p for p in entry_dir.rglob(main_file) if p.is_file()), None)
        if main_path is not None:
            name = main_path.parent.name
    if main_path is None:
        main_path = next((p for p in entry_dir.rglob("*.md") if p.is_file()), None)
        if main_path is not None:
            name = main_path.stem
    if name is None:
        first = next((p for p in entry_dir.rglob("*") if p.is_file()), None)
        if first is not None:
            name = first.stem
    title: str | None = None
    description: str | None = None
    if main_path is not None:
        try:
            text = main_path.read_text(encoding="utf-8", errors="replace")
            if main_path.suffix == ".json":
                meta = json.loads(text)
            else:
                fm_text = _extract_frontmatter(text)
                meta = _yaml_load(fm_text) if fm_text else None
            if isinstance(meta, dict):
                name = str(meta.get("name") or meta.get("title") or name or "") or name
                title = str(meta.get("title") or "") or None
                raw_desc = meta.get("description")
                if raw_desc:
                    description = str(raw_desc)
        except Exception:  # noqa: BLE001 — snapshot is cosmetic, never abort unpack
            pass
    return AttachmentSnapshot(name, title, description)

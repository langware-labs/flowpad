"""The on-disk SHAPE of an asset type — declared once, asked everywhere.

A type is either a ``File`` (one file, told apart by its extension) or a
``Folder`` (a directory, told apart by the main document it holds).
``locate`` is the per-type half of the SCAN step: given a path, is it this
shape, and if so what is its root (the ``asset_ref``) and body? The
registry-wide half (``SchemaRegistry.type_for``) asks every declared shape in
precedence order.
"""
from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePath

from flow_sdk._compat import StrEnum


class LayoutKind(StrEnum):
    NONE = "none"            # not this type's shape
    FOLDER = "folder"        # a folder-layout asset named by its folder
    MAIN_FILE = "main_file"  # the inner main file of a folder asset
    FILE = "file"            # a file-layout asset


@dataclass(frozen=True)
class Layout:
    kind: LayoutKind
    root: Path | None      # the asset's storage root (folder or file); None iff NONE.
                           # ALSO the ``asset_ref`` spelling — they are the same path
                           # for every shape, so there is one field, not two.
    body: Path | None      # the writable main document, when there is one


NO_LAYOUT = Layout(LayoutKind.NONE, None, None)


def _norm_ext(ext: str) -> str:
    return "." + ext.lower().lstrip(".")


@dataclass(frozen=True, slots=True)
class File:
    """A single-file asset told apart by its extension (``.md``, ``.csv``).

    ``also`` lists further extensions the same type accepts (a spreadsheet is
    ``.csv`` or ``.xlsx``); ``ext`` stays the one a create flow writes.
    ``names`` pins a type to FIXED filenames (``CLAUDE.md``): such a file is
    claimed by its name, not by its extension, and no other file of that
    extension is this type.
    """

    ext: str
    also: tuple[str, ...] = ()
    names: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "ext", _norm_ext(self.ext))
        object.__setattr__(self, "also", tuple(_norm_ext(e) for e in self.also))
        object.__setattr__(self, "names", tuple(self.names))

    @property
    def exts(self) -> tuple[str, ...]:
        """Every extension this shape accepts, ``ext`` first."""
        return (self.ext, *self.also)

    def names_file(self, path: Path) -> bool:
        """True when this is a fixed-name shape and ``path`` bears one of its names."""
        return bool(self.names) and path.name.lower() in {n.lower() for n in self.names}

    def locate(self, path: Path, *, verify: bool = False) -> Layout:
        shaped = self.names_file(path) if self.names else path.suffix.lower() in self.exts
        if not shaped or (verify and not path.is_file()):
            return NO_LAYOUT
        return Layout(LayoutKind.FILE, path, path)

    def root_of(self, ref: Path) -> Path:
        return ref

    def to_dict(self) -> dict:
        return {"kind": "file", "ext": self.ext, "also": list(self.also), "names": list(self.names)}


@dataclass(frozen=True, slots=True)
class Folder:
    """A directory asset told apart by the main document it holds
    (``SKILL.md``, ``mcp.json``). ``main=None`` is a bare folder asset.
    ``asset_ref`` is the folder for every folder type.
    """

    main: str | None = None

    @classmethod
    def entity_json(cls, type_name: str) -> "Folder":
        """The folder of an ENTITY DOCUMENT: its fields live in ``<type>.json`` (``agent/q/agent.json``)."""
        return cls(main=f"{type_name}.json")

    @property
    def ext(self) -> str | None:
        """The main document's suffix (``.md`` for ``SKILL.md``); None for a bare folder."""
        return PurePath(self.main).suffix.lower() if self.main else None

    def locate(self, path: Path, *, verify: bool = False) -> Layout:
        # Decide by NAME; the one stat keeps a real directory named like the
        # main file a directory. ``verify`` is where existence is required.
        names_main = bool(self.main) and path.name.lower() == self.main.lower()
        if names_main and not path.is_dir():
            root, kind = path.parent, LayoutKind.MAIN_FILE
        else:
            root, kind = path, LayoutKind.FOLDER
            if verify and not (path.is_dir() and self.main and (path / self.main).is_file()):
                return NO_LAYOUT
        return self.layout_at(kind, root)

    def locate_entry(self, entry: os.DirEntry, has_document: Callable[[str], bool]) -> Layout:
        """``locate(verify=True)`` for a LISTED directory: the entry already knows it is one, so the only
        stat is ``has_document`` on the main document's path, which the caller owns (it reports errors)."""
        if not (entry.is_dir() and self.main and has_document(os.path.join(entry.path, self.main))):
            return NO_LAYOUT
        return self.layout_at(LayoutKind.FOLDER, Path(entry.path))

    def layout_at(self, kind: LayoutKind, root: Path) -> Layout:
        return Layout(kind, root, root / self.main if self.main else None)

    def root_of(self, ref: PurePath) -> PurePath:
        """The folder for either ``asset_ref`` spelling — the folder, or the
        retired ``<folder>/<main>`` a row may still hold. A pure path (a
        stored row) is decided by name; a real directory named like the main
        document stays the root."""
        if self.main and ref.name.lower() == self.main.lower() and not (isinstance(ref, Path) and ref.is_dir()):
            return ref.parent
        return ref

    def to_dict(self) -> dict:
        return {"kind": "folder", "main": self.main}


Shape = File | Folder


def shape_from_spec(spec: type) -> Shape | None:
    """Project an asset spec's filesystem contract into path-classification helpers."""
    main = getattr(spec, "main_file", None)
    ext = getattr(spec, "file_ext", None)
    names = getattr(spec, "file_names", ())
    also = getattr(spec, "file_extensions", ())
    if main is not None:
        if not main or PurePath(main).name != main or main in (".", "..") or "\\" in main:
            raise ValueError(f"{spec.__name__}: main_file must be one filename")
        if ext is not None or names or also:
            raise ValueError(f"{spec.__name__}: main_file conflicts with standalone-file declarations")
        return Folder(main=main)
    if ext is not None:
        if not ext:
            raise ValueError(f"{spec.__name__}: file_ext must be nonempty")
        return File(ext=ext, names=names, also=also)
    if names or also:
        raise ValueError(f"{spec.__name__}: standalone-file names/extensions require file_ext")
    return None


def shape_from_dict(data: dict | None) -> Shape | None:
    """Inverse of ``File.to_dict`` / ``Folder.to_dict``; None for no data."""
    if not data:
        return None
    if data.get("kind") == "folder":
        return Folder(main=data.get("main"))
    return File(ext=data.get("ext") or ".md", also=tuple(data.get("also") or ()), names=tuple(data.get("names") or ()))


@dataclass(frozen=True, slots=True)
class Walk:
    """Where the SCAN looks for assets of a type — declared on the type, so
    the indexer registers one generic walker per declaration instead of a
    hand-written function per type.

    ``roots`` names the root node kinds the walk hangs on (the indexer's root
    graph: ``user_home_folder``, ``real_project_cwd``, ``cwd_root``,
    ``system_root``, ``project``, ``folder``). ``mounts`` are root-relative
    directories to look in (a ``*`` segment is a glob); ``()`` means "derive
    from placement": every harness prefix + family for a harness-scoped class
    (``.claude/skills``, ``.agents/skills``), ``docs`` for the docs family.
    ``recursive`` walks the mount's whole tree instead of its direct children.
    ``anywhere`` (no mounts) is the walk over FOLDER scaffold nodes: a Folder
    shape asks whether the node ITSELF is the asset, a File shape looks at
    the node's direct children.
    """

    roots: tuple[str, ...]
    mounts: tuple[str, ...] = ()
    recursive: bool = False
    anywhere: bool = False

    def __post_init__(self) -> None:
        if self.anywhere and self.mounts:
            raise ValueError("an anywhere walk names no mounts")

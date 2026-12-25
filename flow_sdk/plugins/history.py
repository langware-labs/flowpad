"""What was released: read from git, so every checkout of the project says the same.

A release is a commit on the plugin's release branch and an annotated tag on it. The tag's message is the
release's notes; the lines under :data:`_MARK` are what a later reader needs beside them.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from flow_sdk.plugins.build import PartKey, is_index, tree_parts
from flow_sdk.plugins.parts import PluginHome
from flow_sdk.utils.git import _sync

_MARK = "-- flowpad --"
_FIELDS = "%(refname:short)%1f%(taggerdate:iso-strict)%1f%(taggername)%1f%(contents)%1e"


@dataclass(frozen=True)
class Released:
    """One tag."""

    version: str
    tag: str
    notes: str = ""
    author: str = ""
    at: datetime | None = None
    #: ``plugin`` (its typeid), ``source`` (the project's commit), and for a withdrawal ``withdraws`` / ``same_as`` / ``reason``.
    facts: dict[str, str] = field(default_factory=dict)


def tag_message(notes: str, **facts: str) -> str:
    kept = {k: " ".join(v.split()) for k, v in facts.items() if v}
    return "\n".join([notes.strip() or "Release", "", _MARK, *(f"{k}: {v}" for k, v in kept.items())])


def _read(contents: str) -> tuple[str, dict[str, str]]:
    notes, _mark, tail = contents.partition(_MARK)
    return notes.strip(), dict(line.split(": ", 1) for line in tail.strip().splitlines() if ": " in line)


def version_key(version: str) -> tuple[int, ...]:
    found = re.match(r"(\d+)\.(\d+)\.(\d+)$", version)
    return tuple(int(n) for n in found.groups()) if found else (-1,)


def releases(home: PluginHome) -> list[Released]:
    """Every release this checkout knows, newest first."""
    return releases_on(home.root, home.branch, home.tag(""))


def releases_on(root: Path, branch: str, prefix: str) -> list[Released]:
    """The releases on ``branch``. A tag that is not on it is the project's own and not a release."""
    tracking = f"refs/remotes/origin/{branch}"
    listed = _sync(str(root), "for-each-ref", f"--merged={tracking}", f"--format={_FIELDS}", f"refs/tags/{prefix}*")
    out = []
    for row in filter(None, (r.strip("\n") for r in listed.split("\x1e"))):
        tag, at, author, contents = row.split("\x1f", 3)
        notes, facts = _read(contents)
        version = tag.removeprefix(prefix)
        if version_key(version) != (-1,):
            out.append(Released(version, tag, notes, author, datetime.fromisoformat(at) if at else None, facts))
    return sorted(out, key=lambda r: version_key(r.version), reverse=True)


def released_parts(home: PluginHome, ref: str) -> dict[PartKey, dict[str, str]]:
    """The parts of the release at ``ref``, read the way :func:`build.parts_in` reads a built tree."""
    shas = released_files(home.root, ref)
    texts = {path: _sync(str(home.root), "show", f"{ref}:{path}") for path in shas if is_index(path)}
    return tree_parts(shas, texts)


def released_files(root: Path, ref: str) -> dict[str, str]:
    """``{path: blob}`` of a release."""
    listed = _sync(str(root), "ls-tree", "-r", "-z", ref)
    rows = (row.split("\t", 1) for row in listed.split("\0") if "\t" in row)
    return {path: meta.split()[2] for meta, path in rows}

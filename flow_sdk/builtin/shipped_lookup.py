"""Find a shipped asset row by name when more than one copy of it is indexed.

A shipped wizard or compute op is looked up by NAME (a wizard step names its op, a stage names
its wizard, first-run setup names ``llm-setup``). Normally one row answers. But a developer who
opens the Flowpad repo as a project gets a second copy of every shipped asset — the checkout's
``flow_sdk/system_projects/...`` — and ``Entity.get_one`` refuses a name with two matches, so
"Run setup again" failed with a 500. The running install's copy is the one to use: it is the code
this backend is, and a project can never shadow it.
"""

from __future__ import annotations

import os
from typing import Any, Optional

from flow_sdk.config import is_running_install_path


def _shared_depth(a: str, b: str) -> int:
    return len(os.path.commonpath([os.path.abspath(a), os.path.abspath(b)]).split(os.sep))


async def by_name_preferring_this_install(cls: Any, name: str, *, near: str = "") -> Optional[Any]:
    """The ``cls`` row called *name*; this install's copy when several share the name, else the
    copy closest to *near* (the folder of the asset that names it — a project's setup runs its
    own ``bridge-setup``, not a same-named wizard another project ships).

    Raises ``ValueError`` — as ``get_one`` does — only when several match and no copy is more
    right than another.
    """
    rows = await cls.get_all({"name": name})
    if len(rows) <= 1:
        return rows[0] if rows else None
    ours = [row for row in rows if getattr(row, "asset_ref", "") and is_running_install_path(row.asset_ref)]
    if len(ours) == 1:
        return ours[0]
    if near:
        depth = {id(row): _shared_depth(near, str(getattr(row, "asset_ref", "") or "/")) for row in rows}
        best = max(depth.values())
        closest = [row for row in rows if depth[id(row)] == best]
        if len(closest) == 1:
            return closest[0]
    where = ", ".join(sorted(str(getattr(row, "asset_ref", "") or row.id) for row in rows))
    raise ValueError(f"{len(rows)} {cls.__name__} rows are named {name!r} and none is this install's: {where}")


def shipped_from_disk(cls: Any, name: str) -> Optional[Any]:
    """The shipped ``cls`` asset called *name*, read straight off disk: an app that just started (or runs with no
    server) has not indexed its own assets yet.

    ``Entity.from_fs_ref`` runs the SAME ``from_disk_fn`` the indexer runs and resolves the id through
    ``TypeInfo``, so the id is the indexed row's. Returned UNSAVED and deliberately so — persisting here
    would run the ``owns_main_ref`` render and rewrite the shipped file.
    """
    from flow_sdk.assets.layout import Folder  # noqa: PLC0415
    from flow_sdk.config import flowpad_assistant_project_root  # noqa: PLC0415
    from flow_sdk.fs_store.fs_ref import FSRef  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    info = SchemaRegistry.get(cls.get_type())
    if info is None or not info.main_subdir or not isinstance(info.shape, Folder) or not info.shape.main:
        return None
    # Placement comes off the type, not a literal: family_subdir is the single
    # seam for the mount rule, so the fallback can't drift from the walk.
    path = flowpad_assistant_project_root() / info.main_subdir / name / info.shape.main
    if not path.is_file():
        return None
    # read_only: the shipped file is package data — minting must never write to it.
    found = cls.from_fs_ref(FSRef(path, record_type=cls.get_type(), read_only=True), record_type=cls.get_type())
    return found if isinstance(found, cls) else None


__all__ = ["by_name_preferring_this_install", "shipped_from_disk"]

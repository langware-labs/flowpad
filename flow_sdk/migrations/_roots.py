"""The roots a filesystem migration walks: the ones this instance indexes.

Home, the working directory, the system project and every project mount, read from the instance's
store; without a store (a fresh install), the default roots. One helper so a migration never borrows
another migration's private function.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger("migrate.roots")


def _project_roots(conn) -> list[Any]:
    """One ``REAL_PROJECT_CWD`` root per project row whose mount is a directory
    the index walk would enter."""
    from flow_sdk.fs_store.fs_ref import FSRef
    from flow_sdk.fs_store.indexer.roots import is_home_or_ancestor
    from flow_sdk.fs_store.indexer.special_folders import IndexDecision, indexing_decision
    from flow_sdk.fs_store.record_types import RecordType
    from flow_sdk.instance_settings import get_instance_settings

    home = get_instance_settings().user_home
    out: list[Any] = []
    rows = conn.execute(
        "SELECT id, json_extract(data, '$.fs_storage_mount_path') FROM entities WHERE type = 'project'"
    ).fetchall()
    for pid, mount in rows:
        if not mount:
            continue
        path = Path(str(mount))
        if not path.is_dir() or is_home_or_ancestor(path, home):
            continue
        if indexing_decision(path, foreground=False) is not IndexDecision.WALK:
            continue
        out.append(FSRef(path, record_type=RecordType.REAL_PROJECT_CWD, scope="project", project_id=str(pid)))
    return out


def _roots(conn) -> list[Any]:
    from flow_sdk.fs_store.indexer.roots import default_roots

    roots = default_roots()
    seen = {str(r._path) for r in roots}
    for root in _project_roots(conn):
        if str(root._path) not in seen:
            seen.add(str(root._path))
            roots.append(root)
    return roots


def instance_roots() -> list[Path]:
    """The instance's index roots; without a store, the ones a fresh install still has."""
    try:
        from flow_sdk.migrations._db import open_db

        conn = open_db()
        try:
            return [Path(root._path) for root in _roots(conn)]
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 — no store yet is an install, not a failure
        logger.info("migration roots: no instance store (%s); walking the default roots", type(exc).__name__)
        from flow_sdk.fs_store.indexer.roots import default_roots

        return [Path(root._path) for root in default_roots()]


__all__ = ["instance_roots"]

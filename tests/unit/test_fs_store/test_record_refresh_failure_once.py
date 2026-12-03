"""A refresh that fails the same way is not retried, nor logged, on every GET.

On 2026-12-01 a project whose file said a name another project holds failed its GET-time refresh with
DuplicateProjectNameError every few minutes, a full traceback each time: nothing remembered the failure,
so every poll of ``GET project/<id>`` re-parsed it. The failure is now remembered against the source's
freshness token; the record is retried once its source changes.
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from pathlib import Path

import pytest

from flow_sdk.builtin.project import Project
from flow_sdk.fs_store.fs_record import FSRecord

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval


def _touch_later(path: Path) -> None:
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))


async def _project(root: Path, name: str) -> Project:
    folder = root / name
    folder.mkdir()
    p = Project(id=str(uuid.uuid4()), name=name, fs_storage_mount_path=str(folder))
    await p.save()
    return p


def _failures(caplog) -> int:
    return sum(
        1 for r in caplog.records if "[record-sync] refresh of" in r.getMessage() and r.levelno >= logging.WARNING
    )


async def test_a_refresh_that_keeps_failing_is_logged_once_and_retried_when_the_source_changes(
    sync_db, tmp_records_root, tmp_path_factory, caplog
):
    workspace = tmp_path_factory.mktemp("workspace")  # project folders live outside the records root
    await _project(workspace, "lesson-2")
    other = await _project(workspace, "lesson-3")

    # The project's file now claims the other project's name (a copied course folder).
    meta = FSRecord.load("project", other.id).metadata_ref._path
    data = json.loads(meta.read_text())
    data["name"] = "lesson-2"
    meta.write_text(json.dumps(data))
    _touch_later(Path(other.fs_storage_mount_path))
    assert FSRecord.load("project", other.id).ensure_asset_ref().index_required, "precondition: stale"

    caplog.set_level(logging.DEBUG)
    assert await other.check_and_refresh_record() is True
    assert _failures(caplog) == 1, "the first failure is reported"
    assert "DuplicateProjectNameError" in caplog.text, "the real failure: a copied folder claims a taken name"

    for _ in range(3):  # the UI polling GET project/<id>
        assert await other.check_and_refresh_record() is False
    assert _failures(caplog) == 1, "the same failure is not retried or logged again"

    _touch_later(Path(other.fs_storage_mount_path))  # the person changed something: try again
    assert await other.check_and_refresh_record() is True
    assert _failures(caplog) == 2

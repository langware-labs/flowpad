"""A refresh that fails the same way is not retried, nor logged, on every GET — and a taken name does not
fail a project's refresh.

On 2026-12-01 a project whose file said a name another project holds failed its GET-time refresh every few
minutes, a full traceback each time: nothing remembered the failure, so every poll of ``GET project/<id>``
re-parsed it. A failure is now remembered against the source's freshness token and retried once the source
changes; that project keeps the name it has and takes the rest of the refresh.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import uuid
from pathlib import Path

import pytest
from sqlalchemy.exc import OperationalError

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


def _edit_record(project: Project, **fields) -> None:
    meta = FSRecord.load("project", project.id).metadata_ref._path
    meta.write_text(json.dumps({**json.loads(meta.read_text()), **fields}))
    _touch_later(Path(project.fs_storage_mount_path))
    assert FSRecord.load("project", project.id).ensure_asset_ref().index_required, "precondition: stale"


async def _stored(project: Project) -> Project:
    return await Project._db.get_by_id(str(project.id), "project")


def _failures(caplog) -> int:
    return sum(
        1 for r in caplog.records if "[record-sync] refresh of" in r.getMessage() and r.levelno >= logging.WARNING
    )


async def test_a_refresh_that_keeps_failing_is_logged_once_and_retried_when_the_source_changes(
    sync_db, tmp_records_root, tmp_path_factory, caplog, monkeypatch
):
    workspace = tmp_path_factory.mktemp("workspace")  # project folders live outside the records root
    other = await _project(workspace, "lesson-3")
    _edit_record(other, locale="he")

    async def _broken(*_args, **_kwargs):
        raise ValueError("this source does not sync")

    monkeypatch.setattr(Project, "from_record", _broken)

    caplog.set_level(logging.DEBUG)
    assert await other.check_and_refresh_record() is True
    assert _failures(caplog) == 1, "the first failure is reported"
    assert "this source does not sync" in caplog.text

    for _ in range(3):  # the UI polling GET project/<id>
        assert await other.check_and_refresh_record() is False
    assert _failures(caplog) == 1, "the same failure is not retried or logged again"

    _touch_later(Path(other.fs_storage_mount_path))  # the person changed something: try again
    assert await other.check_and_refresh_record() is True
    assert _failures(caplog) == 2


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.project_refresh_taken_name.rules: FAILING? a taken name must not
#       cost a project its refresh - read this tag's rules before touching Project.from_record
# flowpad:endcapsule tag
async def test_a_taken_name_does_not_stop_the_rest_of_the_refresh(sync_db, tmp_records_root, tmp_path_factory, caplog):
    workspace = tmp_path_factory.mktemp("workspace")
    await _project(workspace, "lesson-2")
    other = await _project(workspace, "lesson-3")
    _edit_record(other, name="lesson-2", locale="he")  # the record claims the other project's name

    assert await other.check_and_refresh_record() is True

    stored = await _stored(other)
    assert (stored.name, stored.locale) == ("lesson-3", "he")
    assert _failures(caplog) == 0


async def test_two_rows_on_one_folder_each_refresh_their_own_row(sync_db, tmp_records_root, tmp_path_factory, caplog):
    first = await _project(tmp_path_factory.mktemp("workspace"), "ai-course")
    second = Project(id=str(uuid.uuid4()), name="lesson-2", fs_storage_mount_path=first.fs_storage_mount_path)
    await second.save()
    for project, locale in ((first, "fr"), (second, "he")):
        _edit_record(project, locale=locale)
        assert await project.check_and_refresh_record() is True

    rows = [await _stored(p) for p in (first, second)]
    assert [(r.name, r.locale) for r in rows] == [("ai-course", "fr"), ("lesson-2", "he")]
    assert _failures(caplog) == 0


async def test_a_refresh_that_met_a_locked_database_is_tried_again_at_the_next_read(
    sync_db, tmp_records_root, tmp_path_factory, monkeypatch
):
    """Nothing is wrong with the source, so it does not have to change first."""
    project = await _project(tmp_path_factory.mktemp("workspace"), "lesson-4")
    _edit_record(project, locale="he")

    async def _locked(*_args, **_kwargs):
        raise OperationalError("BEGIN IMMEDIATE", None, sqlite3.OperationalError("database is locked"))

    with monkeypatch.context() as locked:
        locked.setattr(Project, "from_record", _locked)
        assert await project.check_and_refresh_record() is True
    assert (await _stored(project)).locale != "he", "precondition: that refresh failed"

    assert await project.check_and_refresh_record() is True
    assert (await _stored(project)).locale == "he"

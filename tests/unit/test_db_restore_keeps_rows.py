"""Restoring a backup brings back its rows. It used to clear the index afterwards, which deletes every
record-backed row, so a restore emptied the database it had just put back (501 rows -> 14)."""

import pytest

from flow_sdk import system_tools
from flow_sdk.db.database import init_db


@pytest.mark.asyncio
async def test_restore_keeps_the_record_backed_rows_it_restores(monkeypatch):
    from flow_sdk.builtin.project import Project
    from flow_sdk.db import get_db_driver

    await init_db()
    monkeypatch.setenv("SQLITE_DATABASE_PATH", get_db_driver().config.database)  # restore() swaps this file
    await Project(name="restore-probe", fs_storage_mount_path="/tmp/restore-probe-x").save()
    before = len(await Project.get_all())
    backup = (await system_tools.backup_db()).backup_path

    await system_tools.restore(backup)

    assert len(await Project.get_all()) == before
    assert await Project.get_one({"name": "restore-probe"}) is not None

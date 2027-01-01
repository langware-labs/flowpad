"""Restoring a backup brings back its rows. It used to clear the index afterwards, which deletes every
record-backed row, so a restore emptied the database it had just put back (501 rows -> 14)."""

import pytest

from flow_sdk import system_tools
from flow_sdk.builtin.project import Project
from flow_sdk.db import get_db_driver
from flow_sdk.db.database import init_db


@pytest.fixture
async def session_driver_back(initialize_test_db):
    """restore() closes the driver and opens a new one; hand the suite its own driver back after."""
    yield
    from flow_sdk.db.db_entity import DBEntity
    from flow_sdk.db.db_relationship import DBRelationship
    from flow_sdk.db.drivers.db_driver import _driver_instances

    active = _driver_instances.get("sqlite")
    if active is not None and active is not initialize_test_db:
        await active.close()
    _driver_instances["sqlite"] = initialize_test_db
    await initialize_test_db.open()
    DBEntity._db = DBRelationship._db = initialize_test_db


@pytest.mark.asyncio
async def test_restore_keeps_the_record_backed_rows_it_restores(monkeypatch, tmp_path, session_driver_back):
    await init_db()
    monkeypatch.setenv("SQLITE_DATABASE_PATH", get_db_driver().config.database)  # restore() swaps this file
    await Project(name="restore-probe", fs_storage_mount_path=str(tmp_path)).save()
    backup = (await system_tools.backup_db()).backup_path

    await system_tools.restore(backup)

    assert await Project.get_one({"name": "restore-probe"}) is not None

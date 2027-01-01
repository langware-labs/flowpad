"""A factory reset brings back the built-in rows only startup makes, and none of the person's own data."""

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from flow_sdk import system_tools
from flow_sdk.builtin.agentic_process.cli_drivers.auth_probe import DeviceLoginState
from flow_sdk.builtin.capability import Capability
from flow_sdk.builtin.data_source import DataSource, remove_source_folder
from flow_sdk.builtin.source_item import SourceItem
from flow_sdk.builtin.tag import SYSTEM_TAG_SEED, Tag
from flow_sdk.core.capabilities import CapabilityKind
from flow_sdk.core.capabilities import discovery as capability_discovery
from flow_sdk.core.capabilities.models import CapabilityResult, CapabilityState, CapabilityValue
from flow_sdk.db.db_entity import DBEntity
from flow_sdk.db.db_relationship import DBRelationship
from flow_sdk.db.drivers import db_driver
from flow_sdk.db.drivers.db_driver import DBConfig
from flow_sdk.db.drivers.sqlite import SQLiteDBDriver
from flow_sdk.instance_settings import reset_instance_settings
from flow_sdk.server import builtin_triggers
from flow_sdk.server.fsop_watcher import fsop_watcher
from flow_sdk.server.routes import bootstrap as bootstrap_module
from flow_sdk.stream_inbox.event_invites import ensure_user_calendar
from flow_sdk.tasks.cos import ensure_user_tasks_channel


@pytest.fixture
async def throwaway_db(initialize_test_db, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A database file of this test's own, so the reset really deletes one and the session's stays."""
    db_path = tmp_path / "reset-target.db"
    monkeypatch.setenv("FLOW_HOME", str(tmp_path / ".flow"))
    monkeypatch.setenv("FLOW_INSTANCE", "test-factory-reset")
    monkeypatch.setenv("SQLITE_DATABASE_PATH", str(db_path))
    reset_instance_settings()
    driver = SQLiteDBDriver(DBConfig(database=str(db_path)))
    monkeypatch.setitem(db_driver._driver_instances, "sqlite", driver)
    monkeypatch.setattr(DBEntity, "_db", driver)
    monkeypatch.setattr(DBRelationship, "_db", driver)
    system_tools._drop_process_caches()
    await driver.open()
    # Never wipe anything but this test's own file.
    assert system_tools.get_db_path() == db_path
    assert system_tools.get_backup_folder().is_relative_to(tmp_path)
    yield db_path
    for source in await DataSource.get_all():
        remove_source_folder(source.asset_ref)  # the sandboxed home is shared by the whole session
    await db_driver.get_db_driver().close()
    system_tools._drop_process_caches()


@pytest.mark.asyncio
async def test_factory_reset_restores_builtin_rows_and_not_the_persons_data(
    throwaway_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Restored by their own steps of the reset, which have their own tests.
    monkeypatch.setattr(bootstrap_module, "bootstrap", AsyncMock())
    monkeypatch.setattr(bootstrap_module, "index_system_content", AsyncMock())
    monkeypatch.setattr(capability_discovery, "run_discovery", AsyncMock())
    monkeypatch.setattr(builtin_triggers, "seed_service_entities", AsyncMock())
    monkeypatch.setattr(fsop_watcher, "stop", AsyncMock())
    monkeypatch.setattr(fsop_watcher, "start", AsyncMock())

    tasks = await ensure_user_tasks_channel()
    calendar = await ensure_user_calendar()
    start = datetime.now(timezone.utc) + timedelta(days=1)
    await calendar.create_item({
        "title": "Mine", "start": start.isoformat(), "end": (start + timedelta(hours=1)).isoformat(),
        "organizer": {"name": "Noa", "address": "noa@acme.test", "me": True}, "attendees": [],
    })
    await Tag(name="mine", title="Mine").save(notify=False)
    assert len(await SourceItem.get_all()) == 1

    await system_tools.clear_all_data()

    assert {s.provider for s in await DataSource.get_all()} == {tasks.provider, calendar.provider}
    tags = {tag.name for tag in await Tag.get_all()}
    assert {name for name, _title, _description in SYSTEM_TAG_SEED} <= tags
    assert "mine" not in tags
    assert await SourceItem.get_all() == []


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.clear_index_keeps_system_rows.rules: FAILING? read this tag's rules before editing -
#       without its Capability row no harness can be funded, and every prompt answers 400
# flowpad:endcapsule tag
@pytest.mark.asyncio
async def test_clearing_the_index_keeps_the_builtin_capabilities(throwaway_db: Path) -> None:
    claude = await Capability.get_by_kind(CapabilityKind.CLAUDE_CLI.value)
    assert claude is not None
    claude.auth_mode = "api"  # the person's choice, which a fresh seed would not know
    await claude.save(notify=False)
    await Tag(name="mine", title="Mine").save(notify=False)
    driver = db_driver.get_db_driver()
    assert claude.id in {row.id for row in await driver.fts_search(claude.name, record_type="capability")}

    await system_tools.clear_index()

    kept = await Capability.get_by_kind(CapabilityKind.CLAUDE_CLI.value)
    assert kept is not None and kept.auth_mode == "api"
    assert claude.id in {row.id for row in await driver.fts_search(claude.name, record_type="capability")}
    assert "mine" not in {tag.name for tag in await Tag.get_all()}

    # Asked for by type they do go, and the next lookup seeds them again.
    cleared = await system_tools.clear_index([Capability.get_type()])
    assert cleared.entities_cleared > 0
    assert await Capability.get_by_kind(CapabilityKind.CLAUDE_CLI.value) is not None


@pytest.mark.asyncio
async def test_factory_reset_puts_known_capabilities_back_without_a_sweep(
    throwaway_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bootstrap_module, "bootstrap", AsyncMock())
    monkeypatch.setattr(bootstrap_module, "index_system_content", AsyncMock())
    monkeypatch.setattr(builtin_triggers, "seed_service_entities", AsyncMock())
    monkeypatch.setattr(fsop_watcher, "stop", AsyncMock())
    monkeypatch.setattr(fsop_watcher, "start", AsyncMock())
    sweep = AsyncMock()
    monkeypatch.setattr(capability_discovery, "run_discovery", sweep)
    swept = asyncio.Event()
    swept.set()
    monkeypatch.setattr(capability_discovery, "_DISCOVERED_ONCE", swept)

    async def discovered(kind: CapabilityKind, login: DeviceLoginState) -> Capability:
        folder = {"path": f"/bin-of/{kind.value}"}
        capability_discovery.set_capability_value(CapabilityValue(kind=kind.value, value=folder))
        row = await Capability.get_by_kind(kind.value)
        assert row is not None
        row.value = folder
        row.last_check = CapabilityResult(ok=True, available=True, message=kind.value).model_dump(mode="json")
        row.state = CapabilityState.AVAILABLE.value
        row.login_state = login
        row.login_checked_at = "2026-12-31T00:00:00Z"
        return await row.save(notify=False)

    claude = await discovered(CapabilityKind.CLAUDE_CLI, DeviceLoginState.AUTHENTICATED)
    claude.auth_mode = "api"  # the person's choice: a reset forgets it
    await claude.save(notify=False)
    codex = await discovered(CapabilityKind.CODEX_CLI, DeviceLoginState.AUTHENTICATED)
    await codex.report_signed_out_action("Not logged in")  # later than the sweep
    harness = await discovered(CapabilityKind.HARNESS, DeviceLoginState.IDLE)
    harness.reference_kind = CapabilityKind.CODEX_CLI.value
    harness.value = codex.value
    await harness.save(notify=False)

    await system_tools.clear_all_data()

    sweep.assert_not_awaited()
    claude = await Capability.get_by_kind(CapabilityKind.CLAUDE_CLI.value)
    assert claude.value == {"path": "/bin-of/harness.claude.cli"}
    assert claude.state == CapabilityState.AVAILABLE
    assert claude.login_state == DeviceLoginState.AUTHENTICATED
    assert claude.auth_mode == "device"
    codex = await Capability.get_by_kind(CapabilityKind.CODEX_CLI.value)
    assert codex.login_state == DeviceLoginState.IDLE and codex.login_denied is True
    # The default harness points at Claude again, so it says what Claude's row says.
    harness = await Capability.get_by_kind(CapabilityKind.HARNESS.value)
    assert harness.reference_kind == CapabilityKind.CLAUDE_CLI.value
    assert harness.value == claude.value

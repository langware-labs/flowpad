"""A desk's staff get its help-desk source on login — a ticket reaches staff only through it."""

from unittest.mock import AsyncMock, patch

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.cloud_client.hub_proxy import HubProxy, HubWalk
from flow_sdk.ingest.health import SourceHealth
from flow_sdk.server.routes.bootstrap import get_or_create_local_user
from flow_sdk.stream_inbox.catchup import ensure_driver_sources


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
@pytest.mark.parametrize(
    ("error_code", "revived"),
    [("access_denied", True), ("bad_config", False)],
    ids=["parked-by-a-401", "another-config-error"],
)
async def test_a_walk_that_succeeds_revives_only_a_source_parked_by_a_401(error_code, revived):
    desk = mint_uuid()
    rows = [{"id": desk, "name": desk, "helpdesk": {"enabled": True}}]
    await DataDriver.get("helpdesk")
    with patch.object(HubProxy, "walk", new=AsyncMock(return_value=HubWalk(rows=rows, complete=True))):
        await ensure_driver_sources("test")
        parked = await DataSource.find_for_account("helpdesk", "desk_project_id", desk)
        parked.health = SourceHealth.CONFIG_ERROR.value
        parked.error_code = error_code
        await parked.save_runtime()

        await ensure_driver_sources("test")

    after = await DataSource.find_for_account("helpdesk", "desk_project_id", desk)
    assert (after.health == SourceHealth.CONFIG_ERROR.value) is not revived
    assert after.error_code == (None if revived else error_code)
    assert after.is_due() is revived


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_a_sign_in_revives_the_desk_agents_source_too_and_no_other_desks():
    """A desk agent served on its staffer's machine reads with the same login: one 401 parks both sources, and with
    only the person's revived the agent never answered a customer again."""
    await get_or_create_local_user()
    desk, foreign = mint_uuid(), mint_uuid()
    rows = [{"id": desk, "name": desk, "helpdesk": {"enabled": True}}]
    driver = await DataDriver.get("helpdesk")
    parked = []
    for queue in (desk, foreign):
        config = driver.create_config(desk_project_id=queue)
        source = driver.create_source(config, name=f"agent {queue}", owner=f"agent-{mint_uuid()}")
        await source.save()
        source.health, source.error_code = SourceHealth.CONFIG_ERROR.value, "access_denied"
        await source.save_runtime()
        parked.append(source)

    with patch.object(HubProxy, "walk", new=AsyncMock(return_value=HubWalk(rows=rows, complete=True))):
        await ensure_driver_sources("signed in")

    mine, other = [await DataSource.get_by_id(source.id) for source in parked]
    assert mine.error_code is None and mine.is_due()
    assert other.error_code == "access_denied"


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_each_staffed_desk_gets_one_source_and_a_plain_project_none():
    desk, plain = mint_uuid(), mint_uuid()
    rows = [
        {"id": desk, "name": "Desk", "helpdesk": {"enabled": True, "display_name": "Acme Support"}},
        {"id": plain, "name": "Plain", "helpdesk": None},
    ]
    await DataDriver.get("helpdesk")
    with patch.object(HubProxy, "walk", new=AsyncMock(return_value=HubWalk(rows=rows, complete=True))):
        first = await ensure_driver_sources("test")
        again = await ensure_driver_sources("test")

    assert (first, again) == (1, 0)
    made = await DataSource.find_for_account("helpdesk", "desk_project_id", desk)
    assert made is not None and made.name == "Acme Support"
    assert await DataSource.find_for_account("helpdesk", "desk_project_id", plain) is None


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_an_incomplete_hub_answer_makes_nothing():
    await DataDriver.get("helpdesk")
    rows = [{"id": mint_uuid(), "helpdesk": {"enabled": True}}]
    with patch.object(HubProxy, "walk", new=AsyncMock(return_value=HubWalk(rows=rows, complete=False))):
        assert await ensure_driver_sources("test") == 0


@pytest.mark.asyncio
@pytest.mark.timeout(30)  # do not increase timeout without approval
async def test_an_agents_box_retries_its_desk_source_refused_before_sign_in():
    """A deployed agent's desk source may be read once before the box has signed in: the 401 parks it. The sign-in
    hook retries it there (the box makes no source of its own), or the agent never sees a ticket."""
    from flow_sdk.ingest.driver_registry import asset_module

    desk = mint_uuid()
    rows = [{"id": desk, "name": desk, "helpdesk": {"enabled": True}}]
    await DataDriver.get("helpdesk")
    with patch.object(HubProxy, "walk", new=AsyncMock(return_value=HubWalk(rows=rows, complete=True))):
        await ensure_driver_sources("test")
    parked = await DataSource.find_for_account("helpdesk", "desk_project_id", desk)
    parked.health, parked.error_code = SourceHealth.CONFIG_ERROR.value, "access_denied"
    await parked.save_runtime()

    source_module = asset_module("helpdesk", "source")
    with patch.object(source_module, "try_read_agent_login", return_value="agent-1"):
        assert await ensure_driver_sources("signed in") == 0

    after = await DataSource.find_for_account("helpdesk", "desk_project_id", desk)
    assert after.error_code is None and after.is_due()

"""The startup steps no request waits for run once the port is open, and a shutdown ends them first."""

from __future__ import annotations

import asyncio
import logging

import pytest

from flow_sdk.builtin.data_source import DataSource
from flow_sdk.ingest import bus_sources
from flow_sdk.server import app
from flow_sdk.server.routes import bootstrap
from flow_sdk.tags import on_tag
from flow_sdk.tasks import runtime
from tests.unit.test_factory_reset_builtin_rows import throwaway_db  # noqa: F401

# do not increase timeout without approval
pytestmark = pytest.mark.timeout(30)


async def _nothing() -> None:
    pass


@pytest.fixture
async def held_channels(monkeypatch):
    """``_ensure_own_channels``, the first step after the bind, waits until the test lets it go."""
    started, release = asyncio.Event(), asyncio.Event()

    async def _held() -> None:
        started.set()
        await release.wait()

    monkeypatch.setattr(app, "_ensure_own_channels", _held)
    monkeypatch.setattr(app, "_start_agent_server", _nothing)
    monkeypatch.setattr(app, "_start_bus_sources", _nothing)
    monkeypatch.setattr(app, "_wait_for_first_page", _nothing)
    monkeypatch.setattr(app, "_AFTER_BIND_TASK", asyncio.create_task(app._start_after_bind()))
    await started.wait()
    return release


async def test_a_shutdown_during_the_startup_starts_nothing_more(held_channels, monkeypatch):
    begun: list[str] = []

    async def _scanner() -> None:
        begun.append("scanner")

    monkeypatch.setattr(app, "_start_notification_scanner", _scanner)
    task = app._AFTER_BIND_TASK

    await app._stop_after_bind()
    held_channels.set()
    await asyncio.sleep(0)

    assert task.cancelled()
    assert app._AFTER_BIND_TASK is None
    assert begun == []


async def test_stopping_twice_is_harmless(held_channels):
    await app._stop_after_bind()
    await app._stop_after_bind()


async def test_a_first_boot_brings_the_persons_channels_to_a_page_already_open(throwaway_db):  # noqa: F811
    """A page may ask between the port opening and the rows being made: it sees none, then hears of both."""
    assert await DataSource.get_all() == []
    heard: list[str] = []
    stop = on_tag("entity.created", lambda event: heard.append(str(event.target)), target="data_source:*")
    try:
        await app._ensure_own_channels()
    finally:
        stop()

    sources = await DataSource.get_all()
    assert len(sources) == 2, [source.provider for source in sources]
    assert set(heard) == {f"data_source:{source.id}" for source in sources}, "an open page was not told"

    await app._ensure_own_channels()
    assert len(await DataSource.get_all()) == 2, "the next boot makes no second pair"


async def test_the_background_steps_wait_for_the_first_page(monkeypatch):
    served = asyncio.Event()
    monkeypatch.setattr(bootstrap, "first_bootstrap_served", served)
    waiting = asyncio.create_task(app._wait_for_first_page())
    await asyncio.sleep(0)
    assert not waiting.done()

    served.set()
    await waiting


async def test_a_server_no_page_opens_goes_on(monkeypatch):
    monkeypatch.setattr(bootstrap, "first_bootstrap_served", asyncio.Event())
    monkeypatch.setattr(app, "FIRST_PAGE_WAIT_S", 0.01)

    await app._wait_for_first_page()


async def test_task_events_are_heard_before_the_drivers_load():
    """Nothing repeats a ``task.created``; what the bus tells a source, its next poll reads anyway."""
    runtime.stop()
    try:
        runtime.start(watchdog=False, sources=False)
        assert runtime._UNSUBSCRIBE and not bus_sources._UNSUBSCRIBE

        await app._start_bus_sources()
        assert bus_sources._UNSUBSCRIBE
    finally:
        runtime.stop()
    assert not bus_sources._UNSUBSCRIBE


async def test_a_step_that_fails_after_the_bind_is_logged(caplog):
    async def _fails() -> None:
        raise ImportError("no such service")

    with caplog.at_level(logging.ERROR):
        task = asyncio.create_task(_fails())
        task.add_done_callback(app._log_after_bind_failure)
        await asyncio.wait([task])
        await asyncio.sleep(0)

    assert "no such service" in caplog.text


async def test_a_row_changed_while_the_schemas_are_built_is_in_the_first_page(throwaway_db, monkeypatch):  # noqa: F811
    """The build takes seconds off the loop, so a login can land inside it."""
    user, *_ = await bootstrap._ensure_local_entities()
    bootstrap.invalidate_bootstrap_cache()
    loop = asyncio.get_running_loop()

    async def _rename() -> None:
        user.name = "Signed in meanwhile"
        await user.save()

    def _build() -> list[dict[str, object]]:
        asyncio.run_coroutine_threadsafe(_rename(), loop).result(timeout=10)
        return []

    monkeypatch.setattr(bootstrap, "build_all_type_payloads", _build)
    try:
        page = await bootstrap.initialize_bootstrap()
        assert page.user["name"] == "Signed in meanwhile"
    finally:
        bootstrap.invalidate_bootstrap_cache(reset_local_entities=True)

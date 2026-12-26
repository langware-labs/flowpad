"""The app a conversation needs, on its row; and the app a channel brings along in its own folder."""

from __future__ import annotations

from pathlib import Path

import pytest

from flow_sdk.app.actions.flow_message_action import _process_single_hub_message
from flow_sdk.asset_exchange.possession import entity_of
from flow_sdk.builtin import required_app
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.conversation_channel import channel_spec
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.ingest.driver_registry import load_driver
from flow_sdk.ingest.driver_runtime import DRIVERS
from flow_sdk.tags import relay
from flow_sdk.tags.bus import drain, event_bus
from tests.unit.asset_exchange import conftest
from tests.unit.asset_exchange.conftest import DANA, row_at, write_channel, write_web_app

pytestmark = [pytest.mark.timeout(30), pytest.mark.long]  # ~1-2s each: real indexings of real files

room = conftest.room

SOURCE = "from flow_sdk.sources.families import RecordSource\n\n\nclass Pager(RecordSource):\n    provider = \"pager\"\n"


def write_app(root: Path) -> Path:
    return write_web_app(root, kind="application.web.conversation")


@pytest.fixture
def listening(monkeypatch):
    monkeypatch.setattr(relay, "tell_app", lambda tag, target, data=None: event_bus.emit(tag, target, data or {}))  # this is the app
    required_app.start()
    yield
    while required_app._UNSUBSCRIBE:
        required_app._UNSUBSCRIBE.pop()()


async def _on_the_row(room):
    await drain()
    return (await Conversation.get_one({"id": str(room.conversation.id)})).required_app


async def _dana_needs(room, asset) -> None:
    """Her message is pulled from the hub, as after this machine was offline: nothing live announces it."""
    message = await room.says(DANA, "asset_need", asset)
    raw = message.model_dump(mode="json", exclude={"expand"})
    await FlowMessage.delete(message)
    await _process_single_hub_message(raw)


async def test_it_is_on_the_row_from_needed_to_installed_to_removed(room, listening):
    asset, share = await room.danas("micro_app", write_app)
    await _dana_needs(room, asset)
    needed = await _on_the_row(room)
    assert (needed.typeid, needed.name, needed.local) == (asset.typeid, "Review board", "")

    await room.arrives(share, DANA)
    here = await room.conversation.assets.install(asset.typeid)
    assert (await _on_the_row(room)).local == here
    await room.conversation.assets.remove(asset.typeid)
    assert (await _on_the_row(room)).local == ""


async def test_what_one_asks_for_oneself_is_on_the_row_too(room, listening):
    mine = await room.folder("mine")
    app = await room.index(mine, "micro_app", write_app(Path(mine.fs_storage_mount_path)))
    await room.conversation.assets.need(app)
    assert (await _on_the_row(room)).local == str(app.typeid)


async def test_a_web_app_that_is_no_conversation_app_never_draws_it(room, listening):
    asset, share = await room.danas("micro_app", write_web_app)
    await _dana_needs(room, asset)
    await room.arrives(share, DANA)
    await room.conversation.assets.install(asset.typeid)
    assert await _on_the_row(room) is None


async def test_a_channel_brings_its_own_app(room):
    def make(root: Path) -> Path:
        channel = write_channel(root, SOURCE)
        write_app(channel)
        return channel

    asset, share = await room.danas("data_driver", make)
    await _dana_needs(room, asset)
    await room.arrives(share, DANA)
    folder = Path((await entity_of(await room.conversation.assets.install(asset.typeid))).asset_ref)
    app = await row_at("micro_app", folder / "agentic-assets/webapp/review-board")
    DRIVERS.register(load_driver(folder))
    try:
        assert channel_spec("pager").app == str(app.typeid)
    finally:
        DRIVERS.unregister("pager")

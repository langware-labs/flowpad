"""A paused source sends nothing: pausing is a person's decision, and it covers what goes out too."""
import pytest

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.builtin.data_source import SourceStatus
from flow_sdk.ingest.testing import make_data_source
from tests.unit._stream_inbox_matrix import double_for

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30), pytest.mark.usefixtures("fresh_user_scope")]  # do not increase timeout without approval


async def test_a_paused_source_sends_nothing(monkeypatch):
    with double_for("telegram") as double:  # the driver's own loopback Bot API
        monkeypatch.setattr(DataDriver.loaded("telegram"), "credentials_for", double.credentials)
        source = make_data_source("telegram", name="paused line", config=dict(double.config),
                                  status=SourceStatus.DISABLED.value, **dict(double.fields))
        await source.save()

        with pytest.raises(RuntimeError, match="disabled"):
            await source.send_text(to=double.sender, text="hello")
        assert double.sent() == []
        await source.delete()  # the double's bot is one account: a later test of it would adopt this source

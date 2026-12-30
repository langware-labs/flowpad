"""A source never writes to a person it has blocked (pentest 1228-SPEND-2)."""
import uuid

import pytest

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.builtin.data_source import SourceStatus
from flow_sdk.ingest.testing import make_data_source
from tests.unit._stream_inbox_matrix import double_for

ALLOWED, BLOCKED = "111222333", "-100123"  # two chats the telegram double's bot can post into


async def test_a_source_sends_nothing_to_a_person_it_has_blocked(monkeypatch, fresh_user_scope):
    with double_for("telegram") as double:
        monkeypatch.setattr(DataDriver.loaded("telegram"), "credentials_for", double.credentials)
        source = make_data_source(
            "telegram", name=f"blocked {uuid.uuid4().hex[:6]}", config=dict(double.config),
            **{**dict(double.fields), "status": SourceStatus.ACTIVE.value, "blocked_senders": [BLOCKED]},
        )
        await source.save()
        await source.send_text(to=ALLOWED, text="to allowed")

        with pytest.raises(PermissionError, match="blocked"):
            await source.send_text(to=BLOCKED, text="to blocked")
        assert [m["text"] for m in double.sent()] == ["to allowed"]
        await source.delete()  # the double's bot is one account: a later test of it would adopt this source

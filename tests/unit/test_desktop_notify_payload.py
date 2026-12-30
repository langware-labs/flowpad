"""The generic desktop-notification payload: `level` is carried only when it says something."""

from unittest.mock import AsyncMock

import pytest

from flow_sdk.notifications import desktop
from flow_sdk.notifications.desktop import build_desktop_payload

pytestmark = pytest.mark.timeout(5)  # do not increase timeout without approval


def test_an_info_notification_carries_no_level():
    """Every existing caller sends info; their payloads must not change shape."""
    assert build_desktop_payload(title="t", body="b") == {"title": "t", "body": "b"}
    assert build_desktop_payload(title="t", body="b", level="info") == {"title": "t", "body": "b"}


def test_a_warning_says_so():
    """What makes the renderer keep it in the footer warnings list, not only toast it."""
    assert build_desktop_payload(title="t", body="b", level="warning")["level"] == "warning"


@pytest.mark.asyncio
async def test_only_an_arrival_says_what_it_is_about(monkeypatch):
    """`about` is what puts buttons in a notice: a caller of the open `desktop-notify` action cannot say it."""
    sent = AsyncMock()
    monkeypatch.setattr(desktop, "broadcast_ui_command", sent)
    about = {"kind": "conversation.message", "conversation": "c", "message": "m"}
    await desktop.notify_desktop("message", title="t", body="b", about=about)
    await desktop.notify_desktop_raw("message", {"title": "t", "body": "b", "about": about})
    assert [call.kwargs["info"].get("about") for call in sent.await_args_list] == [about, None]

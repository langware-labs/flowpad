"""What a page's request leaves in the App access conversation: one message per page, from Flowpad, updated in place.

Real rows in the test database; only the desktop notification is caught. Who may ask and answer:
``test_page_access.py``."""

from __future__ import annotations

import pytest

from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.conversation_channel import APP_ACCESS
from flow_sdk.builtin.flow_message import FlowMessage
from flow_sdk.core.webapp import page_access
from flow_sdk.notifications import desktop
from tests.pytest_plugin import async_context
from tests.unit.test_page_access import clock  # noqa: F401

pytestmark = pytest.mark.timeout(5)  # do not increase timeout without approval

PAGE, OTHER = "http://localhost:5173", "http://localhost:7000"


@pytest.fixture
def shown(monkeypatch) -> list[dict]:
    raised: list[dict] = []

    async def show(_type, **payload):
        raised.append(payload)

    monkeypatch.setattr(desktop, "notify_desktop", show)
    page_access.reset_for_tests()
    yield raised
    page_access.reset_for_tests()


async def _messages() -> tuple[Conversation, list[FlowMessage]]:
    [conv] = await Conversation.get_all({"match": {"channel": APP_ACCESS.name}})
    return conv, await FlowMessage.sent_in(conv.id)


async def _of(origin: str) -> FlowMessage:
    _, messages = await _messages()
    [message] = [m for m in messages if m.page_access.origin == origin]
    return message


@async_context
async def test_a_page_has_one_message_and_only_what_is_new_is_announced(shown, clock):  # noqa: F811
    await page_access.ask(PAGE, "/dashboard", again=False)
    first = await _of(PAGE)
    conv, _ = await _messages()
    times = first.page_access.times  # the test database may hold this page from an earlier test
    assert (first.sender_name, first.text) == ("Flowpad", "localhost:5173 asks to use Flowpad")
    assert not first.is_read and not first.attachment and first.sender.address == ""
    assert first.page_access.status == "open" and first.page_access.closes_at
    assert [n["title"] for n in shown] == ["Flowpad"]
    assert shown[0]["click_target"]["pointer"] == conv.id, "the click opens the table, not the message"

    first.is_read = True
    await first.save()
    clock[0] += page_access.OPEN_FOR_S + 1  # nobody answered; it asks again by itself
    await page_access.ask(PAGE, "/settings", again=False)
    again = await _of(PAGE)
    assert (again.id, again.is_read, again.sent_at, len(shown)) == (first.id, True, first.sent_at, 1)
    assert (again.page_access.times, again.page_access.path) == (times + 1, "/settings")

    await page_access.ask(OTHER, "/", again=False)
    await page_access.ask(PAGE, "/", again=True)  # its button was pressed: what it asked in silence is said now
    pressed = await _of(PAGE)
    assert (pressed.id, pressed.is_read, len(shown)) == (first.id, False, 3)
    assert pressed.sent_at > (await _of(OTHER)).sent_at and pressed.page_access.times == times + 1


@async_context
async def test_an_answer_is_kept_and_a_restart_leaves_the_history(shown):
    await page_access.ask(PAGE, "/", again=False)
    request = (await _of(PAGE)).page_access
    await page_access.decide(request.id, "approve")
    kept = (await _of(PAGE)).page_access
    assert (kept.status, kept.closes_at) == ("approved", None)

    page_access.reset_for_tests()  # what a restart does to the memory
    assert page_access.pages() == [] and (await _of(PAGE)).page_access.status == "approved"
    await page_access.ask(PAGE, "/", again=False)
    asked = (await _of(PAGE)).page_access
    assert (asked.status, asked.times) == ("open", kept.times + 1)
    assert len(shown) == 2, "the first request after a restart is announced again"

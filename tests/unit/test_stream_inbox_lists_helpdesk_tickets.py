"""The user's stream inbox lists the help-desk tickets on this machine, whoever owns them (an agent of the desk
may own the ticket it answers); any other conversation an agent owns stays out of it."""

from types import SimpleNamespace

import pytest

from flow_sdk.builtin.conversation import ConversationKind
from flow_sdk.stream_inbox import in_stream_inbox_of

USER = "user-11111111-1111-4111-8111-111111111111"
AGENT = "agent-22222222-2222-4222-8222-222222222222"


@pytest.mark.parametrize(
    ("owner", "kind", "listed"),
    [
        (USER, ConversationKind.DIRECT, True),
        (None, ConversationKind.DIRECT, True),
        (AGENT, ConversationKind.HELPDESK, True),
        (AGENT, ConversationKind.DIRECT, False),
    ],
)
def test_who_the_user_stream_inbox_lists(owner, kind, listed):
    assert in_stream_inbox_of(SimpleNamespace(owner=owner, kind=kind), USER) is listed

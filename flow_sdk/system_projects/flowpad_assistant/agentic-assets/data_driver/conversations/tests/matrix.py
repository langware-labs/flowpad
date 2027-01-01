"""The ``conversations`` source's case in the data source matrix, and its ``Double``: a hub handed to the
source as its transport, signed in as an agent's Identity, with conversations a person writes into and the
answers the source posted."""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Optional

from flow_sdk.cloud_client.shared.errors import HubError
from flow_sdk.sources.credentials import ResolvedSecrets
from flow_sdk.sources.errors import NotFound
from flow_sdk.sources.hub_conversations import hub_refusal

from .test_conversations_source import AGENT, CONVERSATION, IDENTITY, MSG, PERSON, ROW, ConversationsSource, _Hub


class _AgentHub:
    """The hub as an agent's Identity reaches it, as a ``HubTransport``: the conversations it holds a role
    on, each one's messages, and its own answers."""

    def __init__(self) -> None:
        #: conversation id → its list row; ``messages`` holds that conversation's, oldest first.
        self.rows: dict[str, dict] = {}
        self.messages: dict[str, list[dict]] = {}
        self.posts: list[dict] = []
        #: The statuses the next reads answer, one each.
        self.failures: list[int] = []
        self._clock = datetime.now(timezone.utc)

    def now(self) -> str:
        """The hub's clock: never the same stamp twice."""
        self._clock = max(datetime.now(timezone.utc), self._clock + timedelta(microseconds=1))
        return self._clock.isoformat(timespec="microseconds")

    def write(self, conversation: str, text: str, sender: str) -> dict:
        now = self.now()
        row = self.rows.setdefault(conversation, {"id": conversation, "kind": "direct", "status": "open"})
        message = {"id": str(uuid.uuid4()), "text": text, "sender_id": sender, "created_date": now, "updated_date": now}
        self.messages.setdefault(conversation, []).append(message)
        row.update(message_count=len(self.messages[conversation]), updated_date=now)
        return message

    async def get(self, entity_type, entity_id, action, *, params=None, sub_path=None):
        if self.failures:
            status = self.failures.pop(0)
            raise hub_refusal(HubError(status, "the service failed"), signed_in=True)
        if (entity_type, entity_id, action) == ("conversation", "", ""):
            return [dict(row) for row in self.rows.values()]
        if entity_type == "conversation" and action == "messages" and entity_id in self.messages:
            return [dict(message) for message in self.messages[entity_id]]
        raise NotFound(f"no {entity_type}/{entity_id}/{action} for this Identity")

    async def post(self, entity_type, payload, entity_id, action, *, sub_path=None):
        if (entity_type, action) != ("conversation", "add_message") or entity_id not in self.rows:
            raise NotFound("no such conversation")
        message = self.write(entity_id, payload["text"], IDENTITY)
        self.posts.append({"to": entity_id, "text": payload["text"], "thread": entity_id, "external_id": message["id"]})
        return dict(message)

    def me(self) -> str:
        return IDENTITY

    async def agent(self) -> str:
        return AGENT


class Double:
    """conversations as a test double: the hub behind the source's transport, on a machine signed in as an
    agent's Identity. A person's conversation with the agent is the thread."""

    provider = "conversations"

    #: The stranger who writes in: a person's hub id.
    sender = PERSON

    def __init__(self) -> None:
        self.hub = _AgentHub()
        self.config: dict = {}
        self.fields: dict = {}
        self._built = None
        #: person → the conversation they have with the agent.
        self._open: dict[str, str] = {}

    def __enter__(self) -> "Double":
        self._built = ConversationsSource.__dict__["build"]
        ConversationsSource.build = classmethod(lambda cls, binding: cls(binding, hub=self.hub))
        return self

    def __exit__(self, *exc) -> None:
        built, self._built = self._built, None
        if built is not None:
            ConversationsSource.build = built

    async def credentials(self, _row) -> ResolvedSecrets:
        """The login is the transport's: a conversations row holds no credential."""
        return ResolvedSecrets()

    def deliver(self, text: str, *, sender: str, thread: Optional[str] = None) -> dict:
        """``sender`` writes into conversation ``thread``, or into the one they have with the agent (their
        first word opens it): the next pass reads it."""
        conversation = thread or self._open.setdefault(sender, str(uuid.uuid4()))
        message = self.hub.write(conversation, text, sender)
        return {"external_id": message["id"], "thread": conversation}

    def sent(self) -> list[dict]:
        """Every answer the source posted to a conversation, oldest first."""
        return list(self.hub.posts)

    def fail_next(self, status: int) -> None:
        """The hub answers the next read with ``status``, once."""
        self.hub.failures.append(status)


@contextmanager
def case(monkeypatch, tmp_path):
    now = datetime.now(timezone.utc).isoformat()
    fake = _Hub([{**ROW, "updated_date": now}], {CONVERSATION: [{**MSG, "created_date": now, "updated_date": now}]})
    monkeypatch.setattr(ConversationsSource, "build", classmethod(lambda cls, binding: cls(binding, hub=fake)))
    yield {
        "config": {},
        "min_items": 1,
        "send": {"to": CONVERSATION, "text": "matrix send"},
    }

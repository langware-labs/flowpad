"""The ``helpdesk`` source's case in the data source matrix, and its ``Double``: a hub desk handed to the
source as its transport, with tickets a requester writes into and the answers the source posted."""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Optional

from flow_sdk.cloud_client.shared.errors import HubError
from flow_sdk.sources.credentials import ResolvedSecrets
from flow_sdk.sources.errors import NotFound

from .test_helpdesk_source import DESK, GUEST, ME, MSG, POOL, TICKET, HelpdeskSource, _Hub, hub_refusal


class _Desk:
    """One desk on the hub, as a ``HubTransport``: its queue, each ticket's messages, pickup and answer."""

    def __init__(self) -> None:
        #: ticket id → its queue row; ``messages`` holds that ticket's, oldest first.
        self.tickets: dict[str, dict] = {}
        self.messages: dict[str, list[dict]] = {}
        self.posts: list[dict] = []
        #: The statuses the next reads answer, one each.
        self.failures: list[int] = []
        self._clock = datetime.now(timezone.utc)

    def now(self) -> str:
        """The hub's clock: never the same stamp twice."""
        self._clock = max(datetime.now(timezone.utc), self._clock + timedelta(microseconds=1))
        return self._clock.isoformat(timespec="microseconds")

    def write(self, ticket: str, text: str, sender: str) -> dict:
        now = self.now()
        row = self.tickets.setdefault(
            ticket,
            {"conversation_id": ticket, "initiated_by": sender, "status": "open", "picked_up_by": [], "created_at": now},
        )
        message = {"id": str(uuid.uuid4()), "text": text, "sender_id": sender, "created_date": now, "updated_date": now}
        self.messages.setdefault(ticket, []).append(message)
        row.update(message_count=len(self.messages[ticket]), updated_at=now, preview=text)
        return message

    async def get(self, entity_type, entity_id, action, *, params=None, sub_path=None):
        if self.failures:
            status = self.failures.pop(0)
            raise hub_refusal(HubError(status, "the service failed"), signed_in=True)
        if (entity_type, entity_id, action) == ("project", DESK, "helpdesk_conversations"):
            return [dict(row) for row in self.tickets.values()]
        if entity_type == "conversation" and action == "messages" and entity_id in self.messages:
            return [dict(message) for message in self.messages[entity_id]]
        raise NotFound(f"no {entity_type}/{entity_id}/{action} on this desk")

    async def post(self, entity_type, payload, entity_id, action, *, sub_path=None):
        if entity_type != "conversation" or entity_id not in self.tickets:
            raise NotFound("no such ticket")
        if action == "pickup":
            if ME not in self.tickets[entity_id]["picked_up_by"]:
                self.tickets[entity_id]["picked_up_by"].append(ME)
            return {}
        if action != "add_message":
            raise NotFound(f"no conversation/{action} on this desk")
        message = self.write(entity_id, payload["text"], ME)
        self.posts.append({"to": entity_id, "text": payload["text"], "thread": entity_id, "external_id": message["id"]})
        return dict(message)

    def me(self) -> str:
        return ME

    async def agent(self) -> str:
        return ""


class Double:
    """helpdesk as a test double: the hub desk behind the source's transport. A requester's ticket is the
    conversation; the source reads and answers as a person on the desk's team."""

    provider = "helpdesk"

    #: The stranger who writes in: a requester's hub id.
    sender = GUEST

    def __init__(self) -> None:
        self.desk = _Desk()
        self.config: dict = {"desk_project_id": DESK}
        self.fields: dict = {}
        self._built = None
        #: requester → the ticket they have open.
        self._open: dict[str, str] = {}

    def __enter__(self) -> "Double":
        self._built = HelpdeskSource.__dict__["build"]
        HelpdeskSource.build = classmethod(lambda cls, binding: cls(binding, hub=self.desk))
        return self

    def __exit__(self, *exc) -> None:
        built, self._built = self._built, None
        if built is not None:
            HelpdeskSource.build = built

    async def credentials(self, _row) -> ResolvedSecrets:
        """The login is the transport's: a help-desk row holds no credential."""
        return ResolvedSecrets()

    def deliver(self, text: str, *, sender: str, thread: Optional[str] = None) -> dict:
        """``sender`` writes into ticket ``thread``, or into the ticket they have open (their first word
        opens it): the next pass reads it."""
        ticket = thread or self._open.setdefault(sender, str(uuid.uuid4()))
        message = self.desk.write(ticket, text, sender)
        return {"external_id": message["id"], "thread": ticket}

    def sent(self) -> list[dict]:
        """Every answer the source posted to a ticket, oldest first."""
        return list(self.desk.posts)

    def fail_next(self, status: int) -> None:
        """The hub answers the next read with ``status``, once."""
        self.desk.failures.append(status)


@contextmanager
def case(monkeypatch, tmp_path):
    now = datetime.now(timezone.utc).isoformat()
    fake = _Hub(pool=[{**POOL[0], "updated_at": now}], messages=[{**MSG, "created_date": now, "updated_date": now}])
    monkeypatch.setattr(HelpdeskSource, "build", classmethod(lambda cls, binding: cls(binding, hub=fake)))
    yield {
        "config": {"desk_project_id": DESK},
        "min_items": 1,
        "send": {"to": TICKET, "text": "matrix send"},
    }

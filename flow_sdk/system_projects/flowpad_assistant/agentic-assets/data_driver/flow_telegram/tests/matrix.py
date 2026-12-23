"""The ``flow_telegram`` source's case in the data source matrix, and the ``Double`` behind it: the hub a
transport double, the account linked. Its messages are handed to it by the hub's ``@telegram`` webhook
(``/api/v1/data_source/<id>/webhook``), never synced."""

from __future__ import annotations

import json
import time
from contextlib import contextmanager
from typing import Optional

import pytest

from flow_sdk.sources.credentials import ResolvedSecrets

from .test_flow_telegram_source import ME, FlowTelegramSource, _Hub, _update

CLAIM = "C1"
#: Where the hub hands a claim's message: this source's own webhook, the hub having checked the vendor's signature.
WEBHOOK_PATH = "/api/v1/data_source/{source_id}/webhook"
HEADERS = {"content-type": "application/json"}


class Double:
    """flow_telegram as a test double: the hub's claim, already proven for ``sender``. ``deliver`` is the delivery
    the hub makes for one Telegram message (a Bot API ``Update``); ``sent`` is what the driver sent back through
    the claim. The hub does not post it — the caller hands ``body`` to the backend being tested."""

    provider = "flow_telegram"
    #: The linked account: the only one the claim admits.
    sender = ME

    def __init__(self):
        self.hub = _Hub()
        self.hub.claims[CLAIM] = {"id": CLAIM, "status": "active", "code": "", "claim": {"kind": "user", "key": ME}, "sender": ME}
        self.config: dict = {"claim_id": CLAIM, "sender": ME}
        self.fields: dict = {}
        self._patch = pytest.MonkeyPatch()
        self._delivered = 0

    def __enter__(self) -> "Double":
        hub = self.hub
        self._patch.setattr(FlowTelegramSource, "build", classmethod(lambda cls, binding: cls(binding, hub=hub)))
        return self

    def __exit__(self, *exc):
        self._patch.undo()

    async def credentials(self, _row) -> ResolvedSecrets:
        """The platform's credentials stay at the hub: a source here reads with none."""
        return ResolvedSecrets()

    def deliver(self, text: str, *, sender: str, thread: Optional[str] = None) -> dict:
        """A private message from ``sender`` arriving now. The person IS the conversation, so the thread is
        the sender; ``thread`` (a delivered ``external_id``) makes it a reply quoting that message."""
        self._delivered += 1
        quoted = int(thread.split(":", 1)[-1]) if thread and thread.split(":", 1)[-1].isdigit() else 0
        update = _update(text, sender=sender, message_id=self._delivered, reply_to=quoted)
        update["message"]["date"] = int(time.time())  # now: a message dated before the channel was bound is history
        raw = json.dumps(update).encode()
        return {"external_id": f"{sender}:{self._delivered}", "thread": sender, "path": WEBHOOK_PATH, "body": raw, "headers": dict(HEADERS)}

    def sent(self) -> list[dict]:
        """Every message the driver sent through the claim, oldest first; ``thread`` is the message it answered."""
        return [
            {"to": ME, "text": text, "thread": quoted or None, "external_id": f"OUT{n}"}
            for n, (_claim, text, quoted) in enumerate(self.hub.replies, start=1)
        ]


@contextmanager
def case(monkeypatch, tmp_path):
    with Double() as double:
        yield {"config": double.config, "min_items": 0, "send": {"to": ME, "text": "matrix send"}, "double": double}

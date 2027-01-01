"""The ``flow_whatsapp`` source's case in the data source matrix, and the ``Double`` behind it: the hub a
transport double, the account linked. Its messages are handed to it by the hub's ``@whatsapp`` webhook
(``/api/v1/data_source/<id>/webhook``), never synced."""

from __future__ import annotations

import json
import time
from contextlib import contextmanager
from typing import Optional

import pytest

from flow_sdk.sources.credentials import ResolvedSecrets

from .test_flow_whatsapp_source import PHONE, FlowWhatsAppSource, _Hub, _meta

CLAIM = "C1"
#: Where the hub hands a claim's message: this source's own webhook, the hub having checked the vendor's signature.
WEBHOOK_PATH = "/api/v1/data_source/{source_id}/webhook"
HEADERS = {"content-type": "application/json"}


class Double:
    """flow_whatsapp as a test double: the hub's claim, already proven for ``sender``. ``deliver`` is the delivery
    the hub makes for one WhatsApp message (Meta's envelope); ``sent`` is what the driver sent back through
    the claim. The hub does not post it — the caller hands ``body`` to the backend being tested."""

    provider = "flow_whatsapp"
    #: The linked account: the only one the claim admits.
    sender = PHONE

    def __init__(self):
        self.hub = _Hub()
        self.hub.claims[CLAIM] = {"id": CLAIM, "status": "active", "code": "", "claim": {"kind": "user", "key": PHONE}, "sender": PHONE}
        self.config: dict = {"claim_id": CLAIM, "wa_id": PHONE}
        self.fields: dict = {}
        self._patch = pytest.MonkeyPatch()
        self._delivered = 0

    def __enter__(self) -> "Double":
        hub = self.hub
        self._patch.setattr(FlowWhatsAppSource, "build", classmethod(lambda cls, binding: cls(binding, hub=hub)))
        return self

    def __exit__(self, *exc):
        self._patch.undo()

    async def credentials(self, _row) -> ResolvedSecrets:
        """The platform's credentials stay at the hub: a source here reads with none."""
        return ResolvedSecrets()

    def deliver(self, text: str, *, sender: str, thread: Optional[str] = None) -> dict:
        """A text from ``sender`` arriving now. The person IS the conversation, so the thread is the
        sender; ``thread`` (a delivered ``external_id``) makes it a reply quoting that message."""
        self._delivered += 1
        message = {"id": f"wamid.{self._delivered}", "from": sender, "timestamp": str(int(time.time())), "type": "text", "text": {"body": text}}
        if thread and thread.startswith("wamid."):
            message["context"] = {"id": thread}
        raw = json.dumps(_meta(message)).encode()
        return {"external_id": message["id"], "thread": sender, "path": WEBHOOK_PATH, "body": raw, "headers": dict(HEADERS)}

    def sent(self) -> list[dict]:
        """Every message the driver sent through the claim, oldest first; ``thread`` is the message it answered."""
        return [
            {"to": PHONE, "text": text, "thread": quoted or None, "external_id": f"OUT{n}"}
            for n, (_claim, text, quoted) in enumerate(self.hub.replies, start=1)
        ]


@contextmanager
def case(monkeypatch, tmp_path):
    with Double() as double:
        yield {"config": double.config, "min_items": 0, "send": {"to": PHONE, "text": "matrix send"}, "double": double}

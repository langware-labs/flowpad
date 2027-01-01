"""The Cc line on the wire: Outlook's new message and ``createReply`` drafts, and the one rule every mail
source shares (``EmailAddressing.copies``) -- each person once, never the To address or our own."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.ingest.driver_registry import asset_module
from flow_sdk.sources.credentials import AuthShape, ResolvedSecrets
from flow_sdk.sources.testing.http import local_http_server

pytestmark = pytest.mark.timeout(30)  # do not increase timeout without approval

ME = "me@outlook.test"


class _Graph:
    """Microsoft Graph's draft calls: keeps the body each draft was created with."""

    def __init__(self):
        self.drafts: list[tuple[str, dict]] = []

    def __call__(self, path, headers):
        route, body = path.partition("?")[0], json.loads(headers.get("_body") or "{}")
        if route.endswith("/send"):
            return 202, b"", {}
        if headers.get("_method") == "POST":
            self.drafts.append((route, body.get("message", body)))
            answer = {"id": "D1", "internetMessageId": "<sent@x.test>", "conversationId": "C1"}
        else:
            answer = {"value": [{"id": "G1"}]}
        return 200, json.dumps(answer).encode(), {"Content-Type": "application/json"}


@pytest.mark.asyncio
@pytest.mark.parametrize("in_reply_to, route", [("", "/me/messages"), ("<m1@x.test>", "/me/messages/G1/createReply")])
async def test_outlook_copies_each_person_once_and_never_the_author_or_us(monkeypatch, in_reply_to, route):
    driver, graph = DataDriver.loaded("outlook"), _Graph()

    async def token(_row):
        return ResolvedSecrets(shape=AuthShape.CONNECTOR, token=SecretStr("t"))

    monkeypatch.setattr(driver, "credentials_for", token)
    row = SimpleNamespace(id="outlook-source", provider="outlook", account_key="", account_identities=["alias@outlook.test"], config={"address": ME})
    with local_http_server(graph) as base:
        monkeypatch.setattr(asset_module("outlook"), "GRAPH_API_BASE", base)
        await driver.send(
            row, thread_key="", to="robin@x.test", text="hi", in_reply_to=in_reply_to,
            cc=f"dana@x.test, Robin@x.test, {ME}, Alias@outlook.test, DANA@x.test",
        )
    ((sent_to, draft),) = graph.drafts
    assert sent_to == route
    assert draft["ccRecipients"] == [{"emailAddress": {"address": "dana@x.test"}}]


@pytest.mark.asyncio
async def test_the_hub_mailbox_copies_each_person_once_and_never_the_author_or_itself(monkeypatch):
    source, own, bodies = asset_module("cloud_email").CloudEmailSource, "agent@flowpad.test", []

    class Mailbox:
        async def reply(self, _agent_id, _message_id, body):
            bodies.append(body)
            return {"message_id": "<sent@x.test>", "thread_id": "t-1"}

    monkeypatch.setattr(source, "build", classmethod(lambda cls, binding: cls(binding, mailbox=Mailbox())))
    row = SimpleNamespace(id="hub-mail", provider="cloud_email", name="", account_key="", account_identities=[], owner=None,
                          config={"agent_id": "11111111-1111-4111-8111-111111111111", "address": own})
    await DataDriver.loaded("cloud_email").send(
        row, thread_key="", to="robin@x.test", text="hi", in_reply_to="<m1@x.test>", cc=f"dana@x.test, Robin@x.test, {own}"
    )
    assert bodies[0]["cc"] == ["dana@x.test"]

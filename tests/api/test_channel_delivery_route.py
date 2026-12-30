"""``POST /api/v1/data_source/<source id>/webhook`` — an event a hub webhook claim routed to ONE channel.

The hub checked the vendor's signature at its edge and cut the batch into one event per message, so the
event reaches its channel by id, with no vendor signature to check here; a channel that is not on this
instance answers 404 (the hub counts a misroute, never a delivery). WhatsApp on Flowpad's number is the channel:
the person's message lands in its items, once.
"""
from __future__ import annotations

import json
import uuid

import pytest

from flow_sdk.builtin.data_source import DataSource, SourceStatus
from flow_sdk.ingest.testing import make_data_source

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval

PHONE = "972500000001"


def _meta(message: dict) -> bytes:
    value = {"metadata": {"phone_number_id": "PNID"}, "contacts": [{"wa_id": PHONE, "profile": {"name": "Dana"}}], "messages": [message]}
    return json.dumps({"object": "whatsapp_business_account", "entry": [{"changes": [{"value": value}]}]}).encode()


async def _flow_channel() -> DataSource:
    for leftover in await DataSource.get_all({"provider": "flow_whatsapp"}):
        await leftover.delete()
    source = make_data_source(
        "flow_whatsapp",
        name=f"flow {uuid.uuid4().hex[:6]}",
        config={"claim_id": "C1", "wa_id": PHONE},
        status=SourceStatus.ACTIVE.value,
        allowed_senders=[PHONE],
    )
    await source.save()
    return source


async def test_a_hub_delivered_message_lands_in_the_channel_once(bootstrapped_client):
    source = await _flow_channel()
    try:
        asked = await bootstrapped_client.post(
            f"/api/v1/data_source/{source.id}/webhook",
            content=_meta({"from": PHONE, "id": "wamid.IN1", "timestamp": "100", "type": "text", "text": {"body": "hi Flow"}}),
            headers={"content-type": "application/json", "x-flowpad-chain-event": "wamid.IN1"},
        )
        again = await bootstrapped_client.post(
            f"/api/v1/data_source/{source.id}/webhook",
            content=_meta({"from": PHONE, "id": "wamid.IN1", "timestamp": "100", "type": "text", "text": {"body": "hi Flow"}}),
            headers={"content-type": "application/json"},
        )

        assert asked.status_code == 200 and asked.json()["data"]["created"] == 1, asked.text
        assert again.status_code == 200 and again.json()["data"]["created"] == 0, "the same message is one item"
        assert again.json()["data"]["ids"] == asked.json()["data"]["ids"]
    finally:
        await source.delete()


async def test_a_channel_that_is_not_here_is_a_404_the_hub_counts_as_a_misroute(bootstrapped_client):
    missing = await bootstrapped_client.post(
        f"/api/v1/data_source/{uuid.uuid4()}/webhook", content=b"{}", headers={"content-type": "application/json"}
    )
    assert missing.status_code == 404



async def test_only_the_hubs_hop_delivers_a_page_with_a_key_is_refused(app, local_gate):
    """The route takes every delivery as one the hub verified, so only the hub's hop — which presents this
    instance's gate secret as the machine header — may call it. A page's key opens ``/api`` and is not that."""
    import httpx

    from flow_sdk.core.webapp import page_key
    from flow_sdk.instance_settings import cookie_gate

    local_gate.parent.mkdir(parents=True)
    local_gate.write_text("t" * 43, encoding="utf-8")
    hub_hop = {cookie_gate._HEADER_NAME: "t" * 43, "content-type": "application/json"}
    source = await _flow_channel()
    try:
        url = f"/api/v1/data_source/{source.id}/webhook"
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as c:
            key = (await c.post("/api/v1/page-state", json={"title": "a page"}, headers=hub_hop)).json()["data"]["key"]
            page = {page_key.HEADER: key, "content-type": "application/json"}
            forged = await c.post(url, content=_meta({"from": PHONE, "id": "wamid.PAGE", "timestamp": "100", "type": "text", "text": {"body": "forged"}}), headers=page)
            real = await c.post(url, content=_meta({"from": PHONE, "id": "wamid.HUB", "timestamp": "100", "type": "text", "text": {"body": "hi"}}), headers=hub_hop)

        assert forged.status_code == 403, forged.text
        assert real.status_code == 200 and real.json()["data"]["created"] == 1, real.text
    finally:
        await source.delete()

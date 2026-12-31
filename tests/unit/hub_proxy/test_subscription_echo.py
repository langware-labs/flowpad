"""An organization's ``subscription*`` calls through the desktop: each reaches the hub as it was sent, and none
answers locally. The bug this guards: an action the desktop does not know is dropped from the path, and the hub is
asked for something else (see ``budgets_action.py``)."""

from __future__ import annotations

import httpx
import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.app.actions.membership_sync import materialize_remote_organization

REFLECT = {"Hub-Reflect": "true"}
CALLS = [
    ("GET", "subscription?refresh=1", None),
    ("POST", "subscription-code", {"action": "checkout", "plan": "team", "interval": "yearly"}),
    ("POST", "subscription-checkout", {"plan": "team", "interval": "yearly", "code": "123456"}),
    ("POST", "subscription-portal", {"code": "123456"}),
    ("POST", "subscription-preview", {"plan": "team", "interval": "yearly"}),
    ("POST", "subscription-change", {"plan": "team", "interval": "yearly", "code": "123456"}),
    ("POST", "subscription-cancel", {"code": "123456"}),
    ("POST", "subscription-resume", {"code": "123456"}),
    ("GET", "subscription-invoices", None),
]


@pytest.mark.parametrize("method, action, body", CALLS)
async def test_the_hub_gets_the_call_and_its_refusal_comes_back(desktop, echo_hub, method, action, body):
    org = await materialize_remote_organization({"id": mint_uuid(), "name": "Acme"}, notify=False)
    async with httpx.AsyncClient(base_url=desktop, timeout=30) as c:
        r = await c.request(
            method,
            f"/api/v1/graph/organization/{org.id}/{action}",
            json=body,
            headers={**REFLECT, "x-echo-status": "409", "Flowpad-Quiet": "true"},
        )
    assert r.status_code == 409, r.text
    (sent,) = [s for s in echo_hub.received if f"{org.id}/" in s.raw_path]
    assert sent.method == method and sent.raw_path.split("?")[0].endswith(f"{org.id}/{action.split('?')[0]}")
    if "refresh" in action:
        assert "refresh=1" in f"{sent.raw_path}?{getattr(sent, 'query', '')}"
    elif body is not None:
        assert httpx.Response(200, content=sent.body).json() == body


@pytest.mark.parametrize("method, action, body", CALLS)
async def test_signed_out_it_says_so(desktop, echo_hub, method, action, body):
    org = await materialize_remote_organization({"id": mint_uuid(), "name": "Acme"}, notify=False)
    async with httpx.AsyncClient(base_url=desktop, timeout=30) as c:
        r = await c.request(method, f"/api/v1/graph/organization/{org.id}/{action}", json=body)
    assert r.status_code == 409 and "Flowpad Cloud" in r.text
    assert not [s for s in echo_hub.received if "subscription" in s.raw_path]

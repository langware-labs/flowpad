"""A deployment the hub refuses to admit must be reported, not answered with success.

The first invite of a new conversation publishes it with the invite in ONE hub request. Under the
deployment-Identity model, a conversation admits a ``deployment-<id>`` principal (never an agent
directly); when the hub refuses the deployment, the app has to report the refusal rather than
answering with success.
"""

from __future__ import annotations

import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from tests.hub_tests._local_login import login_as


@pytest.mark.asyncio
async def test_a_refused_deployment_invite_on_a_new_conversation_fails(hub_base_url, hub_login_payload):
    from flow_sdk.server.app import app

    login_as(hub_login_payload)
    # A deployment the caller cannot use: valid principal shape, refused by private_routing on the hub.
    missing_deployment = f"deployment-{uuid.uuid4()}"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        # The two calls the "New conversation" dialog makes: save, then add the deployment principal.
        created = await client.post(
            "/api/v1/graph/conversation", json={"type": "conversation", "title": "refused invite"}
        )
        conv_id = created.json()["data"]["id"]
        answer = await client.post(
            f"/api/v1/graph/conversation/{conv_id}/members",
            json={
                "principal": missing_deployment,
                "invitation_targets": [{"typeid": f"conversation-{conv_id}", "roles": ["reader", "runner"]}],
            },
        )
    body = answer.json()
    assert answer.status_code == 404, f"expected 404 deployment refusal, got {answer.status_code}: {body}"
    assert body["status"] == "FAIL", f"the hub refused the deployment, the app answered: {body['status']}"
    assert missing_deployment in body["message"]
    assert "not found" in body["message"].lower()

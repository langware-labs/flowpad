"""An agent the hub refuses to admit must be reported, not answered with success.

The first invite of a new conversation publishes it with the invite in ONE hub request. The hub
creates the conversation, answers 200 and marks the invitation ``failed``; the app has to read it.
"""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from tests.hub_tests._hub_agent import create_hub_agent, delete_hub_agent
from tests.hub_tests._local_login import login_as


@pytest.mark.asyncio
async def test_a_refused_agent_invite_on_a_new_conversation_fails(hub_base_url, hub_login_payload):
    from flow_sdk.server.app import app

    token = login_as(hub_login_payload)
    # An agent with no deployment: the hub has nothing to answer with, so it refuses the invite.
    agent_id = await create_hub_agent(hub_base_url, token, "refused-invite")
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
            # The two calls the "New conversation" dialog makes: save, then add the agent.
            created = await client.post(
                "/api/v1/graph/conversation", json={"type": "conversation", "title": "refused invite"}
            )
            conv_id = created.json()["data"]["id"]
            answer = await client.post(
                f"/api/v1/graph/conversation/{conv_id}/members",
                json={
                    "principal": f"agent-{agent_id}",
                    "invitation_targets": [{"typeid": f"conversation-{conv_id}", "roles": ["reader", "runner"]}],
                },
            )
        body = answer.json()
        assert body["status"] == "FAIL", f"the hub refused the agent, the app answered: {body['status']}"
        assert "no deployment" in body["message"]
    finally:
        await delete_hub_agent(hub_base_url, token, agent_id)

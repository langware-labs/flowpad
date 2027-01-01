"""``GET agent/<id>/channels`` — what an agent is wired to. The hub answers for a published agent; the desktop for
one it alone holds.

The agent editor asks for it (``Agent.channels()``, with ``Hub-Reflect``) on every agent it opens. A never-published
agent is answered here, and the desktop had no ``channels`` action, so the route refused it with a 400
``Unknown action: channels``. These drive the real graph route in-process; the hub is faked at the transport
(``HubProxy.send``), never the action.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import httpx
import pytest

from flow_sdk.builtin.agent import Agent
from flow_sdk.cloud_client.hub_proxy import HubProxy
from tests.unit._graph_client import call_local

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.timeout(30),
    pytest.mark.usefixtures("fresh_user_scope"),
]  # do not increase timeout without approval

HUB_CHANNELS = {
    "deployments": [{"id": "d1"}],
    "people": [],
    "webhooks": [{"id": "w1", "provider": "slack"}],
    "connections": [],
}
REFLECT = {"Hub-Reflect": "true"}


@pytest.fixture
def hub(monkeypatch):
    """A desktop signed in to a hub that answers ``HUB_CHANNELS``, recording what it was asked."""
    from flow_sdk.cli.auth import credentials, hub_login
    from flow_sdk.config import default_service_config

    state = SimpleNamespace(asked=[])

    async def send(method, url, **_):
        state.asked.append((method, str(url)))
        return httpx.Response(200, json={"status": "SUCCESS", "data": HUB_CHANNELS})

    monkeypatch.setattr(default_service_config, "flowpad_hub_url", "https://hub.test")
    monkeypatch.setattr(credentials, "load_credentials", lambda: SimpleNamespace(api_key="test-key"))
    monkeypatch.setattr(hub_login, "is_logged_in", lambda: True)
    monkeypatch.setattr(HubProxy, "send", staticmethod(send))
    return state


async def _agent(*, remote: bool) -> Agent:
    agent = Agent(name=f"channels-{uuid.uuid4().hex[:6]}", worker_type="claude")
    agent.remote = remote
    await agent.save()
    return agent


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.agent_channels.rules: 'FAILING? a 400 ''Unknown action: channels''
#       means Agent lost its channels action - read this tag''s rules, never route it
#       to the hub'
# flowpad:endcapsule tag
async def test_an_unpublished_agent_has_no_hub_channels_and_never_asks_the_hub(hub):
    agent = await _agent(remote=False)

    resp = await call_local("GET", f"agent/{agent.id}/channels", headers=REFLECT)

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"] == {"deployments": [], "people": [], "webhooks": [], "connections": []}
    assert hub.asked == []


async def test_a_published_agent_signed_out_is_a_409_not_empty_lists(hub, monkeypatch):
    from flow_sdk.cli.auth import hub_login

    monkeypatch.setattr(hub_login, "is_logged_in", lambda: False)
    agent = await _agent(remote=True)

    resp = await call_local("GET", f"agent/{agent.id}/channels", headers=REFLECT)

    assert resp.status_code == 409, resp.text
    assert hub.asked == []


async def test_a_published_agent_answers_the_hubs_channels(hub):
    agent = await _agent(remote=True)

    resp = await call_local("GET", f"agent/{agent.id}/channels", headers=REFLECT)

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"] == HUB_CHANNELS
    assert hub.asked == [("GET", f"https://hub.test/api/v1/graph/agent/{agent.id}/channels")]

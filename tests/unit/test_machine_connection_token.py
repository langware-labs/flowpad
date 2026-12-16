"""On a deployment's machine the hub token read goes to the machine's own route (answered only for a
key bound to that machine, only for what the owner authorized) — never the person's value route."""
from __future__ import annotations

import pytest

from flow_sdk.cloud_client.hub_proxy import HubProxy
from flow_sdk.cloud_client.shared.errors import HubError
from flow_sdk.core.oauth import hub_oauth

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(5)]  # do not increase timeout without approval

NODE = "compute_node-2b1c7a4e-5f2d-4a83-9c11-6d4e8f0a1b23"


async def test_a_machine_asks_its_own_route_and_a_refusal_is_no_token(monkeypatch):
    asked = []

    async def fake_call(method, etype, eid=None, action=None, sub_path=None, **_):
        assert method == "GET"
        asked.append((str(etype), eid, action, sub_path))
        if sub_path == "slack_bot":
            return {"value": "xoxb-fresh"}
        raise HubError(404, "not found")

    monkeypatch.setattr("flow_sdk.instance_settings.runtime.get_assigned_compute_node", lambda: NODE)
    monkeypatch.setattr(HubProxy, "call", staticmethod(fake_call))

    assert await hub_oauth.hub_credential_value("slack_bot") == "xoxb-fresh"
    assert await hub_oauth.hub_credential_value("github_credentials") is None
    assert [a[2:] for a in asked] == [("connection-token", "slack_bot"), ("connection-token", "github_credentials")]
    assert asked[0][1] == NODE.split("-", 1)[1]


async def test_a_machine_gets_a_scope_groups_own_token_and_never_the_default_ones(monkeypatch):
    """A machine may not read the hub's catalogue: Gmail's token is still asked for by its own name."""
    from flow_sdk.core.oauth.provider_registry import group_credentials, token_for

    held = {"GOOGLEDRIVE_OAUTH_USER_TOKEN": "drive", "GOOGLEDRIVE_GMAIL_OAUTH_USER_TOKEN": "gmail"}

    async def fake_call(_method, _etype, _eid=None, _action=None, sub_path=None, **_):
        if sub_path in held:
            return {"value": held[sub_path]}
        raise HubError(404, "not found")

    monkeypatch.setattr("flow_sdk.instance_settings.runtime.get_assigned_compute_node", lambda: NODE)
    monkeypatch.setattr(HubProxy, "call", staticmethod(fake_call))

    assert await token_for("google", group="gmail") == "gmail"
    assert await token_for("google", group="drive") == await token_for("google") == "drive"
    assert await group_credentials("google", "drive") is None, "the default group is the provider's own token"
    del held["GOOGLEDRIVE_GMAIL_OAUTH_USER_TOKEN"]
    assert await token_for("google", group="gmail") is None, "not authorized is no token, never another group's"


@pytest.mark.parametrize("own_client, name", [("", "google_gmail_credentials"), ("an-id", None)])
async def test_a_group_is_named_by_the_hubs_rule_when_its_catalogue_cannot_be_read(monkeypatch, own_client, name):
    """Offline, Gmail is never answered with Drive's token. A person's own Google client has one token for all."""
    from flow_sdk.core.oauth import hub_oauth
    from flow_sdk.core.oauth.provider_registry import group_credentials

    async def unreadable(_provider):
        return None

    monkeypatch.setattr(hub_oauth, "hub_provider_row", unreadable)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", own_client)
    assert await group_credentials("google", "gmail") == name

"""Sharing an agent is the hub's; the app relays each call, and knows on its own that an unpublished agent shares nothing."""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from flow_sdk.actions.action_registry import action
from flow_sdk.app.actions import visitor_deployment_action as relay

AGENT_TS = Path(__file__).parents[2] / "ts_sdk" / "src" / "entities" / "agent.ts"


def test_every_sharing_call_of_the_sdk_is_registered():
    """The router refuses a name it does not know before it would relay it."""
    called = set(re.findall(r"publicDeploymentsCall(?:<[^(]*>)?\(\s*'(\w+)'", AGENT_TS.read_text()))
    assert "rename_public_code" in called
    assert {name for name in called if action.get_by_name(name, "agent") is None} == set()


async def test_an_unpublished_agent_shares_nothing_and_a_published_one_is_not_answered_here():
    assert (await relay.public_deployments(SimpleNamespace(remote=False))).data["codes"] == []
    with pytest.raises(HTTPException):
        await relay.public_deployments(SimpleNamespace(remote=True))

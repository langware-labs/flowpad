"""A channel's route: the hub webhook claim that delivers to it, and moving it between this computer and a
cloud placement of the agent that owns it. The hub is stood in for (``HubProxy.try_call`` / ``HubProxy.call``)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from flow_sdk.app.actions.source_route_action import add_route_action, route_action, set_route_action
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.cloud_client.hub_proxy import HubProxy

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval


@pytest.fixture
def hub(monkeypatch):
    from flow_sdk.instance_settings import runtime

    state: dict = {"claims": [], "posted": []}

    async def fake_try_call(method, entity_type, entity_id=None, action=None, *a, **kw):
        assert method == "GET"
        assert (entity_type, action) == ("webhook", "mine")
        return {"webhooks": state["claims"]}

    async def fake_call(method, entity_type, entity_id=None, action=None, *a, payload=None, **kw):
        if method == "GET":
            return await fake_try_call(method, entity_type, entity_id, action)
        assert method == "POST"
        state["posted"].append((entity_type, entity_id, action, payload))
        return {"id": entity_id, "target": payload["target"]}

    monkeypatch.setattr(HubProxy, "try_call", staticmethod(fake_try_call))
    monkeypatch.setattr(HubProxy, "call", staticmethod(fake_call))
    monkeypatch.setattr(runtime, "instance_uid", lambda: "inst-1")
    return state


async def _done(value):
    return value


@pytest.fixture
def cloud_agent(monkeypatch) -> str:
    """An agent with a cloud placement (``dep-1``, on node ``n-9``) and a private one with no machine of its own
    (``dep-2``), asked for ``dep-1``; its id."""
    from flow_sdk.builtin.agent import Agent

    agent_id = "11111111-2222-4333-8444-555555555555"
    box = SimpleNamespace(
        id="dep-1",
        is_local=False,
        environment="production",
        target=SimpleNamespace(provider="e2b"),
        compute_node_id="n-9",
        agent_mode="shared",
    )

    per_person = SimpleNamespace(
        id="dep-2",
        is_local=False,
        environment="production",
        target=box.target,
        compute_node_id=None,
        agent_mode="private",
    )

    async def get_by_id(cls, ident):
        return SimpleNamespace(deployments=lambda: _done([box, per_person])) if ident == agent_id else None

    monkeypatch.setattr(Agent, "get_by_id", classmethod(get_by_id))
    monkeypatch.setattr(DataSource, "_body", staticmethod(lambda: _done({"place": "dep-1"})))
    return agent_id


def _claim(source: DataSource, **target) -> dict:
    return {
        "id": "c-1",
        "url": "https://hub/api/v1/webhook/c-1",
        "target": {"data_source_id": str(source.id), **target},
    }


async def test_the_route_is_the_claim_that_delivers_here_and_names_this_computer(hub):
    source = DataSource(provider="whatsapp", name="bot")
    hub["claims"] = [
        _claim(DataSource(provider="whatsapp", name="other"), kind="desktop"),
        _claim(source, kind="desktop", instance_id="inst-1"),
    ]

    route = (await route_action(source)).data

    assert route["claim"]["id"] == "c-1" and route["current"] == "this"
    assert {k: route["places"][0][k] for k in ("key", "label")} == {"key": "this", "label": "This computer"}


async def test_moving_a_channel_to_a_cloud_placement_points_the_claim_at_its_node(hub, cloud_agent):
    source = DataSource(provider="whatsapp", name="bot", owner=f"agent-{cloud_agent}")
    hub["claims"] = [_claim(source, kind="desktop", instance_id="inst-1")]

    moved = await set_route_action(source)

    assert moved.data["current"] == "dep-1"
    ((entity, claim_id, action, body),) = hub["posted"]
    assert (entity, claim_id, action) == ("webhook", "c-1", "set_target")
    assert body == {"target": {"kind": "node", "node_typeid": "compute_node-n-9", "data_source_id": str(source.id)}}


async def test_also_delivering_to_a_cloud_placement_adds_a_second_claim_for_the_proven_sender(hub, cloud_agent):
    """The first claim stays where it is (this computer); a second one, for the same proven sender, delivers the
    same messages to the agent's box — each place answers on its own."""
    source = DataSource(provider="flow_telegram", name="tg", owner=f"agent-{cloud_agent}")
    proven = {
        **_claim(source, kind="desktop", instance_id="inst-1"),
        "provider": "telegram",
        "claim": {"kind": "user", "key": "111222333"},
    }
    hub["claims"] = [proven]

    added = await add_route_action(source)

    assert added.data["place"] == "dep-1"
    ((entity, claim_id, action, body),) = hub["posted"]
    assert (entity, claim_id, action) == ("webhook", None, "chain")
    assert body == {
        "parent": "@telegram",
        "claim": {"kind": "user", "key": "111222333"},
        "target": {"kind": "node", "node_typeid": "compute_node-n-9", "data_source_id": str(source.id)},
    }

    hub["claims"] = [proven, {**proven, "id": "c-2", "proven_at": 9e9, "target": body["target"]}]
    route = (await route_action(source)).data
    assert route["claim"]["id"] == "c-1" and route["current"] == "this", "the first claim is still the one switched"
    assert route["also"] == [
        {"claim_id": "c-2", "key": "dep-1", "label": "production · e2b", "node_typeid": "compute_node-n-9"}
    ]


async def test_also_delivering_a_number_of_ones_own_adds_an_account_claim(hub, cloud_agent):
    """A WhatsApp number proven as an ACCOUNT (a Cloud API source, or a bridge service speaking its API) gets its
    second place as an account claim too — the hub's sibling rule is per kind."""
    source = DataSource(provider="whatsapp", name="wa", owner=f"agent-{cloud_agent}")
    hub["claims"] = [
        {
            **_claim(source, kind="desktop", instance_id="inst-1"),
            "provider": "whatsapp",
            "claim": {"kind": "account", "key": "972500000000"},
        }
    ]

    await add_route_action(source)

    ((_entity, _claim_id, _action, body),) = hub["posted"]
    assert body["claim"] == {"kind": "account", "key": "972500000000"} and "proof" not in body


@pytest.mark.parametrize(
    ("place", "at"),
    [("dep-1", {"node_typeid": "compute_node-n-9"}), ("dep-2", {"deployment_typeid": "deployment-dep-2"})],
)
async def test_a_published_agent_answers_the_channel_connected_before_it(hub, cloud_agent, place, at):
    """A channel nobody answers yet goes to the new place; one another place answers stays where it is."""
    source = DataSource(provider="flow_telegram", name="tg", owner=f"agent-{cloud_agent}")
    target = {"kind": "node", **at, "data_source_id": str(source.id)}

    for unanswered in (
        {"kind": "desktop", "instance_id": "inst-1"},
        {"kind": "none"},
        {"kind": "node", "node_typeid": "compute_node-gone"},
    ):
        hub["claims"] = [_claim(source, **unanswered)]
        assert await source.answer_from(place) is None
    assert hub["posted"] == [("webhook", "c-1", "set_target", {"target": target})] * 3

    hub["claims"] = [{**_claim(source), "target": target}]
    kept = {p: await source.answer_from(p) for p in ("dep-1", "dep-2")}
    assert kept.pop(place) is None and list(kept.values()) == [(await _place(source, place))["label"]]
    assert (await route_action(source)).data["current"] == place
    hub["claims"] = [_claim(source, kind="desktop", instance_id="another-computer")]
    assert await source.answer_from(place) == "another computer"
    hub["claims"] = [_claim(source, kind="desktop", instance_id="inst-1")]
    assert await source.answer_from(place, answered_here=True) == "This computer"
    assert len(hub["posted"]) == 3


async def _place(source: DataSource, key: str) -> dict:
    return next(p for p in await source.route_places() if p["key"] == key)


async def test_a_deployment_keeps_its_channel_after_it_got_a_new_machine(hub, cloud_agent):
    """The hub delivers to the claim's deployment, on its machine now; the machine it named may be an old one."""
    source = DataSource(provider="flow_telegram", name="tg", owner=f"agent-{cloud_agent}")
    moved = {"kind": "node", "node_typeid": "compute_node-old", "deployment_typeid": "deployment-dep-1"}
    hub["claims"] = [_claim(source, **moved)]

    assert await source.answer_from("dep-2") == "production · e2b"
    assert (await route_action(source)).data["current"] == "dep-1" and hub["posted"] == []


async def test_a_channel_delivered_to_two_places_is_answered_by_either(hub, cloud_agent):
    source = DataSource(provider="flow_telegram", name="tg", owner=f"agent-{cloud_agent}")
    here = _claim(source, kind="desktop", instance_id="inst-1")
    hub["claims"] = [here, {**_claim(source, kind="node", node_typeid="compute_node-n-9"), "id": "c-2", "proven_at": 9}]

    assert await source.answer_from("dep-1") is None
    assert await source.answer_from("dep-2") == "production · e2b"
    assert hub["posted"] == []


@pytest.mark.parametrize("serving", [True, False])
async def test_publishing_moves_only_a_channel_nothing_answers_and_says_what_stayed(
    hub, cloud_agent, monkeypatch, serving
):
    """A paused channel is left alone; one a deployment on this computer answers, its process up or not, stays."""
    from flow_sdk.builtin import agent_cloud_deploy, agent_serve

    typeid = f"agent-{cloud_agent}"
    live, paused = (
        DataSource(provider="flow_telegram", name=name, owner=typeid, status=status)
        for name, status in (("live", "active"), ("paused", "disabled"))
    )
    hub["claims"] = [{**_claim(s, kind="desktop", instance_id="inst-1"), "id": f"c-{s.name}"} for s in (live, paused)]
    restarting = SimpleNamespace(main_agent_id=typeid)
    monkeypatch.setattr(agent_serve, "serving_deployments", lambda: _done([restarting] if serving else []))
    monkeypatch.setattr(agent_serve, "running_deployments", lambda: _done([]))
    agent = SimpleNamespace(id=cloud_agent, typeid=typeid, channels=lambda: _done([live, paused]))
    ctx = SimpleNamespace(agent=agent, deployment=SimpleNamespace(id="dep-1"))

    said = await agent_cloud_deploy._answer_channels(ctx)

    assert [claim for _, claim, *_ in hub["posted"]] == ([] if serving else ["c-live"])
    assert (said or "").startswith("Not answered by this deployment: live (This computer).") is serving

    def refuse():
        raise RuntimeError("the database is gone")

    agent.channels = refuse
    assert "Could not check its channels" in await agent_cloud_deploy._answer_channels(ctx)

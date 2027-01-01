"""Where the hub hands a message channel's messages — split out of ``data_source.py`` as it was. ``DataSource``
inherits it."""

from __future__ import annotations

from typing import Optional

from flow_sdk.builtin.message_channel_routes import _CLOUD_PLACE, _claims_for, _place_of, _routed
from flow_sdk.worldview.models import AgentMode


class SourceRouting:
    """Where the hub hands a message channel's messages."""

    # ── routing: which place a hub webhook claim hands this channel's messages to ──────────────────────

    async def _hub_route(self) -> Optional[dict]:
        """The hub claim that delivers to THIS channel, or None. The hub is the only place claims live, so this
        is always the current answer."""
        from flow_sdk.builtin.data_source import _hub_claims  # noqa: PLC0415

        return next(iter(_claims_for(await _hub_claims(), str(self.id))), None)

    async def route_places(self) -> list[dict]:
        """Where this channel's messages can go: this computer, and each cloud placement of the agent that
        owns it (a box that holds the same channel, by id). A private placement has no machine of its own: it is
        named itself, and the hub hands each sender to their own machine of it."""
        from flow_sdk.builtin.agent import Agent  # noqa: PLC0415
        from flow_sdk.instance_settings.runtime import instance_uid  # noqa: PLC0415

        # "this" names its instance, as a cloud place names its node: what a hub ``desktop`` target carries.
        places = [{"key": "this", "label": "This computer", "instance_id": instance_uid()}]
        owner = str(self.owner or "")
        if owner.startswith("agent-"):
            agent = await Agent.get_by_id(owner.split("-", 1)[1])
            for deployment in await agent.deployments() if agent is not None else []:
                node = deployment.compute_node_id  # a property: the machine it runs on, or None
                private = deployment.agent_mode == AgentMode.PRIVATE
                if deployment.is_local or not (node or private):
                    continue
                label = f"{deployment.environment or 'production'} · {deployment.target.provider}"
                at = (
                    {"deployment_typeid": f"deployment-{deployment.id}"}
                    if private
                    else {"node_typeid": f"compute_node-{node}"}
                )
                places.append({"key": str(deployment.id), "label": label, **at})
        return places

    def _node_target(self, place: str, places: list[dict]) -> Optional[dict]:
        """The hub delivery target for the cloud place ``place`` (a deployment id) of this channel, or None."""
        chosen = next((p for p in places if p["key"] == place), None)
        at = {k: v for k in _CLOUD_PLACE if (v := (chosen or {}).get(k))}
        return {"kind": "node", **at, "data_source_id": str(self.id)} if at else None

    async def answer_from(self, place: str, *, answered_here: bool = False) -> Optional[str]:
        """Hand this channel's messages to the cloud place ``place`` (a deployment id) when nothing answers them yet:
        its claims deliver to this computer (and not ``answered_here``), to nowhere, or to a machine that is gone.
        The name of the place that keeps them -- a person moves it from there -- or None when they go to ``place`` or
        it has no claim to move. Raises when the hub cannot be asked or does not take the move."""
        import asyncio  # noqa: PLC0415

        from flow_sdk.builtin.data_source import _hub_claims  # noqa: PLC0415
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.instance_settings.runtime import instance_uid  # noqa: PLC0415

        claims, places = await asyncio.gather(_hub_claims(strict=True), self.route_places())
        claims = _claims_for(claims, str(self.id))
        if not claims:
            return None
        instance = instance_uid()
        held = [_place_of(claim, places, instance) for claim in claims]
        if any(at is not None and at["key"] == place for at in held):
            return None
        for claim, at in zip(claims, held):
            if _routed(claim, instance) == "instance":
                return "another computer"
            if at is not None and (at["key"] != "this" or answered_here):
                return at["label"]
        target = self._node_target(place, places)
        if target is None or not await HubProxy.call(
            "POST", "webhook", str(claims[0].get("id")), "set_target", payload={"target": target}
        ):
            raise RuntimeError(f"channel {self.id} did not move to {place}")
        return None

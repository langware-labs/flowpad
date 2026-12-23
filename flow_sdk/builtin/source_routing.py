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

    async def answer_from(self, place: str) -> bool:
        """Hand this channel's messages to the cloud place ``place`` (a deployment id) when nothing answers them yet:
        its claim delivers to this computer, to nowhere, or to a machine that is gone. Whether it was moved; False when
        it has no claim, or another place has it (a person moves it from there)."""
        import asyncio  # noqa: PLC0415

        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
        from flow_sdk.instance_settings.runtime import instance_uid  # noqa: PLC0415

        claim, places = await asyncio.gather(self._hub_route(), self.route_places())
        target = self._node_target(place, places)
        if claim is None or target is None:
            return False
        instance = instance_uid()
        held = _place_of(claim, places, instance)
        if _routed(claim, instance) == "instance" or (held is not None and held["key"] != "this"):
            return False
        return bool(
            await HubProxy.call("POST", "webhook", str(claim.get("id")), "set_target", payload={"target": target})
        )

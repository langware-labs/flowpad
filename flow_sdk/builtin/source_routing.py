"""Where the hub hands a message channel's messages — split out of ``data_source.py`` as it was. ``DataSource``
inherits it."""

from __future__ import annotations

from typing import Optional

from flow_sdk.builtin.message_channel_routes import _claims_for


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
        owns it (a box that holds the same channel, by id)."""
        from flow_sdk.builtin.agent import Agent  # noqa: PLC0415
        from flow_sdk.instance_settings.runtime import instance_uid  # noqa: PLC0415

        # "this" names its instance, as a cloud place names its node: what a hub ``desktop`` target carries.
        places = [{"key": "this", "label": "This computer", "instance_id": instance_uid()}]
        owner = str(self.owner or "")
        if owner.startswith("agent-"):
            agent = await Agent.get_by_id(owner.split("-", 1)[1])
            for deployment in await agent.deployments() if agent is not None else []:
                node = deployment.compute_node_id  # a property: the machine it runs on, or None
                if deployment.is_local or not node:
                    continue
                label = f"{deployment.environment or 'production'} · {deployment.target.provider}"
                places.append({"key": str(deployment.id), "label": label, "node_typeid": f"compute_node-{node}"})
        return places

    def _node_target(self, place: str, places: list[dict]) -> Optional[dict]:
        """The hub delivery target for the cloud place ``place`` (a deployment id) of this channel, or None."""
        chosen = next((p for p in places if p["key"] == place and p.get("node_typeid")), None)
        if chosen is None:
            return None
        return {"kind": "node", "node_typeid": chosen["node_typeid"], "data_source_id": str(self.id)}

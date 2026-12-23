"""``data_source/<id>/route`` and its siblings — where the hub hands a message channel's messages. Moved out of
``builtin/data_source.py`` as they were."""

from __future__ import annotations

from flow_sdk.actions import action
from flow_sdk.builtin import data_source
from flow_sdk.builtin.data_source import DataSource
from flow_sdk.builtin.message_channel_routes import _channel_row, _claims_for, _place_of
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse
from flow_sdk.sources.families import channel_class


@action.get(action_name="route", types=["data_source"])
async def route_action(self) -> ApiResponse:
    """GET /api/v1/graph/data_source/{id}/route — the hub webhook that delivers to this channel (its URL,
    whom it claims, where it delivers, how deliveries went) and the places it can be pointed at."""
    import asyncio  # noqa: PLC0415

    from flow_sdk.instance_settings.runtime import instance_uid  # noqa: PLC0415

    claims, places = await asyncio.gather(data_source._hub_claims(), self.route_places())
    # The first claim is the one "Delivered to" switches; any more deliver the same messages elsewhere too.
    claim, *rest = _claims_for(claims, str(self.id)) or [None]
    instance = instance_uid()
    current = (_place_of(claim, places, instance) or {}).get("key", "") if claim is not None else ""
    also = [
        {**place, "claim_id": str(c.get("id") or "")} for c in rest if (place := _place_of(c, places, instance))
    ]
    return ApiSuccessResponse(data={"claim": claim, "places": places, "current": current, "also": also})


@action.get(action_name="channels", types=["data_source"])
async def channels_action(cls) -> ApiResponse:
    """GET /api/v1/graph/data_source/channels — every MessageChannel and where it is routed.

    A MessageChannel is a message source (a DataSource on a channel whose driver sends and receives). Each one
    here comes with the hub claim that delivers to it, if any — ``routed`` says where that claim hands its
    messages (``this`` computer, another ``instance``, a ``node``, ``nowhere`` yet), ``unclaimed`` when the
    source receives only through the hub (its driver says ``delivered_by_hub``) and has no claim — it needs
    Connect — or ``polls`` when the source fetches its own — and who answers it (``answered_by``: ``agent``,
    ``deployment`` or ``nobody``). The caller's hub claims whose channel is not on this instance are listed too,
    with no source."""
    import asyncio  # noqa: PLC0415

    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415
    from flow_sdk.ingest.driver_runtime import DRIVERS  # noqa: PLC0415
    from flow_sdk.instance_settings.runtime import instance_uid  # noqa: PLC0415
    from flow_sdk.stream_inbox.agent_scope import is_message_source  # noqa: PLC0415

    # Only a sending driver's rows can be a channel: ask for those providers, never every source.
    senders = [name for name, driver in DRIVERS.items() if driver.sends]
    claims, *per_provider = await asyncio.gather(
        data_source._hub_claims(), *(DataSource.get_all({"provider": name}) for name in senders)
    )
    sources = [row for rows in per_provider for row in rows or []]
    instance = instance_uid()
    by_channel: dict[str, list[dict]] = {}
    for c in claims:
        by_channel.setdefault(str((c.get("target") or {}).get("data_source_id") or ""), []).append(c)
    rows: list[dict] = []
    for source in sources or []:
        if not is_message_source(source):
            continue
        driver = DataDriver.loaded(source.provider)
        channel = channel_class(driver.cls if driver is not None else None)
        by_hub = channel is not None and channel.delivered_by_hub
        # One row per place it is delivered to (a channel with no claim: one row).
        for claim in by_channel.pop(str(source.id), None) or [None]:
            rows.append(_channel_row(claim, instance, source, by_hub=by_hub))
    # The caller's claims whose channel is not here (the vendor's root is nobody's channel).
    rows += [
        _channel_row(c, instance)
        for group in by_channel.values()
        for c in group
        if (c.get("claim") or {}).get("kind") != "root"
    ]
    return ApiSuccessResponse(data={"channels": rows})


@action.post(action_name="set_route", types=["data_source"])
async def set_route_action(self) -> ApiResponse:
    """POST /api/v1/graph/data_source/{id}/set_route ``{"place": "this" | <deployment id>}`` — point the hub
    claim that delivers to this channel at another place. Its URL never changes, and the vendor is not
    touched: the next message goes to the new place."""
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.instance_settings.runtime import instance_uid  # noqa: PLC0415

    place = str((await self._body()).get("place") or "")
    claim = await self._hub_route()
    if claim is None:
        return ApiFailResponse(
            message="no hub webhook delivers to this channel yet — connect it first", status_code=404
        )
    if place == "this":
        target = {"kind": "desktop", "instance_id": instance_uid(), "data_source_id": str(self.id)}
    else:
        target = self._node_target(place, await self.route_places())
        if target is None:
            return ApiFailResponse(message="no such place for this channel", status_code=404)
    moved = await HubProxy.call("POST", "webhook", str(claim.get("id")), "set_target", payload={"target": target})
    if not moved:
        return ApiFailResponse(message="the hub did not take the new place", status_code=502)
    return ApiSuccessResponse(data={"claim": moved, "current": place})


@action.post(action_name="probe_reach", types=["data_source"])
async def probe_reach_action(self) -> ApiResponse:
    """POST /api/v1/graph/data_source/{id}/probe_reach — ask the hub whether the claim that delivers to this
    channel is active and its place is live (the hub's ``probe`` ``reach`` phase), with this instance's own
    hub sign-in: a page testing the route needs no hub key of its own."""
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

    claim = await self._hub_route()
    if claim is None:
        return ApiFailResponse(
            message="no hub webhook delivers to this channel yet — connect it first", status_code=404
        )
    answer = await HubProxy.call("POST", "webhook", str(claim.get("id")), "probe", payload={"phase": "reach"})
    if not answer:
        return ApiFailResponse(message="the hub did not answer the reach probe", status_code=502)
    return ApiSuccessResponse(data=answer)


@action.post(action_name="add_route", types=["data_source"])
async def add_route_action(self) -> ApiResponse:
    """POST /api/v1/graph/data_source/{id}/add_route ``{"place": <deployment id>}`` — ALSO deliver this channel's
    messages to one of its agent's cloud placements: a second hub claim for the same proven sender (the first
    is its proof), targeted at that machine's copy of this channel. Each place answers on its own."""
    import asyncio  # noqa: PLC0415

    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

    place = str((await self._body()).get("place") or "")
    claims, places = await asyncio.gather(data_source._hub_claims(), self.route_places())
    claim = next(iter(_claims_for(claims, str(self.id))), None)
    key = str(((claim or {}).get("claim") or {}).get("key") or "")
    if claim is None or not key:
        return ApiFailResponse(message="connect this channel first — its claim is the proof", status_code=404)
    target = self._node_target(place, places)
    if target is None:
        return ApiFailResponse(message="no such place for this channel", status_code=404)
    # The same kind as the proven claim: a linked person (user) or a number of one's own (account).
    kind = str((claim.get("claim") or {}).get("kind") or "user")
    body = {"parent": f"@{claim.get('provider')}", "claim": {"kind": kind, "key": key}, "target": target}
    added = await HubProxy.call("POST", "webhook", None, "chain", payload=body)
    if not added:
        return ApiFailResponse(message="the hub did not take the new place", status_code=502)
    return ApiSuccessResponse(data={"claim": added, "place": place})

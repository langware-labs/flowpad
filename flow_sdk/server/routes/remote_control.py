"""``/api/v1/remote-control/*`` — this machine's Remote control section (``core/compute/access_keys``).

- ``GET  status``                   -> ``Status``
- ``POST request``                  -> ``{url, request_id, node_typeid, expires_at}`` — registers this machine as a
  hub node if it is not one yet, and answers the hub page that adds a key for it
- ``POST refresh``                  -> ``Status`` — reads the person's keys from the hub and applies the accept rule
- ``POST allow   {credential_id}``  -> ``Status``
- ``POST remove  {credential_id}``  -> ``Status``
- ``POST turn-on {hours}``          -> ``{url, expires_at}`` — a five-minute challenge and the hub page that runs
  the passkey prompt for it; 400 for hours outside 1, 3, 10, 24; 409 ``add an access key first``
- ``POST confirm {assertion}``      -> ``Status`` — verifies the passkey's answer HERE, with the public key this
  machine accepted, and opens remote control for the hours asked; 400 ``the fingerprint check failed`` or
  ``this request expired, turn on again``
- ``POST lock    {}``               -> ``Status`` — off at once; always allowed
- ``POST device-request``           -> ``{request_id, url, node_typeid, expires_at}`` — a ten-minute request and the
  hub page a phone opens (a code to scan) to offer itself as a device of this machine
- ``POST device-approve {device_id}`` -> ``Status`` — puts a waiting device on the list, and accepts the passkey it
  made through the same request; 404 for no such device waiting
- ``POST device-deny    {device_id}`` -> ``Status``
- ``POST device-remove  {device_id}`` -> ``Status`` — the last allowed device going closes the window

The device routes are this machine's own: a device gets on the list only here, by a person at the machine. What the
hub relays (``rc_device_offer`` on the worker socket) can only leave a device waiting.

``Status = {available, reason, on, open_until, hours, last_off, hours_options, node_typeid, machine_name, keys,
request, locked_node, devices, device_request}``; ``devices`` is ``[{device_id, label, code, state, added_at}]``,
``state`` ``approved`` or ``pending``; ``reason`` is ``signed_out``, ``private`` or ``identity`` when a person is not signed in to a hub here,
and then nothing can be added or turned on. ``on`` is true only until ``open_until``.

Called by this machine's own UI, behind the cookie gate like every local route; ``allow`` and ``device-approve``
answer only Flowpad's own window (``from_flowpad_ui``), 403 to a page that holds a key, the CLI or an agent.
After a change of ``on`` or of the accepted-key count the node is told (``compute_node/<id>/remote-control``):
best effort, the local state stands.
The window running out is such a change: every route records it first, and a task reports it at the deadline.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Callable, Optional
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from flow_sdk.core.compute import access_keys, hub_node, remote_control_ops
from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse
from flow_sdk.server.middleware.cookie_gate_middleware import from_flowpad_ui

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/remote-control")

SIGNED_OUT = "signed_out"
PRIVATE = "private"
IDENTITY = "identity"

MACHINES_PAGE = "/dock/hub/machines"

DEFAULT_PORTS = {"http": 80, "https": 443}

#: The task that reports the window running out, and the deadline it waits for.
_deadline_task: asyncio.Task | None = None
_deadline_for: str | None = None


def _ok(data: dict) -> JSONResponse:
    return JSONResponse(status_code=200, content=ApiSuccessResponse(data=data).model_dump(mode="json"))


def _fail(status_code: int, message: str, data: dict | None = None) -> JSONResponse:
    body = ApiFailResponse(message=message, status_code=status_code, data=data).model_dump(mode="json")
    return JSONResponse(status_code=status_code, content=body)


def _a_person_here(request: Request) -> None:
    """403 unless Flowpad's own window asks: letting a key or a device in takes a person's click."""
    if not from_flowpad_ui(request):
        raise HTTPException(status_code=403, detail="Approve this in Flowpad itself.")


async def _body(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def unavailable_reason() -> Optional[str]:
    """Why Remote control cannot be set up here, or None when a person is signed in to a hub."""
    from flow_sdk.cli.app_config import get_principal  # noqa: PLC0415
    from flow_sdk.cloud_client.transport.hub_http import hub_base_url  # noqa: PLC0415
    from flow_sdk.core.compute.it_session import person_signed_in  # noqa: PLC0415

    if not hub_base_url():
        return PRIVATE
    if person_signed_in():
        return None
    return IDENTITY if (get_principal() or {}).get("type") == "identity" else SIGNED_OUT


def _status(state: dict, reason: Optional[str]) -> dict:
    return access_keys.status_view(state, reason=reason, now=access_keys.utc_now())


def _switch(state: dict) -> tuple[bool, int]:
    return remote_control_ops.switch(state, access_keys.utc_now())


async def _push_state(state: dict, hub: hub_node.HubCalls | None = None) -> None:
    """Tell the hub node the ``{on, key_count}`` of ``state``. A failure is logged; the local state stands."""
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.schema.types import EntityType  # noqa: PLC0415

    on, key_count = _switch(state)
    node_typeid = state["node_typeid"]
    if not node_typeid:
        return
    node_id = node_typeid.removeprefix(f"{EntityType.COMPUTE_NODE.value}-")
    try:
        await (hub or HubProxy).call(
            "POST", EntityType.COMPUTE_NODE, node_id, "remote-control", payload={"on": on, "key_count": key_count}
        )
    except Exception as e:  # noqa: BLE001 — a display cache on the hub; never a reason to fail the local change
        logger.warning("remote control: could not report on=%s keys=%s to node %s: %s", on, key_count, node_id, e)


async def report_to_node(before: tuple[bool, int], state: dict, hub: hub_node.HubCalls | None = None) -> None:
    """Tell the hub node when ``on`` or the key count of ``state`` moved from ``before``, and keep the deadline
    task in step."""
    if _switch(state) != before:
        await _push_state(state, hub)
    _watch_deadline(state)


async def _expire(hub: hub_node.HubCalls | None = None) -> dict:
    """Record a window that ran out and report it — once, whichever route or task gets here first.

    Answers the state as it is now: the one read of a request.
    """
    state, expired = access_keys.expire_if_due(access_keys.utc_now())
    if expired:
        await _push_state(state, hub)
    _watch_deadline(state)
    return state


async def _changed(before: tuple[bool, int], state: dict) -> JSONResponse:
    """The answer to a change that left ``state``: the hub node is told what moved from ``before``, then the Status."""
    await report_to_node(before, state)
    return _ok(_status(state, unavailable_reason()))


def _seconds_left(open_until: str) -> float:
    return (datetime.fromisoformat(open_until) - access_keys.utc_now()).total_seconds()


async def _report_at(open_until: str) -> None:
    left = _seconds_left(open_until)
    while left > 0:  # the loop's clock is not the wall clock: wake, look again
        await asyncio.sleep(left)
        left = _seconds_left(open_until)
    await _expire()


def _watch_deadline(state: dict) -> None:
    """One task waits for the ``open_until`` of ``state``; a changed or closed window replaces or cancels it.

    Best effort: with no running loop nothing is scheduled, and the next route call records the expiry.
    """
    global _deadline_task, _deadline_for  # noqa: PLW0603
    open_until = state["open_until"] if _switch(state)[0] else None
    if open_until == _deadline_for and (open_until is None or (_deadline_task and not _deadline_task.done())):
        return
    if _deadline_task and not _deadline_task.done():
        try:
            _deadline_task.cancel()
        except RuntimeError:  # its loop is closed; the task died with it
            pass
    _deadline_task, _deadline_for = None, None
    if open_until is None:
        return
    try:
        _deadline_task = asyncio.get_running_loop().create_task(_report_at(open_until), name="remote-control-deadline")
    except RuntimeError:
        return
    _deadline_for = open_until


def hub_web_origin() -> tuple[str, str, str] | None:
    """``(the hub web URL, its origin, its host)``, or None with no hub.

    The origin (``scheme://host[:port]``, a default port left out, as a browser writes it) is where the passkey
    prompt runs; the host is the passkey's RP ID.
    """
    from flow_sdk.cloud_client.client import ApiConfig  # noqa: PLC0415

    base = ApiConfig.from_env().app_base_url
    if not base:
        return None
    parts = urlsplit(base)
    host = (parts.hostname or "").lower()
    if not parts.scheme or not host:
        return None
    try:
        port = parts.port
    except ValueError:
        return None
    literal = f"[{host}]" if ":" in host else host
    with_port = port is not None and port != DEFAULT_PORTS.get(parts.scheme.lower())
    return base, f"{parts.scheme.lower()}://{literal}{f':{port}' if with_port else ''}", host


async def _ensure_node() -> str:
    """This machine's hub node typeid, registering the machine when it is not a node yet. Raises the hub's error."""
    from flow_sdk.fs_store.type_id import type_id_str  # noqa: PLC0415
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415
    from flow_sdk.schema.types import EntityType  # noqa: PLC0415

    node = await hub_node.ensure_node_strict(access_keys.machine_id(), get_instance_settings().port, locked=True)
    node_typeid = type_id_str(EntityType.COMPUTE_NODE.value, str(node["id"]))
    # A node set up from here is a Remote control node: locked, and served by this app (never by ``flow connect``).
    access_keys.set_node(node_typeid, str(node.get("name") or "") or None, locked=True)
    _serve_node()
    return node_typeid


def _serve_node() -> None:
    """Start this app's worker for the node (``server/remote_control_worker``). Best effort: setup stands without
    it, and the next start of the app starts it."""
    try:
        from flow_sdk.server import remote_control_worker  # noqa: PLC0415

        remote_control_worker.start_if_needed()
    except Exception as e:  # noqa: BLE001
        logger.warning("remote control: could not start the machine's hub connection: %s", e)


def _unavailable(reason: str) -> JSONResponse:
    return _fail(409, f"remote control is unavailable: {reason}", {"reason": reason})


def _hub_failed(what: str, error: Exception) -> JSONResponse:
    from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415

    logger.warning("remote control: %s: %s", what, error)
    return _fail(502, error.user_message() if isinstance(error, HubError) else f"{what}: {error}")


@router.get("/status")
async def status():
    return _ok(_status(await _expire(), unavailable_reason()))


async def _setup_link(param: str, make: Callable[[], dict]) -> JSONResponse:
    """A request made here and the hub page that answers it: ``{url, request_id, node_typeid, expires_at}``.
    Registers this machine as a hub node first when it is not one yet."""
    await _expire()
    reason = unavailable_reason()
    if reason is not None:
        return _unavailable(reason)
    web = hub_web_origin()
    if web is None:
        return _unavailable(PRIVATE)
    try:
        node_typeid = await _ensure_node()
    except Exception as e:  # noqa: BLE001 — the hub's reason is the answer; nothing was stored
        return _hub_failed("could not register this machine on the hub", e)
    made = make()
    query = urlencode({param: made["id"], "node": node_typeid})
    return _ok(
        {
            "url": f"{web[0]}{MACHINES_PAGE}?{query}",
            "request_id": made["id"],
            "node_typeid": node_typeid,
            "expires_at": made["expires_at"],
        }
    )


@router.post("/request")
async def request_key():
    return await _setup_link("access-key-request", access_keys.new_request)


class _HubKeysUnread(Exception):
    """The person's access keys could not be read from the hub; ``response`` is the route's answer."""

    def __init__(self, response: JSONResponse) -> None:
        super().__init__("the hub's access keys could not be read")
        self.response = response


async def _apply_hub_keys(user: dict) -> dict:
    """Read the person's keys from the hub and apply the accept rule. Answers the new state; raises
    :class:`_HubKeysUnread` (the store left as it was) when the hub did not answer them."""
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.db.drivers.db_base_record import BuiltinEntityType  # noqa: PLC0415

    try:
        answer = await HubProxy.call("GET", BuiltinEntityType.USER, str(user["id"]), "access_keys")
    except Exception as e:  # noqa: BLE001 — the store is left as it was
        raise _HubKeysUnread(_hub_failed("could not read your access keys from the hub", e)) from e
    hub_keys = answer.get("keys") if isinstance(answer, dict) else None
    if not isinstance(hub_keys, list):
        raise _HubKeysUnread(_fail(502, "the hub did not answer a list of access keys"))
    state = access_keys.read_state()  # read again: the hub call was awaited, the store may have moved
    return access_keys.apply_hub_keys(hub_keys, state["node_typeid"], access_keys.utc_now())


@router.post("/refresh")
async def refresh():
    from flow_sdk.cli.app_config import get_user  # noqa: PLC0415

    state = await _expire()
    reason = unavailable_reason()
    user = get_user() if reason is None else None
    if not user:
        return _ok(_status(state, reason or SIGNED_OUT))
    before = _switch(state)
    try:
        after = await _apply_hub_keys(user)
    except _HubKeysUnread as e:
        return e.response
    return await _changed(before, after)


@router.post("/allow", dependencies=[Depends(_a_person_here)])
async def allow(request: Request):
    credential_id = (await _body(request)).get("credential_id")
    if not isinstance(credential_id, str) or not credential_id:
        return _fail(400, "credential_id is required")
    before = _switch(await _expire())
    reason = unavailable_reason()
    if reason is not None:
        return _unavailable(reason)
    after = access_keys.allow(credential_id)
    if after is None:
        return _fail(404, "no such key waiting to be allowed")
    return await _changed(before, after)


@router.post("/remove")
async def remove(request: Request):
    credential_id = (await _body(request)).get("credential_id")
    if not isinstance(credential_id, str) or not credential_id:
        return _fail(400, "credential_id is required")
    before = _switch(await _expire())
    after = access_keys.remove(credential_id)
    if after is None:
        return _fail(404, "no such key on this machine")
    return await _changed(before, after)


@router.post("/turn-on")
async def turn_on(request: Request):
    try:
        hours = access_keys.checked_hours((await _body(request)).get("hours"))
    except access_keys.BadHours:
        return _fail(400, f"hours: one of {', '.join(map(str, access_keys.HOURS_OPTIONS))}")
    state = await _expire()
    reason = unavailable_reason()
    if reason is not None:
        return _unavailable(reason)
    web = hub_web_origin()
    if web is None:
        return _unavailable(PRIVATE)
    if not access_keys.accepted_count(state):
        return _fail(409, "add an access key first")
    node_typeid = state["node_typeid"]
    if not node_typeid:  # an accepted key does not imply a registered node: allowing a pending key registers none
        try:
            node_typeid = await _ensure_node()
        except Exception as e:  # noqa: BLE001 — the hub's reason is the answer; no challenge was made
            return _hub_failed("could not register this machine on the hub", e)
    try:
        made = access_keys.new_turn_on(hours, access_keys.utc_now())
    except access_keys.NoAcceptedKey as e:
        return _fail(409, str(e))
    query = urlencode({"remote-control-confirm": made["challenge"], "node": node_typeid, "hours": hours})
    return _ok({"url": f"{web[0]}{MACHINES_PAGE}?{query}", "expires_at": made["expires_at"]})


@router.post("/confirm")
async def confirm(request: Request):
    assertion = (await _body(request)).get("assertion")
    state = await _expire()
    try:
        before, after = remote_control_ops.unlock(assertion, state, web=hub_web_origin(), now=access_keys.utc_now())
    except remote_control_ops.NoHub:
        return _unavailable(PRIVATE)
    except remote_control_ops.Refused as e:
        return _fail(e.status, e.message)
    return await _changed(before, after)


@router.post("/lock")
async def lock():
    before = _switch(await _expire())
    return await _changed(before, access_keys.lock(access_keys.utc_now()))


# ── devices: added only here, at the machine ─────────────────────────────


async def _device_id(request: Request) -> str | None:
    device_id = (await _body(request)).get("device_id")
    return device_id if isinstance(device_id, str) and device_id else None


@router.post("/device-request")
async def device_request():
    return await _setup_link("device-request", access_keys.new_device_request)


@router.post("/device-approve", dependencies=[Depends(_a_person_here)])
async def device_approve(request: Request):
    from flow_sdk.cli.app_config import get_user  # noqa: PLC0415

    device_id = await _device_id(request)
    if device_id is None:
        return _fail(400, "device_id is required")
    before = _switch(await _expire())
    reason = unavailable_reason()
    if reason is not None:
        return _unavailable(reason)
    after = access_keys.approve_device(device_id)
    if after is None:
        return _fail(404, "no such device waiting to be approved")
    user = get_user()
    if user:  # the passkey the device made with it: listed by the hub, accepted by the request just approved
        try:
            after = await _apply_hub_keys(user)
        except _HubKeysUnread:  # the device is on the list; the key comes with the next refresh
            pass
    return await _changed(before, after)


async def _device_change(request: Request, change: Callable[[str], dict | None], missing: str) -> JSONResponse:
    device_id = await _device_id(request)
    if device_id is None:
        return _fail(400, "device_id is required")
    before = _switch(await _expire())
    after = change(device_id)
    if after is None:
        return _fail(404, missing)
    return await _changed(before, after)


@router.post("/device-deny")
async def device_deny(request: Request):
    return await _device_change(request, access_keys.deny_device, "no such device waiting to be approved")


@router.post("/device-remove")
async def device_remove(request: Request):
    return await _device_change(request, access_keys.remove_device, "no such device on this machine")

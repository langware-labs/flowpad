"""One webhook URL shape for every push-delivered data source: ``/api/v1/data_source/webhook/<name>``.

A source whose provider can only push (Meta's WhatsApp Cloud API lists nothing) declares it on its
class — ``webhook_challenge`` for the provider's one-time handshake, ``webhook_account`` and
``events_from_webhook`` for each delivery, ``webhook_authentic`` when the provider signs its
deliveries — and this route asks. It knows no provider.

**Two verbs, and they are different requests.** A provider calls ``GET`` once, when the webhook is
saved, and compares the echoed challenge byte for byte — so the answer is bare ``text/plain``, never
the API envelope. It calls ``POST`` forever after with the payload.

**Answer 200 to anything that parses.** Providers retry a non-2xx with backoff and replay the whole
batch, so a delivery for no source on this instance, or one carrying nothing we render, is a 200 with
a reason in the log rather than a failure. It reaches the store through the one ingestion chokepoint
the poller uses, so the digest gate and the ``ingest.*`` events apply exactly as for a polled source.

**Calls.** A source people talk to live (``Calling``) may ring a call in a delivery
(``calls_from_webhook``); each is handed to whoever answers the source (``agent_calls.ring``). A
provider that dials by webhook and wants instructions back (a phone carrier asking what to do with
a call) gets them from the class's ``webhook_reply`` — the one case the answer is not the envelope.
A carrier posts a form, not JSON; a form body is read as its fields.

**One channel, by id, from the hub** — ``POST /<source id>/webhook``: an event a hub webhook claim routed
to THIS channel (``webhook/@<provider>`` → claim → this desktop / node). The hub already checked the
vendor's signature at its edge and cut a batch into one event per message, so the vendor's own signature no
longer covers what arrives: the hub is the trust here. It reaches this app only over the instance's own hub
socket (replayed on loopback) or through a box's cookie gate, which exempts no path; both hops present the
instance's gate secret as the machine header, and any other caller is refused (403). A source that is not
here answers 404 — the hub counts a misroute, never a delivery.

``POST /<source id>/call`` starts a call from our side — a browser's SDP offer, a sound file, a
number to dial — through the source's ``start_call``, and answers what the starter needs (an SDP
answer, the call id) in the envelope; ``POST /<source id>/call/<call id>/hangup`` ends it.
"""
from __future__ import annotations

import json
import logging
import os
from urllib.parse import parse_qsl

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response

from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse
from flow_sdk.sources.errors import Rejected, SourceError

logger = logging.getLogger(__name__)

# FROZEN: providers hold this URL. It is not the entity type (now ``data_driver``) and must not follow it.
router = APIRouter(prefix="/api/v1/data_source")


async def _pushing_type(name: str, *, challenge: bool = False):
    """The LOADED driver ``name`` when a provider can deliver to it (``Pushed``); with ``challenge``, when it
    answers the provider's handshake. Never ``find``: these doors are public, and a request must not be what
    imports a project's ``source.py`` for the first time."""
    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415
    from flow_sdk.sources.protocols import Pushed  # noqa: PLC0415

    stype = DataDriver.loaded(name)
    if stype is None:
        return None
    able = stype.cls.webhook_challenge is not None if challenge else issubclass(stype.cls, Pushed)
    return stype if able else None


@router.get("/place")
async def source_place(name: str = "", project_id: str = ""):
    """Where a new source named ``name`` would be saved: the project's folder when ``project_id`` is
    given, else the user scope. The add form shows it before the source exists."""
    from flow_sdk.assets.creation import destination_in  # noqa: PLC0415
    from flow_sdk.assets.placement import Scope  # noqa: PLC0415
    from flow_sdk.builtin.asset_placement import resolve_default_harness, resolve_destination  # noqa: PLC0415
    from flow_sdk.builtin.project import Project  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415

    mount = None
    if project_id:
        project = await Project.get_by_id(project_id)
        mount = getattr(project, "fs_storage_mount_path", None) if project is not None else None
        if not mount:
            return ApiFailResponse(message="The project has no folder")
    scope = Scope.PROJECT if mount else Scope.USER
    folder = resolve_destination("data_source", scope, default_worker=await resolve_default_harness(), project_mount=mount)
    if folder is None:
        return ApiFailResponse(message="Data sources have no folder in this scope")
    path = destination_in(folder, SchemaRegistry.get("data_source"), name or "data_source")
    return ApiSuccessResponse(data={"path": str(path), "folder": str(folder)})


async def _rows(name: str) -> list:
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415

    return list(await DataSource.get_all({"provider": name}) or [])


@router.get("/webhook/{name}")
async def webhook_handshake(name: str, request: Request):
    """The provider's handshake. The class checks the offered token against every row's, in constant
    time: this endpoint is public by construction (a provider cannot carry a session)."""
    stype = await _pushing_type(name, challenge=True)
    if stype is None:
        return PlainTextResponse("no webhook for this source", status_code=404)
    rows = await _rows(name)
    source_id = request.query_params.get("source_id")
    if source_id:
        rows = [row for row in rows if str(row.id) == source_id]
        if not rows:
            return PlainTextResponse("no such source here", status_code=404)
    answer = stype.cls.webhook_challenge(dict(request.query_params), [row.config or {} for row in rows])
    if answer is None:
        logger.warning("[webhook] %s verification refused: no source carries that token", name)
        return PlainTextResponse("verification failed", status_code=403)
    return PlainTextResponse(answer)


@router.post("/webhook/{name}")
async def webhook_delivery(name: str, request: Request):
    stype = await _pushing_type(name)
    if stype is None:
        return ApiFailResponse(message=f"{name} takes no webhook deliveries")
    # The raw bytes, not a re-serialisation: a provider signs exactly what it sent.
    raw = await request.body()
    payload = _payload_of(raw, request.headers.get("content-type", ""))
    if payload is None:
        return ApiFailResponse(message="Expected a JSON object body")
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415
    from flow_sdk.schema.data_spec.webhook_spec import WebhookTargetSpec  # noqa: PLC0415

    targets_of = stype.cls.webhook_targets
    targets = targets_of(payload) if targets_of is not None else [
        WebhookTargetSpec(account=str(stype.cls.webhook_account(payload) or ""), payload=payload)
    ]
    selected = None
    source_id = request.query_params.get("source_id")
    if source_id:
        from flow_sdk.api.api_types.identifier import is_valid_uuid  # noqa: PLC0415

        if not is_valid_uuid(source_id):
            return PlainTextResponse("no such source here", status_code=404)
        selected = await DataSource.get_by_id(source_id)
        if selected is None or selected.provider != name:
            return PlainTextResponse("no such source here", status_code=404)
    matched = []
    for target in targets:
        if not target.account:
            continue
        if selected is None:
            row = await DataSource.find_for_account(name, stype.identity_config_key, target.account, part=target.part)
        else:
            # A callback for one project cannot silently select another project's account.
            key = stype.identity_config_key
            candidates = [(selected.config or {}).get(key)] if key else [selected.account_key, *(selected.account_identities or [])]
            if target.account not in {str(c or "").strip() for c in candidates}:
                continue
            part = stype.cls.account_part(selected.config or {})
            if part == target.part:
                row = selected
            elif not part and target.part:
                from flow_sdk.stream_inbox.projection import owner_of  # noqa: PLC0415

                owner = await owner_of(selected)
                row = await DataSource.find_for_account(name, key, target.account, part=target.part, owner=owner)
                if row is not None and await owner_of(row) != owner:
                    row = None
            else:
                row = None
        if row is not None:
            matched.append((row, target))
    if not matched:
        logger.warning("[webhook] %s delivery matches no source on this instance", name)
        return ApiSuccessResponse(data={"ingested": 0, "reason": "no source for this account"})
    # Authenticate the ORIGINAL signed body for EVERY target before ingesting any part.
    # No public caller can request the hub's trusted bypass, even by adding a header.
    authentic = stype.cls.webhook_authentic
    headers = {str(k).lower(): v for k, v in request.headers.items()}
    url = called_url(request)
    for row, _target in matched:
        credentials = await stype.credentials_for(row)
        if authentic is None or not authentic(headers, raw, credentials, url):
            return PlainTextResponse("signature did not verify", status_code=401)
    results = []
    for row, target in matched:
        try:
            result = await stype.ingest_pushed(row, target.payload, headers=headers, raw=raw, url=url)
        except Rejected:
            return PlainTextResponse("signature did not verify", status_code=401)
        calls = result.pop("calls", [])
        if calls:
            from flow_sdk.builtin.agent_calls import ring  # noqa: PLC0415

            result["rung"] = [call.call_id for call in calls if await ring(row, call)]
        reply = stype.cls.webhook_reply
        answer = reply(target.payload, row.config or {}) if reply is not None else None
        if answer is not None:
            body, media_type = answer
            return Response(content=body, media_type=media_type)
        results.append(result)
    if len(results) == 1:
        return ApiSuccessResponse(data=results[0])
    return ApiSuccessResponse(data={
        "ingested": sum(r.get("ingested", 0) for r in results),
        "created": sum(r.get("created", 0) for r in results),
        "reactions": sum(r.get("reactions", 0) for r in results),
        "ids": [key for r in results for key in r.get("ids", [])],
    })


def _from_the_hub(request: Request) -> bool:
    """Whether the hub's hop is calling: it presents this instance's gate secret as the machine header (the
    relay on a desktop, the hub itself on a box). A page's key and a visitor's grant pass the gates too, and
    neither may post a message as one the hub verified. With the gate switched off, nothing is held."""
    from flow_sdk.instance_settings import cookie_gate  # noqa: PLC0415
    from flow_sdk.server.middleware.cookie_gate_middleware import OFF_SWITCH_ENV  # noqa: PLC0415

    return os.environ.get(OFF_SWITCH_ENV) == "off" or cookie_gate.verify_machine(request)


@router.post("/{source_id}/webhook")
async def channel_delivery(source_id: str, request: Request):
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415

    if not _from_the_hub(request):
        return PlainTextResponse("only the hub delivers here", status_code=403)
    row = await DataSource.get_by_id(source_id)
    stype = await _pushing_type(row.provider) if row is not None else None
    if row is None or stype is None:
        logger.warning("[webhook] a hub delivery for channel %s, which is not on this instance", source_id)
        return PlainTextResponse("no such channel here", status_code=404)
    raw = await request.body()
    payload = _payload_of(raw, request.headers.get("content-type", ""))
    if payload is None:
        return ApiFailResponse(message="Expected a JSON object body")
    headers = dict(request.headers)
    nonce = str(request.headers.get("x-flowpad-probe") or "").strip()
    if nonce:
        phase = str(request.headers.get("x-flowpad-probe-phase") or "").strip()
        if phase == "route":
            return ApiSuccessResponse(data=await _answer_route_probe(row, nonce, request.headers.get("x-flowpad-probe-claim") or ""))
        if phase == "agent":
            from flow_sdk.builtin.agent_serve import admit_probe  # noqa: PLC0415

            admit_probe(str(row.id), f"probe-{nonce}")
    result = await stype.ingest_pushed(row, payload, headers=headers, raw=raw, verified_by_hub=True)
    result.pop("calls", None)
    return ApiSuccessResponse(data=result)


async def _answer_route_probe(row, nonce: str, claim_id: str) -> dict:
    """A hub connection probe's ``route`` leg: tell the hub who would answer this channel and where —
    ``"<agent> @ <place>"`` — without taking the message in."""
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

    text = f"{await _answerer_of(row)} @ {await _place_of(row)}"
    await HubProxy.call("POST", "webhook", str(claim_id), "reply", payload={"event_id": nonce, "text": text})
    return {"probe": nonce, "text": text}


async def _answerer_of(row) -> str:
    from flow_sdk.builtin.agent import Agent  # noqa: PLC0415

    owner = str(getattr(row, "owner", "") or "")
    agent = await Agent.get_by_id(owner.split("-", 1)[1]) if owner.startswith("agent-") else None
    return str(getattr(agent, "name", "") or "") if agent is not None else "nobody"


async def _place_of(row) -> str:
    """The label of the place that answers: the source's ``answer_place`` among its route places, else
    this computer — the delivery reached it here."""
    place = str(getattr(row, "answer_place", "") or "")
    places = await row.route_places() if place else []
    return next((p["label"] for p in places if p["key"] == place), "This computer")


def _no_call(why: str) -> JSONResponse:
    """A call that was not started, as the error it is: a page reads a 200 as a call on its way."""
    return JSONResponse(ApiFailResponse(message=why, status_code=400).model_dump(mode="json"), status_code=400)


@router.post("/{source_id}/call")
async def start_call(source_id: str, request: Request):
    """Start a call on a source from our side. Body ``{"offer": {...}}`` — what the source's
    ``start_call`` reads (``sdp`` from a browser, a sound file, a number to dial)."""
    from flow_sdk.builtin.agent_calls import start  # noqa: PLC0415
    from flow_sdk.builtin.data_source import DataSource  # noqa: PLC0415

    row = await DataSource.get_by_id(source_id)
    if row is None:
        return _no_call(f"no data source {source_id}")
    try:
        body = json.loads(await request.body() or b"{}")
    except ValueError:
        return _no_call("Expected a JSON object body")
    offer = body.get("offer") if isinstance(body, dict) else None
    if not isinstance(offer, dict):
        return _no_call("Expected {\"offer\": {...}}")
    try:
        answer, call = await start(row, offer)
    except (ValueError, SourceError) as exc:
        return _no_call(str(exc))
    return ApiSuccessResponse(data={**answer, "call_id": call.call_id if call is not None else answer.get("call_id", "")})


@router.post("/{source_id}/call/{call_id}/hangup")
async def hang_up(source_id: str, call_id: str):
    """End a call on this machine — the side that holds the call ends it, so the provider closes the
    line and the call is recorded as ended, whichever end the person hung up from."""
    from flow_sdk.builtin.agent_calls import active_calls, hangup  # noqa: PLC0415

    held = active_calls().get(call_id)
    if held is None or held.get("source_id") != source_id:
        return ApiSuccessResponse(data={"hung_up": False, "reason": "no such call on this source here"})
    return ApiSuccessResponse(data={"hung_up": await hangup(call_id)})


def called_url(request: Request) -> str:
    """The address the provider called, as it knows it: behind a tunnel or the hub's relay this machine's own
    host and path are not what was called. The hub names the whole public path of its webhook as the prefix."""
    from flow_sdk.builtin.faas.serve_static import _browser_scheme  # noqa: PLC0415

    head = request.headers
    host = head.get("x-forwarded-host") or head.get("host") or request.url.netloc
    path = head.get("x-forwarded-prefix") or request.url.path
    return f"{_browser_scheme(request, None)}://{host}{path}" + (f"?{request.url.query}" if request.url.query else "")


def _payload_of(raw: bytes, content_type: str):
    """A delivery's body as a dict: JSON, or a form's fields (a carrier posts a form). ``None`` if neither."""
    if "application/x-www-form-urlencoded" in content_type.lower():
        return dict(parse_qsl(raw.decode("utf-8", "replace"), keep_blank_values=True))
    try:
        payload = json.loads(raw)
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


__all__ = ["hang_up", "router", "start_call", "webhook_delivery", "webhook_handshake"]

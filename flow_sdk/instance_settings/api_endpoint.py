"""Hub ``APIEndpoint``s this box's user may call -- listed the way LLM endpoints are.

``fetch_hub_llm_endpoints`` (``instance_settings/llm_endpoint.py``) is the model and every
rule here is its rule, for the same reason:

* TWO reads, unioned. The type listing is access-scoped (rows the user holds a role on); an
  endpoint opened to every signed-in user carries no role edge, only an
  ``authenticated_roles`` stamp, so it is in the ``catalog`` alone. A shared Jev endpoint is
  exactly that case.
* ``[]`` when signed out, without asking (an idle box must not collect 401 toasts).
* A 30-second memo; ``cached_only`` answers from it and never calls out; a failed refresh
  keeps the last good list rather than emptying it. Callers that miss it together share one read.
* ``stale_ok`` is for a SCREEN: an expired memo answers now and the refresh lands behind it. A
  caller about to spend never passes it, so what it picks from is at most one memo old.
* Through ``HubProxy.try_call``: the one chokepoint that honours Local privacy mode.

Finding a DECISION endpoint is then a filter on ``kinds``, not a hub query: the hub stores
the tag, the caller keeps the kinds it needs.

A machine with no hub login (an invite box) lists nothing. It may still hold a SEALED endpoint:
the hub placed its own allocation's invoke URL, a key that can only invoke it, and what it serves
(``sealed_endpoint``). That one is offered last, and called with the key instead of a login.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlparse

from flow_sdk.instance_settings import get_instance_settings
from flow_sdk.schema.data_spec.api_endpoint_spec import APIEndpointOffer
from flow_sdk.schema.data_spec.endpoint_capability import DECISION
from flow_sdk.utils.loop_locks import join_flight

logger = logging.getLogger(__name__)

DECISION_KIND = DECISION
#: The header the hub reads the kind from. It is the hub's business only: never forwarded.
KIND_HEADER = "x-flowpad-kind"
_LIST_TTL_SECONDS = 30.0
#: An allocation's chain changes only when its roots do, so its answer is kept far longer than the
#: listing. Re-asking every 30s sent one hub read per allocation (52 at once) and stalled the hub.
_SERVES_TTL_SECONDS = 3600.0
#: A chain read that failed with nothing to fall back on is not retried before this: re-sending into
#: a slow hub is what stacked three rounds into one minute on 2026-11-25.
_SERVES_RETRY_SECONDS = 60.0
#: instance name -> (fetched_at, offers)
_list_cache: dict[str, tuple[float, list[APIEndpointOffer]]] = {}
#: The listing read in flight, per instance and event loop.
_list_inflight: dict[tuple[str, int], asyncio.Future] = {}
#: "<instance>:<endpoint id>" -> (good until, {kind: vendor host})
_serves_cache: dict[str, tuple[float, dict[str, str]]] = {}
#: (instance, kind, model) -> the endpoint id that last served it: where the next call's walk starts.
last_good_endpoint: dict[tuple[str, str, str], str] = {}
#: The chain read in flight, per "<instance>:<endpoint id>" and event loop: callers that miss at the
#: same moment join it instead of each sending the same read.
_serves_inflight: dict[tuple[str, int], asyncio.Future] = {}


#: What the hub places on a machine it gives an API budget to (hub ``agent_visitor_deployment``).
SEALED_URL_VAR = "FLOWPAD_API_ENDPOINT_URL"
SEALED_KEY_VAR = "FLOWPAD_API_ENDPOINT_KEY"
SEALED_SERVES_VAR = "FLOWPAD_API_ENDPOINT_SERVES"
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_SEALED_VARS = (SEALED_URL_VAR, SEALED_KEY_VAR, SEALED_SERVES_VAR)
#: (fetched_at, the sealed endpoint or None). A reset machine gets a new key: never kept for long.
_sealed_cache: tuple[float, "SealedEndpoint | None"] | None = None


@dataclass(frozen=True)
class SealedEndpoint:
    """This machine's own API budget: called at ``url`` with ``key``, never through a hub login."""

    offer: APIEndpointOffer
    url: str
    key: str = field(repr=False)
    serves: dict[str, str] = field(default_factory=dict)


async def _placed(names: tuple[str, ...]) -> dict[str, str]:
    """``names`` from the environment, else from where the hub places a machine's values."""
    found = {name: os.environ[name] for name in names if os.environ.get(name)}
    if len(found) == len(names):
        return found
    try:
        from flow_sdk.builtin.credential_resolver import resolve_project_secrets  # noqa: PLC0415

        placed = await resolve_project_secrets(None, only=names)
    except Exception as exc:  # noqa: BLE001 -- a machine with no store simply has no sealed endpoint
        logger.debug("sealed endpoint: could not read placed values: %s", type(exc).__name__)
        placed = {}
    return {**{name: value.get_secret_value() for name, value in placed.items()}, **found}


async def sealed_endpoint() -> SealedEndpoint | None:
    global _sealed_cache  # noqa: PLW0603 -- a module memo, like the listing's
    if _sealed_cache is not None and (time.monotonic() - _sealed_cache[0]) < _LIST_TTL_SECONDS:
        return _sealed_cache[1]
    values = await _placed(_SEALED_VARS)
    url, key = values.get(SEALED_URL_VAR, "").rstrip("/"), values.get(SEALED_KEY_VAR, "")
    sealed = None
    if url and key:
        try:
            serves = json.loads(values.get(SEALED_SERVES_VAR) or "{}")
        except ValueError:
            serves = {}
        serves = {str(k): str(v) for k, v in serves.items()} if isinstance(serves, dict) else {}
        named = _UUID.search(url)  # the allocation's id is in its invoke URL
        endpoint_id = named.group(0) if named else "sealed"
        offer = APIEndpointOffer(id=endpoint_id, name="this machine's API budget", kinds=sorted(serves))
        sealed = SealedEndpoint(offer=offer, url=url, key=key, serves=serves)
    _sealed_cache = (time.monotonic(), sealed)
    return sealed


def invalidate_api_endpoint_listing() -> None:
    global _sealed_cache  # noqa: PLW0603
    name = get_instance_settings().instance_name
    _list_cache.pop(name, None)
    # A read already in flight may predate the change that caused this call: nobody joins it any
    # more, and it no longer writes the memo (``_read_listing``).
    for key in [k for k in _list_inflight if k[0] == name]:
        _list_inflight.pop(key, None)
    _serves_cache.clear()
    _serves_inflight.clear()
    last_good_endpoint.clear()
    _sealed_cache = None


def _rows(body) -> list | None:
    """Rows out of a ``HubProxy.try_call`` answer; ``None`` only when the CALL failed (see the LLM twin)."""
    if body is None:
        return None
    if isinstance(body, list):
        return body
    data = body.get("data") if isinstance(body, dict) else None
    return data if isinstance(data, list) else []


def _offer(row: dict) -> APIEndpointOffer:
    target = row.get("target") if isinstance(row.get("target"), dict) else {}
    serves = row.get("serves") if isinstance(row.get("serves"), dict) else {}
    return APIEndpointOffer(
        id=str(row["id"]),
        name=str(row.get("name") or ""),
        kinds=[str(k) for k in (row.get("kinds") or [])],
        enabled=bool(row.get("enabled", True)),
        host=(urlparse(str(target.get("base_url") or "")).hostname or ""),
        serves={str(k): str(v) for k, v in serves.items()},
    )


async def fetch_hub_api_endpoints(*, cached_only: bool = False, stale_ok: bool = False) -> list[APIEndpointOffer]:
    from flow_sdk.cli.auth.hub_login import hub_auth_available  # noqa: PLC0415

    name = get_instance_settings().instance_name
    cached = _list_cache.get(name)
    stale = cached[1] if cached is not None else []
    if cached is not None and (time.monotonic() - cached[0]) < _LIST_TTL_SECONDS:
        return stale
    if cached_only or not hub_auth_available():
        return stale

    key = (name, id(asyncio.get_running_loop()))
    pending = join_flight(_list_inflight, key, lambda: _read_listing(key, stale))
    if stale_ok and cached is not None:
        return stale
    return await asyncio.shield(pending)


async def _read_listing(key: tuple[str, int], stale: list[APIEndpointOffer]) -> list[APIEndpointOffer]:
    """The two hub reads behind ``fetch_hub_api_endpoints``, unioned and memoised."""
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.core.status.push import publish_status_changed  # noqa: PLC0415

    requested_at = time.monotonic()  # the answer is as old as the question, however slow the hub is
    scoped, catalog = await asyncio.gather(
        HubProxy.try_call("GET", "api_endpoint"), HubProxy.try_call("GET", "api_endpoint", action="catalog")
    )
    rows = _rows(scoped)
    if rows is None:
        return stale

    offers: list[APIEndpointOffer] = []
    seen: set[str] = set()
    for row in [*rows, *(_rows(catalog) or [])]:
        if not isinstance(row, dict) or not row.get("id") or str(row["id"]) in seen:
            continue  # an endpoint the user holds a role on is ALSO in the catalog
        try:
            offers.append(_offer(row))
            seen.add(str(row["id"]))
        except Exception as exc:  # noqa: BLE001 -- one malformed row must not lose the rest
            logger.warning("fetch_hub_api_endpoints: skipped a row: %s: %s", type(exc).__name__, exc)
    if _list_inflight.get(key) is asyncio.current_task():  # else invalidated meanwhile: maybe another login's rows
        had = _list_cache.get(key[0])
        _list_cache[key[0]] = (requested_at, offers)
        if had is not None and had[1] != offers:
            publish_status_changed()  # a screen may have been answered from the list this replaces
    return offers


async def decision_endpoints(*, cached_only: bool = False, stale_ok: bool = False) -> list[APIEndpointOffer]:
    """The enabled endpoints that serve ``decision``, in the hub's order, each with the vendor host that
    answers decisions through it (a root's own; an allocation's, read from its chain)."""
    served = await endpoints_serving(DECISION_KIND, cached_only=cached_only, stale_ok=stale_ok)
    return [offer.model_copy(update={"host": host}) for offer, host in served]


async def _chain_serves(endpoint_id: str, *, cached_only: bool = False) -> dict[str, str]:
    """``{kind: vendor host}`` of what an ALLOCATION reaches through its chain, as the hub reports it
    (``api_endpoint/<id>/chain`` -> ``serves``), for a hub whose listing does not carry it. Kept for
    ``_SERVES_TTL_SECONDS``; a failed refresh keeps the last answer, and with none to keep, answers
    ``{}`` and does not ask again for ``_SERVES_RETRY_SECONDS``. ``cached_only`` never calls out."""
    key = f"{get_instance_settings().instance_name}:{endpoint_id}"
    cached = _serves_cache.get(key)
    if cached is not None and (cached_only or time.monotonic() < cached[0]):
        return cached[1]
    if cached_only:
        return {}
    flight = (key, id(asyncio.get_running_loop()))
    return await asyncio.shield(join_flight(_serves_inflight, flight, lambda: _read_chain_serves(key, endpoint_id)))


async def _read_chain_serves(key: str, endpoint_id: str) -> dict[str, str]:
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

    body = await HubProxy.try_call("GET", "api_endpoint", endpoint_id, "chain", quiet=True)
    if body is None:
        kept = _serves_cache.get(key)
        found = kept[1] if kept is not None else {}
        _serves_cache[key] = (time.monotonic() + _SERVES_RETRY_SECONDS, found)
        return found
    report = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), dict) else body
    serves = report.get("serves") if isinstance(report, dict) else None
    found = {str(k): str(v) for k, v in serves.items()} if isinstance(serves, dict) else {}
    _serves_cache[key] = (time.monotonic() + _SERVES_TTL_SECONDS, found)
    return found


async def endpoints_serving(
    kind: str, *, cached_only: bool = False, only: str = "", stale_ok: bool = False
) -> list[tuple[APIEndpointOffer, str]]:
    """``(endpoint, vendor host)`` for every enabled endpoint this user may call that serves ``kind``
    (just endpoint id ``only``, when given), in the hub's order. A ROOT serves the kinds it is tagged
    with, at its own host. An allocation has no vendor of its own -- one may draw on several roots, a
    video API and an image API behind one id -- so what it serves is read from its chain."""

    async def host_of(offer: APIEndpointOffer) -> str:
        if offer.host:
            return offer.host if kind in offer.kinds else ""
        if offer.serves:  # the hub's listing already says what the allocation reaches
            return offer.serves.get(kind, "")
        return (await _chain_serves(offer.id, cached_only=cached_only)).get(kind, "")

    offers = [
        offer
        for offer in await fetch_hub_api_endpoints(cached_only=cached_only, stale_ok=stale_ok)
        if offer.enabled and (not only or offer.id == only)
    ]
    hosts = await asyncio.gather(*(host_of(offer) for offer in offers))
    found = [(offer, host) for offer, host in zip(offers, hosts) if host]
    sealed = None if cached_only and _sealed_cache is None else await sealed_endpoint()
    if sealed is not None and kind in sealed.serves and (not only or sealed.offer.id == only):
        found.append((sealed.offer, sealed.serves[kind]))
    return found


__all__ = [
    "DECISION_KIND",
    "KIND_HEADER",
    "SealedEndpoint",
    "decision_endpoints",
    "endpoints_serving",
    "fetch_hub_api_endpoints",
    "invalidate_api_endpoint_listing",
    "last_good_endpoint",
    "sealed_endpoint",
]

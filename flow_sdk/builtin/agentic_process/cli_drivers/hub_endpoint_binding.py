"""Bind / unbind this box to a hub ``LLMEndpoint``, and report what funds each harness.

The hub, after it has logged the box in, pushes ONE thing over the box's own loopback API
(``llm-endpoint`` action on ``compute_node/@local``): the identity and hub-relative invoke
path of the endpoint this box may spend. This module persists that binding and reports the
box's funding picture back.

**A binding is an offer, not an order.** It used to be an order: binding rewrote every
hub-capable harness to ``auth_mode="api"`` / ``api_provider="flowpad"``, and unbinding
rewrote them to ``device``. That ran on every workspace open, kept no record of what it
replaced, and so silently discarded a user's device or OpenRouter choice -- while
``Capability`` itself documents that seeding must never clobber those very fields. It was
not a design requirement either: it existed only because ``resolve_worker_api_auth``
refused to consider any provider unless ``auth_mode == "api"``. With that gate gone,
``resolve_llm_endpoint`` reaches the endpoint on its own -- and on a bound box an unproven
device login yields to it -- so the write has no reason to exist.

Which means ``active_for`` now means what it says: the harnesses whose RESOLVED source is
the bound endpoint, asked of the same resolver a spawn uses, rather than a proxy field
this module had just written itself.
"""

from __future__ import annotations

import asyncio
import logging

from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import _SPECS
from flow_sdk.instance_settings.llm_endpoint import (
    BUDGETS_USED,
    SOURCE_CHOICES,
    HubLLMEndpoint,
    clear_hub_llm_endpoint,
    fetch_hub_llm_endpoints,
    get_hub_llm_endpoint,
    hub_llm_endpoint_invoke_url,
    set_hub_llm_endpoint,
)
from flow_sdk.schema.data_spec.llm_source_spec import (
    DecisionApiSpec,
    DefaultFundingSpec,
    FundingBindingSpec,
    FundingStatusSpec,
    LLMScope,
    LLMSource,
)

logger = logging.getLogger(__name__)

#: The harnesses whose ``ApiAuthSpec`` carries a hub binding -- derived, so a
#: driver that gains/loses one is picked up here without a second list.
HUB_ENDPOINT_HARNESSES: tuple[str, ...] = tuple(
    worker for worker, spec in _SPECS.items() if spec.hub_endpoint_binding is not None
)


class HubEndpointBindError(Exception):
    """A bind that cannot be honoured; ``status_code`` maps onto the HTTP answer."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


async def _sources_by_kind(scope: LLMScope = LLMScope()) -> tuple[dict, dict, dict, dict, dict]:
    """``(sources, resolved, blocked, blocked_codes, endpoints)`` for every hub-capable harness.

    ``sources``, ``resolved`` and ``blocked`` are keyed by capability kind; ``endpoints`` is
    keyed by endpoint typeid and is the union across harnesses. A verdict names an endpoint and
    mirrors none of its fields, so the client needs the rows to render a row's provider or
    model beside its reason — and sending them once, deduplicated, beats repeating an
    endpoint inside every harness's list.

    ``sources`` is the OFFER list (``llm_picker_view``), not the resolver's overlaid one. The
    screen this feeds is where a user changes their funding choice, and the overlay rules out
    every source except the one already chosen — so feeding it the overlay greys out the very
    rows that would undo a choice, which is how a box pinned to a deleted endpoint ends up with
    nothing to click. ``resolved`` still carries the overlay's answer, so what the page says is
    in use and what a spawn does still come from one producer.

    *scope* is that producer's other half. Without one this answers the box-wide question and
    a project pin is invisible — which is what it did, so the picker could never show that a
    project had taken the choice away. Passing the active project makes ``resolved`` the same
    verdict a spawn in that project gets.

    Reads only what is already local (including the endpoint memo), so this adds no
    round-trip to a status the harness picker polls.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import picker_view_for, resolve_constraint

    sources: dict[str, list[LLMSource]] = {}
    resolved: dict[str, LLMSource | None] = {}
    blocked: dict[str, str] = {}
    blocked_codes: dict[str, str] = {}
    endpoints: dict[str, dict] = {}
    # ONCE, not per harness: the constraint is a project lookup and the project is the same
    # for all four, so resolving it inside the loop was the same ``Project.get_by_id`` four
    # times per status request.
    constraint = await resolve_constraint(scope)
    for worker in HUB_ENDPOINT_HARNESSES:
        kind = worker_capability_kind(worker)
        view = await picker_view_for(worker, constraint, scope)
        sources[kind] = [c.source for c in view.offers]
        resolved[kind] = view.chosen.source if view.chosen else None
        blocked[kind] = view.blocked
        blocked_codes[kind] = view.blocked_code
        for candidate in view.offers:
            # Rendered once, not once per harness: every hub budget is offered to all of them.
            if candidate.source.endpoint_typeid not in endpoints:
                endpoints[candidate.source.endpoint_typeid] = candidate.endpoint.to_wire()
    return sources, resolved, blocked, blocked_codes, endpoints


async def _default_funding(resolved: dict[str, LLMSource | None], blocked: dict[str, str]) -> DefaultFundingSpec:
    """The set-up verdict (``DefaultFundingSpec``): the installed default's own source, else -- the
    default being absent -- any funded harness, the default vendor first."""
    from flow_sdk.core.status import default_harness_kind, is_installed  # noqa: PLC0415
    from flow_sdk.flowpad_types.vendors import default_vendor, vendor_by  # noqa: PLC0415

    kind = await default_harness_kind()
    vendor = vendor_by("capability_kind", kind) if kind else None
    if vendor is not None and is_installed(vendor.key):
        return DefaultFundingSpec(kind=kind, installed=True, source=resolved.get(kind), reason=blocked.get(kind, ""))
    funded = {k: pick for k, pick in resolved.items() if pick}
    preferred = default_vendor().capability_kind
    source = funded.get(preferred) or next(iter(funded.values()), None)
    reason = "" if source else (f"{vendor.key} is not installed" if vendor else "no harness is funded")
    return DefaultFundingSpec(kind=kind, installed=False, source=source, reason=reason)


async def _decision_api(*, refresh: bool) -> DecisionApiSpec:
    """The first hub endpoint marked ``decision`` this user may call -- the one ``decide()`` uses."""
    from flow_sdk.cli.auth.hub_login import hub_auth_available  # noqa: PLC0415
    from flow_sdk.instance_settings.api_endpoint import decision_endpoints  # noqa: PLC0415

    if not hub_auth_available():
        return DecisionApiSpec(reason="Sign in to FlowPad to use a decision API")
    offers = await decision_endpoints(cached_only=not refresh, stale_ok=True)  # shown, never spent from
    if not offers:
        return DecisionApiSpec(reason="No hub API endpoint is marked as a decision API")
    first = offers[0]
    return DecisionApiSpec(available=True, endpoint=first.typeid, name=first.name, host=first.host)


async def funding_status(*, refresh: bool = False, scope: LLMScope = LLMScope()) -> FundingStatusSpec:
    """The funding record.

    Funding facts only: whether FlowPad is signed in, which keys are stored, and who the hub
    user is are STATUS facts (``core.status``) and are read there, not repeated here.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.device_endpoints import (  # noqa: PLC0415
        migrate_capability_model_maps,
    )
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import is_choice  # noqa: PLC0415
    from flow_sdk.builtin.llm_endpoint import LLMEndpoint  # noqa: PLC0415
    from flow_sdk.core.status.build import stored_keys  # noqa: PLC0415
    from flow_sdk.db import session  # noqa: PLC0415

    keys = stored_keys()  # only providers with a key stored here: the views also offer keyless placeholders

    bound: HubLLMEndpoint | None = get_hub_llm_endpoint()
    if refresh:
        await recheck_budgets_used()
    # Listings report readable budgets. A hub-pushed Runner binding remains usable even
    # when absent from those lists; the hub authorizes each invocation independently.
    # Together: on a cold box each waits for the hub, and neither needs the other.
    available, decision = await asyncio.gather(
        fetch_hub_llm_endpoints(cached_only=not refresh), _decision_api(refresh=refresh)
    )
    await migrate_capability_model_maps()  # writes, once per process: not on the read connection below
    # One connection for the local reads. Each of the ~17 opened and closed its own, and every such step
    # waits for a turn of the event loop -- on a busy loop that was most of the answer's time.
    async with session(write=False):
        sources, resolved, blocked, blocked_codes, endpoints = await _sources_by_kind(scope)
        default = await _default_funding(resolved, blocked)
        key_roots = await LLMEndpoint.stored_key_roots(keys)
    bound_typeid = bound.endpoint_typeid if bound else ""
    record = FundingStatusSpec(
        sources=sources,
        resolved=resolved,
        blocked=blocked,
        default=default,
        decision=decision,
        blocked_codes=blocked_codes,
        chosen={
            kind: is_choice(kind.split(".")[1], scope.project_id, pick.endpoint_typeid if pick else "")
            for kind, pick in resolved.items()
        },
        endpoints=endpoints,
        # One list for the endpoint tables: the hub's budgets AND this machine's key roots -- every
        # stored key, not only those a harness offers (a key no harness speaks to is still a root,
        # and the API keys tab counts it). Readers that want one side filter by ``kind``.
        available=[endpoints.get(str(endpoint.typeid)) or endpoint.to_wire() for endpoint in available]
        + [row.to_wire() for row in key_roots],
        # Harnesses whose resolved source IS the bound endpoint -- the resolver's own reading.
        active_for=[
            kind for kind, pick in resolved.items() if pick and bound_typeid and pick.endpoint_typeid == bound_typeid
        ],
        binding=(
            FundingBindingSpec(
                endpoint_typeid=bound.endpoint_typeid,
                invoke_path=bound.invoke_path or "",
                invoke_url=hub_llm_endpoint_invoke_url() or "",
                provider=bound.provider or "",
                name=bound.name or "",
                public=bool(bound.public),
            )
            if bound
            else None
        ),
    )
    return record


async def _status(*, refresh: bool = False, scope: LLMScope = LLMScope()) -> dict:
    """The funding record, as the wire carries it."""
    return (await funding_status(refresh=refresh, scope=scope)).model_dump(mode="json")


async def hub_llm_endpoint_status(project_id: str = "") -> dict:
    """What the box is bound to and which harnesses actually route through it.

    *project_id* narrows the answer to a project's scope, so ``resolved`` reports the
    endpoint a spawn IN THAT PROJECT would spend rather than the box-wide guess. Optional:
    a caller with no project in hand (the box status screen, a CLI) asks the box-wide
    question and gets exactly the previous behaviour.
    """
    return await _status(refresh=True, scope=LLMScope.of_project(project_id))


async def bind_hub_llm_endpoint(payload: dict) -> dict:
    """Persist the hub's binding and return the status.

    Raises ``HubEndpointBindError(400)`` on a malformed payload and ``(409)`` when the box
    holds no hub login key -- a binding the box cannot sign for is not a binding, and the
    hub calls this only after login, so 409 means "wrong order".

    **This no longer rewrites any ``Capability``.** It used to force every hub-capable
    harness to ``auth_mode="api"`` / ``api_provider="flowpad"``, on every workspace open,
    with no memory of what it replaced -- silently discarding a user's device or
    OpenRouter choice while ``Capability`` itself documents that seeding must never
    clobber that field. That write was a workaround for a resolver gate that no longer
    exists. A binding is an OFFER: a machine the hub runs spends it by itself, a person's own machine
    only once they pick it (``llm_source``).
    """
    from flow_sdk.cli.auth.hub_login import resolve_hub_api_key

    if not resolve_hub_api_key():
        raise HubEndpointBindError("box is not logged in to the hub; log it in before binding an LLM endpoint", 409)
    try:
        bound = set_hub_llm_endpoint(
            payload.get("endpoint_typeid"),
            payload.get("invoke_path"),
            provider=payload.get("provider"),
            name=payload.get("name"),
            models_allow=payload.get("models_allow"),
            tiers=payload.get("tiers"),
            default_model=payload.get("default_model"),
            effective_default_model=payload.get("effective_default_model"),
        )
    except ValueError as exc:
        raise HubEndpointBindError(str(exc), 400) from exc

    logger.info(f"[llm-endpoint] box bound to hub endpoint {bound.endpoint_typeid}")
    return await _status()


async def unbind_hub_llm_endpoint() -> dict:
    """Drop the binding and return the status.

    Nothing to revert any more: binding stopped writing to ``Capability``, so unbinding
    simply removes the offer and the resolver falls back down the ladder on its own.
    """
    was_bound = clear_hub_llm_endpoint()
    status = await _status()
    return {**status, "was_bound": was_bound}


def _hub_key() -> str | None:
    """The hub login key. Imported per call so a monkeypatch on it applies -- a module-scope
    binding would freeze the function at import time (same reason as ``_hub_has_token``)."""
    from flow_sdk.cli.auth.hub_login import resolve_hub_api_key  # noqa: PLC0415

    return resolve_hub_api_key()


async def _pin_project_endpoint(payload: dict) -> dict:
    """Rung 2: make every worker in a project spend one endpoint. ``endpoint_typeid`` empty unpins.

    The project field has had no writer at all -- the resolver read
    ``Project.llm_endpoint_typeid`` and nothing set it -- so this is it, and it lives beside
    ``select_llm_source`` rather than in the CLI that first needed it, so a project picker in
    the UI inherits it instead of growing a second one. Mirrors
    ``AgenticProcess.set_llm_endpoint``, the rung-1 equivalent.

    Only a HUB endpoint can be pinned: ``_apply_constraint`` matches a constraint against
    ``endpoint.kind == HUB``, so a device or stored-key typeid here would match nothing and
    rule out every source instead -- a project nobody could spawn in. Refused up front rather
    than written and discovered at the next spawn.
    """
    from flow_sdk.builtin.llm_endpoint import LLMEndpointKind  # noqa: PLC0415
    from flow_sdk.builtin.project import Project  # noqa: PLC0415
    from flow_sdk.db.drivers.db_base_record import TypeId  # noqa: PLC0415
    from flow_sdk.schema.data_spec.llm_source_spec import LLMSourceKind  # noqa: PLC0415

    project_id = str(payload.get("project_id") or "").strip()
    if not project_id:
        raise HubEndpointBindError("project_id is required to pin a project", 400)
    project = await Project.get_by_id(project_id)
    if project is None:
        raise HubEndpointBindError(f"unknown project {project_id!r}", 404)

    typeid = str(payload.get("endpoint_typeid") or "").strip()
    if typeid:
        kind = str(payload.get("kind") or LLMSourceKind.ENDPOINT.value)
        if kind != LLMSourceKind.ENDPOINT.value:
            raise HubEndpointBindError(f"a project can only be pinned to a hub endpoint, not {kind!r}", 400)
        try:
            TypeId(typeid)
        except (TypeError, ValueError) as exc:
            raise HubEndpointBindError(f"{typeid!r} is not an endpoint id", 400) from exc
        endpoints = await fetch_hub_llm_endpoints()
        known = next((e for e in endpoints if str(e.typeid) == typeid), None)
        if known is not None and known.kind != LLMEndpointKind.HUB:
            raise HubEndpointBindError(f"{known.name or typeid} is not a hub endpoint, so a project cannot pin it", 400)

    project.llm_endpoint_typeid = typeid or None
    await project.save()
    logger.info(f"[llm-endpoint] project {project_id}: pinned to {typeid or '(none)'}")
    return await _status(scope=LLMScope.of_project(project_id))


async def skip_llm_setup() -> dict:
    """The person chose NOT to pick a source now — the chooser's Skip.

    ``flow llm set auto`` is blocked on ``llm_config_msg`` waiting for the box to be funded, and
    nothing about the box changes when someone declines, so without this frame the command would
    wait on a person who has already left. Same one producer, same neutral ``auth_method`` as the
    picker (see ``select_llm_source``); ``auth_data.skipped`` is the one thing the waiter reads.
    Nothing is written: skipping is an answer to the question, not a setting.
    """
    from flow_sdk.app.actions.desktop_oauth import broadcast_llm_config_msg  # noqa: PLC0415

    await broadcast_llm_config_msg(False, "llm_source", auth_data={"skipped": True})
    return {"skipped": True}


async def select_llm_source(payload: dict) -> dict:
    """Choose which ``LLMSource`` funds one harness, and return the refreshed status.

    ``payload["scope"]`` picks WHERE the choice lands: ``"user"`` (default) is this box and is
    what the picker's Use button has always written; ``"project"`` writes the project's rung-2
    pin instead and leaves every ``Capability`` alone; ``"session_choice"`` is what a person picks in the
    app for the project they are in, held in memory until Flowpad restarts (:func:`_choose_for_project`). Same one entry point either way, so a
    surface never has to know which row a scope corresponds to.

    This is the ONE write behind the picker, and it writes a PREFERENCE -- the same
    ``Capability.auth_mode`` / ``api_provider`` pair the resolver reads on rung 3. The mapping
    from a source kind to those two fields lives here rather than in a component, so a screen
    never has to know that "the hub endpoint" is spelled ``(api, flowpad)``.

    Choosing an endpoint OTHER than the bound one also moves the box binding, because that
    binding is what "which budget this box spends by default" means. It is an offer, not an
    order, so the box may change it -- but the hub re-pushes its own answer on the next
    workspace-ready, which is the honest contract: the hub decides what this box is entitled
    to, the box decides whether to spend it.

    Deliberately a sub-action rather than the bare ``POST``: that one means "the hub is binding
    this box" and answers 409 without a hub login key, so a user picking their own OpenRouter key
    would be told the box is not logged in to the hub. (Canonical statement; the callers point
    here rather than restating it.)
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.capability import Capability
    from flow_sdk.flowpad_types.enums.lm_provider_enums import LMApiProvider
    from flow_sdk.schema.data_spec.llm_source_spec import LLMSourceKind

    scope = str(payload.get("scope") or "user")
    if scope == "project":
        return await _pin_project_endpoint(payload)
    if scope == "session_choice":
        return await _choose_for_project(payload)
    if scope != "user":
        raise HubEndpointBindError(f"unknown scope {scope!r}", 400)

    hub_key = bool(_hub_key())
    harness = str(payload.get("harness") or "").strip()
    if not harness:
        raise HubEndpointBindError("harness is required", 400)
    # Accept either spelling -- a worker type ("claude") or the capability kind it maps to.
    kind_key = harness if harness.startswith("harness.") else worker_capability_kind(harness)
    cap = await Capability.get_by_kind(kind_key)
    if cap is None:
        raise HubEndpointBindError(f"unknown harness {harness!r}", 404)

    try:
        source_kind = LLMSourceKind(str(payload.get("kind") or ""))
    except ValueError as exc:
        raise HubEndpointBindError(f"unknown source kind {payload.get('kind')!r}", 400) from exc

    if source_kind is LLMSourceKind.DEVICE:
        cap.auth_mode, cap.api_provider = "device", None
    elif source_kind is LLMSourceKind.API_KEY:
        provider = str(payload.get("provider") or "")
        try:
            LMApiProvider(provider)
        except ValueError as exc:
            raise HubEndpointBindError(f"unknown provider {provider!r}", 400) from exc
        cap.auth_mode, cap.api_provider = "api", provider
    else:
        typeid = str(payload.get("endpoint_typeid") or "")
        bound = get_hub_llm_endpoint()
        # A PUBLIC endpoint is the one hub budget a box may choose without a hub login: the
        # caller says so (``flow llm user use <id>`` on a box that never signed in), or the box
        # is already bound to it that way. Anything else still needs a key to sign with.
        asked_public = payload.get("public") is True
        public = asked_public or (
            bound is not None and bound.public and (not typeid or bound.endpoint_typeid == typeid)
        )
        if not hub_key and not public:
            raise HubEndpointBindError("this box is not logged in to the hub", 409)
        if not typeid and bound is None:
            raise HubEndpointBindError("no hub endpoint is available to this box", 400)
        if typeid and (bound is None or bound.endpoint_typeid != typeid or asked_public):
            from flow_sdk.builtin.llm_endpoint import hub_invoke_path  # noqa: PLC0415
            from flow_sdk.db.drivers.db_base_record import TypeId  # noqa: PLC0415

            try:
                parsed = TypeId(typeid)
            except (TypeError, ValueError) as exc:
                raise HubEndpointBindError(f"{typeid!r} is not an endpoint id", 400) from exc
            set_hub_llm_endpoint(
                typeid,
                hub_invoke_path(parsed),
                provider=str(payload.get("provider") or ""),
                name=str(payload.get("name") or ""),
                public=public,
                hub_origin=str(payload.get("hub_origin") or "") if public else "",
                # A public budget is unlisted to a signed-out box: the sizes the hub sends with it are
                # the only ones a spawn will ever see.
                tiers=payload.get("tiers") if isinstance(payload.get("tiers"), dict) else None,
                default_model=payload.get("default_model"),
                effective_default_model=payload.get("effective_default_model"),
            )
        cap.auth_mode, cap.api_provider = "api", LMApiProvider.FLOWPAD.value

    await cap.save(notify=True)
    for key in [k for k in SOURCE_CHOICES if k[1] == kind_key]:  # setting the machine up is the newer word
        del SOURCE_CHOICES[key]
    logger.info(f"[llm-endpoint] {kind_key}: user chose {source_kind.value}")
    # Announce the change on the channel that means "this box's LLM config changed". The
    # Capability row's own notify reaches entity WATCHERS, which is the UI and nobody else;
    # ``flow llm set auto`` is a separate PROCESS holding a socket open with nothing watched,
    # waiting to learn that the box can now fund a call. This is that frame -- and it is why
    # the command needs no poll interval and no timeout.
    from flow_sdk.app.actions.desktop_oauth import broadcast_llm_config_msg  # noqa: PLC0415

    await broadcast_llm_config_msg(
        True,
        # NOT the provider name: `oauth-service.ts` reads `auth_method` as "the flow for this
        # provider finished", so a real provider id here could complete an unrelated in-flight
        # grant. The detail rides in auth_data instead.
        "llm_source",
        auth_data={
            "harness": kind_key,
            "kind": source_kind.value,
            "provider": cap.api_provider or "",
        },
    )
    return await _status()


async def _choose_for_project(payload: dict) -> dict:
    """What a person picked for one harness in one project (``""``: work outside any project), until Flowpad
    restarts. Writes no row: neither the ``Capability`` nor the box's binding changes, so no other project
    and no later run spends it. Refused when the source cannot pay, with the source's own reason."""
    from flow_sdk.app.actions.desktop_oauth import broadcast_llm_config_msg  # noqa: PLC0415
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (  # noqa: PLC0415
        worker_capability_kind,
    )
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import llm_picker_view  # noqa: PLC0415

    project_id = str(payload.get("project_id") or "")
    harness = str(payload.get("harness") or "").strip()
    workers = {worker_capability_kind(w): w for w in HUB_ENDPOINT_HARNESSES}
    kind = harness if harness.startswith("harness.") else worker_capability_kind(harness)
    if kind not in workers:
        raise HubEndpointBindError(f"unknown harness {harness!r}", 404)
    typeid = str(payload.get("endpoint_typeid") or "")
    if typeid in BUDGETS_USED:  # topped up since it was refused?
        await recheck_budgets_used()
    offers = (await llm_picker_view(workers[kind])).offers
    offer = next((c.source for c in offers if c.source.endpoint_typeid == typeid), None)
    if offer is None:
        raise HubEndpointBindError(f"{harness} has no source {typeid!r}", 404)
    if not offer.eligible:
        raise HubEndpointBindError(offer.reason or f"{offer.name} cannot be used", 409)
    SOURCE_CHOICES[(project_id, kind)] = typeid
    logger.info(f"[llm-endpoint] {kind}: {typeid} picked for project {project_id or '-'}")
    await broadcast_llm_config_msg(True, "llm_source", auth_data={"harness": kind, "project_id": project_id})
    return await _status(scope=LLMScope.of_project(project_id))


def _endpoint_id(raw: str) -> str:
    """The bare uuid out of any spelling of an endpoint id the hub hands out.

    Three reach here, all the hub's own: the row's bare ``id``, the typeid form ``sources``
    and the chain hops carry, and the colon form the bind payload uses. Strip the prefix
    rather than parse a ``TypeId`` -- this only needs the suffix to build a path, and whether
    that suffix names a real endpoint is the hub's answer to give, not ours.
    """
    from flow_sdk.schema.types import EntityType  # noqa: PLC0415

    raw = str(raw or "").strip()
    if not raw:
        raise HubEndpointBindError("endpoint_typeid is required", 400)
    prefix = EntityType.LLM_ENDPOINT.value
    endpoint_id = raw[len(prefix) + 1 :].strip() if raw.startswith((f"{prefix}-", f"{prefix}:")) else raw
    if not endpoint_id:
        raise HubEndpointBindError(f"{raw!r} is not an endpoint id", 400)
    return endpoint_id


def _require_hub_login() -> None:
    """A box with no hub key cannot ask the hub anything; say so rather than 502 later."""
    from flow_sdk.cli.auth.hub_login import resolve_hub_api_key  # noqa: PLC0415

    if not resolve_hub_api_key():
        raise HubEndpointBindError("this box is not logged in to the hub", 409)


async def test_hub_llm_endpoint(payload: dict) -> dict:
    """Send ONE minimal completion down an endpoint's chain and report the verdict.

    A pass-through to the hub's own ``test`` action, and deliberately nothing more: the
    verdict covers the credential, every hop's filters and budget, the routing and the
    provider, and none of that is knowable from here. The box has no ``llm_endpoint`` rows
    (the type is a read-only projection), so the desktop UI cannot reach that action the way
    the hub UI does -- ``dataManager`` would call this box, which 404s. This is the same
    channel the listing already rides.

    **What the test spends is never this machine's credentials.** The call is made BY THE HUB,
    down the endpoint's own resolved chain, with the provider key attached to whichever root
    that chain ends at (``test_action`` -> ``_forward``, the same code path as ``invoke``). A
    vendor CLI's OAuth session and a key stored in this box's sod store are not reachable from
    there, so a green verdict cannot be one of those wearing the endpoint's name. When the
    chain ends at no root with a key, the hub answers 503 "no usable source" rather than
    falling back to anything.

    Returns the hub's answer verbatim. A REFUSED call is a verdict, not an error, and comes
    back inside the success envelope with ``ok: false``; only a transport/auth failure raises.
    """
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415
    from flow_sdk.schema.data_spec.hub_failure_spec import HubFailureKind  # noqa: PLC0415

    endpoint_ref = str(payload.get("endpoint_typeid") or payload.get("id") or "")
    endpoint_id = _endpoint_id(endpoint_ref)
    bound = get_hub_llm_endpoint()
    if bound is not None and bound.public and _endpoint_id(bound.endpoint_typeid) == endpoint_id:
        from flow_sdk.cli.auth.hub_login import resolve_hub_api_key  # noqa: PLC0415

        if not resolve_hub_api_key():
            return await _test_public_endpoint(bound)
    _require_hub_login()

    try:
        model = str(payload.get("model") or "").strip()
        return await HubProxy.call(
            "POST", "llm_endpoint", endpoint_id, "test", payload={"model": model} if model else {}
        )
    except HubError as exc:
        if exc.kind is HubFailureKind.NOT_CONFIGURED:
            raise HubEndpointBindError("no hub is configured for this box", 409) from exc
        raise HubEndpointBindError(f"hub refused the test: {exc}", 502) from exc


async def _test_public_endpoint(bound: HubLLMEndpoint) -> dict:
    """Spend one token through a PUBLIC endpoint from a box with no hub login.

    The hub's ``test`` action is deliberately not in the anonymous grant -- a caller holding
    only the id may spend the budget and list its models, nothing else -- so the honest test is
    the thing a worker is about to do: one minimal completion through the invoke URL, signed
    with the same placeholder a spawn sends.
    """
    from flow_sdk.builtin.llm_endpoint import PUBLIC_ENDPOINT_TOKEN  # noqa: PLC0415

    model = _TEST_MODELS["openrouter"]
    return await _spend_one(
        f"{hub_llm_endpoint_invoke_url()}/v1/chat/completions",
        {"Authorization": f"Bearer {PUBLIC_ENDPOINT_TOKEN}"},
        {"model": model, "max_tokens": 1, "messages": [{"role": "user", "content": "hi"}]},
        model,
    )


async def chain_hub_llm_endpoint(endpoint_ref: str) -> dict:
    """The hub's resolved chain for one endpoint: which hops a call travels and which root's
    key it ends up spending.

    The companion of ``test``. The verdict alone says a call SUCCEEDED; it does not say what
    paid for it, and "it worked" is exactly the answer a person cannot check. This report
    names the root, whether that root holds a credential, and which root this caller is stuck
    to -- so a screen can state the funding rather than imply it.

    Same reason for living here as ``test``: the hub's ``chain`` action addresses an entity
    this box has no row for.
    """
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415
    from flow_sdk.schema.data_spec.hub_failure_spec import HubFailureKind  # noqa: PLC0415

    endpoint_id = _endpoint_id(endpoint_ref)
    _require_hub_login()

    try:
        body = await HubProxy.call("GET", "llm_endpoint", endpoint_id, action="chain")
    except HubError as exc:
        if exc.kind is HubFailureKind.NOT_CONFIGURED:
            raise HubEndpointBindError("no hub is configured for this box", 409) from exc
        raise HubEndpointBindError(f"hub refused the chain read: {exc}", 502) from exc
    # ``HubProxy.call("GET")`` answers the envelope for a type listing and the bare payload for an action;
    # both shapes are real (see ``fetch_hub_llm_endpoints._rows``), so unwrap defensively.
    data = body.get("data") if isinstance(body, dict) and "data" in body else body
    return data if isinstance(data, dict) else {}


async def recheck_budgets_used() -> None:
    """Ask the hub about each budget a turn was refused on, and forget the ones with money left again
    (a raised cap, an upgrade, a new day). One chain read per spent budget; one the hub cannot answer
    for stays spent."""
    typeids = list(BUDGETS_USED)
    chains = await asyncio.gather(*(chain_hub_llm_endpoint(t) for t in typeids), return_exceptions=True)
    for typeid, chain in zip(typeids, chains):
        if isinstance(chain, HubEndpointBindError):
            continue
        if isinstance(chain, BaseException):
            raise chain
        windows = [
            w
            for hop in chain.get("hops") or []
            for key, w in (hop.get("remaining") or {}).items()
            if key.startswith(("cost_usd", "tokens"))
        ]
        if not any(w.get("remaining", 1) <= 0 for w in windows):
            BUDGETS_USED.discard(typeid)


async def llm_binding(payload: dict) -> dict:
    """One source, rendered for a shell — per harness, what to export and what to write first.

    ``flow llm use`` at shell scope is the only caller: the user names a row from the picker's
    own list and wants to type ``claude`` / ``codex`` / ``opencode`` into that terminal. It
    persists NOTHING, which is what separates it from ``select_llm_source`` -- the choice
    reaches only the shell that evaluates the answer.

    The recipe stays server-side (``api_auth.shell_binding``) so the four ``ProviderBinding``
    definitions remain the one description of how a harness reaches a provider. A CLI that
    built the env itself would be a second one, and the two would drift the first time a
    vendor changed a variable.

    A harness that cannot use this source reports ``reason`` instead of a binding, using the
    resolver's own sentence -- so "why not" reads the same here as on the picker and in a
    spawn failure.
    """
    from dataclasses import asdict

    from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import (
        binding_for_candidate,
        shell_binding,
        user_binding,
    )
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import picker_view_for, resolve_constraint

    typeid = str(payload.get("endpoint_typeid") or "").strip()
    if not typeid:
        raise HubEndpointBindError("endpoint_typeid is required", 400)

    harness = str(payload.get("harness") or "all").strip() or "all"
    if harness != "all" and harness not in HUB_ENDPOINT_HARNESSES:
        raise HubEndpointBindError(f"unknown harness {harness!r}", 404)
    workers = HUB_ENDPOINT_HARNESSES if harness == "all" else (harness,)

    # ONCE, not per harness, and the OFFER list rather than the overlaid one -- the same two
    # decisions ``_sources_by_kind`` makes, for the same reasons. Calling ``list_llm_candidates``
    # in the loop re-read the whole inventory per harness and threw away an overlay sort each
    # time; ``llm_source`` documents that exact regression ("four harnesses became eight
    # inventories per status poll"). Offers is also the list ``flow llm list`` numbers rows off,
    # so a row number and this lookup cannot disagree.
    constraint = await resolve_constraint(LLMScope())
    out: dict[str, dict] = {}
    for worker in workers:
        offers = (await picker_view_for(worker, constraint)).offers
        candidate = next((c for c in offers if c.source.endpoint_typeid == typeid), None)
        if candidate is None:
            out[worker] = {"reason": f"{worker} has no source {typeid}"}
            continue
        if not candidate.source.eligible:
            out[worker] = {"reason": candidate.source.reason or f"{candidate.source.name} is unusable"}
            continue
        try:
            auth = await binding_for_candidate(worker, candidate)
        except Exception as exc:  # noqa: BLE001 -- one harness must not lose the others
            out[worker] = {"reason": str(exc)}
            continue
        if auth is None:
            # A device login: the vendor CLI reads its own credentials, so there is nothing to
            # export. Saying so beats an empty env block that reads like a failure.
            out[worker] = {"device": True, "name": candidate.source.name}
            continue
        # ``shell``: fund ONE terminal, persist nothing. ``user``: write where the harness looks
        # by default, so every terminal is funded. Both from the same ``auth``, so a box-wide
        # setup and an ad-hoc shell can never disagree about how to reach a provider.
        # ``asdict`` rather than a field-by-field copy: a field added to either dataclass reaches
        # the caller without a second edit here, which is how ``user`` came to be missed once.
        out[worker] = {
            **asdict(shell_binding(worker, auth)),
            "user": asdict(user_binding(worker, auth)),
            "model": auth.model_slug or "",
            "name": candidate.source.name,
        }
    return {"endpoint_typeid": typeid, "harnesses": out}


#: The cheapest model each provider will answer a one-token completion with. A test that
#: spends is only honest if it spends the least it can: the question is "can this key buy
#: tokens", and the smallest model answers it for the smallest amount.
_TEST_MODELS = {
    "openrouter": "openai/gpt-5-mini",
    "openai": "gpt-5-mini",
    "anthropic": "claude-haiku-4.5",
}


def _verdict(ok: bool, *, status: int = 0, model: str = "", latency_ms: int = 0, message: str = "") -> dict:
    """The one shape every source kind answers a test in.

    Deliberately the hub's ``test`` shape verbatim (``LLMEndpointTestResult``), so the page
    renders one verdict component for three unrelated checks. A refusal is a VERDICT and comes
    back inside the success envelope with ``ok: false`` -- only a transport failure raises.
    """
    return {"ok": ok, "status": status, "model": model, "latency_ms": latency_ms, "message": message}


async def _test_device_login(worker_type: str, *, force: bool) -> dict:
    """Ask the vendor CLI whether THIS login works.

    ``force`` drops a latched refusal first, and is for a person pressing Test: the latch is
    exactly what they are disputing, since a refusal the harness made mid-turn survives a
    silent re-probe on purpose (a stored credential proves presence, not validity). The
    arrival probe passes ``force=False`` -- it is automatic, and automatically overturning a
    refusal the harness itself made is how a signed-out harness comes to read as signed in.

    The honest limit, stated rather than hidden: a device login is a credential for a TERMINAL
    (``LLMEndpointKind.DEVICE`` is ``invocable=False``), so nothing here can spend it. This
    reports what the vendor's own ``auth-status`` says and never claims to have bought a token
    with it -- unlike the other two kinds, which really do.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.capability import Capability

    cap = await Capability.get_by_kind(worker_capability_kind(worker_type))
    if cap is None:
        return _verdict(False, message=f"no capability row for {worker_type}")
    # Deliberately NOT ``auth_status_action``, though it is the other forced probe. That one
    # answers "what funds this harness" -- it resolves the box endpoint and reports THAT -- so
    # pressing Test on a signed-in device login replied "using the hub endpoint", which is the
    # complaint this whole action exists to fix. Here the row asks about ITSELF.
    # ``force`` only when a PERSON pressed Test. The latch exists because a refusal the
    # harness made mid-turn is stronger evidence than ``auth-status``, which reports a
    # credential's presence and never its validity -- so an automatic probe that cleared it
    # would resurrect "signed in" for a login the harness itself had just refused. The
    # arrival probe is automatic and therefore never forces; the button is the user saying
    # they fixed it, and may.
    if force:
        cap.login_denied = False
    result = await cap.refresh_login_state()
    if result is None:
        return _verdict(False, message=f"{worker_type} has no device login to test")
    status = str(getattr(result.status, "value", result.status) or "")
    signed_in = status == "logged_in"
    # ``unknown`` is not a sign-out: the probe timed out or could not parse the vendor's
    # output, and saying "signed out" for that is the exact conflation the driver contract
    # forbids. It reports as a failed TEST with the probe's own words, and (by
    # ``_mirror_probe_to_login_state``) moves ``login_state`` in neither direction.
    return _verdict(
        signed_in,
        status=200 if signed_in else 401,
        message="" if signed_in else (result.message or f"{worker_type} reports: {status or 'no answer'}"),
    )


async def _test_api_key(provider: str) -> dict:
    """Spend one token through the stored key, and report what the provider said.

    A real completion, because the question a person asks this button is "will a run work",
    and every cheaper check answers a different one: a key can be present, well-formed and
    accepted for authentication while the account behind it has no credit -- which fails a
    spawn at the first turn, with the key still looking perfect on this page.

    The key never leaves this machine: the call goes straight to the provider from the box
    that stores it, which is the same path a worker's own key auth takes.
    """
    from flow_sdk.cli.auth.lm_api_keys import get_lm_api  # noqa: PLC0415

    key = get_lm_api(provider)
    if not key:
        return _verdict(False, status=401, message=f"no {provider} key is stored on this machine")
    import time

    from flow_sdk.builtin.llm_endpoint import LM_SECRET_PREFIX, LLMEndpoint
    from flow_sdk.external_apis.llm.errors import LLMError

    endpoint = await LLMEndpoint.find_by_secret(f"{LM_SECRET_PREFIX}{provider}") or LLMEndpoint(provider=provider)
    endpoint._explicit_api_key = key
    model = endpoint.tiers.get("sm", "")
    started = time.monotonic()
    try:
        # Preserve the old _spend_one HTTP client's default five-second ceiling.
        await endpoint.client().test_completion(timeout=5.0)
        return _verdict(True, status=200, model=model, latency_ms=int((time.monotonic() - started) * 1000))
    except LLMError as exc:
        return _verdict(
            False,
            status=exc.status,
            model=model,
            message=exc.message,
            latency_ms=int((time.monotonic() - started) * 1000),
        )


async def _spend_one(url: str, headers: dict, body: dict, model: str) -> dict:
    """POST one minimal completion and turn whatever came back into a verdict."""
    import time  # noqa: PLC0415

    import httpx  # noqa: PLC0415

    started = time.monotonic()
    try:
        # No timeout of our own: httpx's default bounds this, and inventing a budget here to
        # ride past a slow provider is the move the repo's timeout rule forbids.
        async with httpx.AsyncClient() as client:
            response = await client.post(url, headers=headers, json=body)
    except httpx.HTTPError as exc:
        return _verdict(False, model=model, latency_ms=int((time.monotonic() - started) * 1000), message=str(exc))
    latency = int((time.monotonic() - started) * 1000)
    if response.status_code < 400:
        return _verdict(True, status=response.status_code, model=model, latency_ms=latency)
    # The provider's own sentence, never one of ours: "insufficient credit" and "invalid key"
    # are different problems with different cures, and only it knows which this is.
    detail = ""
    try:
        payload = response.json()
        detail = str((payload.get("error") or {}).get("message") or "") if isinstance(payload, dict) else ""
    except ValueError:
        detail = ""
    return _verdict(
        False,
        status=response.status_code,
        model=model,
        latency_ms=latency,
        message=detail or response.text[:200] or f"HTTP {response.status_code}",
    )


async def check_llm_source(payload: dict) -> dict:
    """Does THIS source work — one row, one answer.

    The page has three kinds of row and they fail for three unrelated reasons: a device login
    is signed out, a stored key is revoked or out of credit, a hub endpoint is unbound or its
    budget is spent. One button per row, each running the check that kind actually needs, is
    the only way a verdict means anything -- the single Test this replaces asked "is the
    harness signed in" and answered it on every row alike, including rows where sign-in is not
    what funds anything.

    Dispatches on the endpoint KIND rather than the harness, because that is what decides which
    credential is under test. ``harness`` is still required for the device kind: a device login
    is per-harness and has no other identity.
    """
    from flow_sdk.builtin.llm_endpoint import LLMEndpointKind  # noqa: PLC0415

    kind = str(payload.get("kind") or "").strip()
    if kind == LLMEndpointKind.DEVICE:
        worker = str(payload.get("harness") or "").strip()
        if not worker:
            raise HubEndpointBindError("harness is required to test a device login", 400)
        return await _test_device_login(
            worker.split(".")[1] if worker.startswith("harness.") else worker,
            force=bool(payload.get("force")),
        )
    if kind == LLMEndpointKind.API_KEY:
        provider = str(payload.get("provider") or "").strip()
        if not provider:
            raise HubEndpointBindError("provider is required to test a stored key", 400)
        return await _test_api_key(provider)
    if kind == LLMEndpointKind.HUB:
        return await test_hub_llm_endpoint(payload)
    raise HubEndpointBindError(f"unknown source kind {kind!r}", 400)

"""Per-instance binding to a hub ``LLMEndpoint`` — pushed by the hub, read at spawn.

After a sandbox logs in, the hub tells it (over the same loopback channel it
already uses for every box action) which hub ``LLMEndpoint`` its coding-CLI
harnesses should route through:

    POST /api/v1/graph/compute_node/@local/llm-endpoint
    {"endpoint_typeid": "llm_endpoint:<id>", "invoke_path": "/api/v1/graph/llm_endpoint/<id>/invoke", ...}

The box stores exactly that — an identity and a hub-RELATIVE path — and nothing
else: no URL (the hub origin is whatever ``FLOWPAD_HUB_URL`` says at call time,
so a hub that moves does not strand the binding) and no credential (the "key"
for this provider IS the hub login key the box already holds; see
``cli/auth/lm_api_keys.get_lm_api``).

Stored via ``app_config`` (``<instance_dir>/config.json``), same as
``runtime.py`` and for the same reason: not a secret. Which endpoint a box was
told to use is not sensitive; the login key that makes it usable lives in the
sod. Memoized per instance NAME like ``runtime.py``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING

from flow_sdk.cli import app_config
from flow_sdk.instance_settings import get_instance_settings

if TYPE_CHECKING:
    from flow_sdk.builtin.llm_endpoint import LLMEndpoint

logger = logging.getLogger(__name__)

_CONFIG_KEY = "hub_llm_endpoint"
#: The listing is a read-through of hub state, and the harness modal polls the status action it
#: rides on. A short memo keeps that polling off the hub without ever holding a stale answer for
#: long enough to matter.
_LIST_TTL_SECONDS = 30.0
#: How often a spawn asks a silent hub for its model, and the wait between. A hub that is slow for a moment
#: (a new machine taking over) must not cost the person their answer.
_MODEL_CONFIG_TRIES = 3
_MODEL_CONFIG_PAUSE_SECONDS = 2.0
#: The listing read in flight, per instance and event loop. Callers that miss the memo at the same
#: moment (a WS drop fires several) join it instead of each sending the same two hub reads.
_inflight: dict[tuple[str, int], asyncio.Future] = {}


@dataclass(frozen=True)
class HubLLMEndpoint:
    """What the hub told this instance. ``invoke_path`` is the FULL hub path
    (``/api/v1/graph/llm_endpoint/<id>/invoke``), joined onto the hub ORIGIN."""

    endpoint_typeid: str
    invoke_path: str
    provider: str = ""
    name: str = ""
    #: The hub opened this budget to whoever holds its id, so spending it needs NO hub login:
    #: the id is the bearer. Set by ``flow llm user use <id>`` on a box that never signed in.
    public: bool = False
    #: Where a PUBLIC binding's hub lives, when the box was told (``--hub``). A pushed binding
    #: never carries one -- the hub that pushed it is the hub this box is logged in to, read
    #: from ``FLOWPAD_HUB_URL`` at call time. A loginless box has no such relationship to read,
    #: so the origin it was given travels with the binding it belongs to.
    hub_origin: str = ""
    #: The models the endpoint's whole chain (team, org) permits, in the order the admin wrote
    #: them. A person's allowance states no filters of its own, so this is where a box learns
    #: what its default model may be.
    models_allow: tuple[str, ...] = ()
    #: ``{sm, md, lg}`` -> model, inherited down the endpoint's chain, as the hub pushed it -- so a
    #: spawn knows each size's model before any listing has been read.
    tiers: dict = field(default_factory=dict)
    default_model: str | None = None
    effective_default_model: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


# ``None`` (unbound -- every desktop install) is a real cached value, hence ``in``.
_cache: dict[str, HubLLMEndpoint | None] = {}
#: The ``config.json`` stamp each memo was read at. A box runs several processes (the chat
#: service, the admin service, the workspace) and the hub's push lands in only one of them,
#: so a memo that never looked at the file again kept every other process on the old budget
#: until it restarted -- a deployed agent kept calling a deleted allocation and got 403.
_stamp: dict[str, tuple[int, int] | None] = {}


def _config_stamp() -> tuple[int, int] | None:
    """``(inode, mtime_ns)`` of the instance's ``config.json``; ``None`` when it does not exist.
    ``app_config`` writes by ``os.replace``, so every write moves at least one of the two."""
    try:
        st = app_config._config_file_path().stat()
    except OSError:
        return None
    return (st.st_ino, st.st_mtime_ns)


def _validated(
    endpoint_typeid, invoke_path, provider="", name="", public=False, hub_origin="", models_allow=(), tiers=None,
    default_model=None, effective_default_model=None,
) -> HubLLMEndpoint:
    """The ONE rule for a usable binding: a non-empty id and a hub-relative path.
    Raises ``ValueError`` -- callers decide whether that is a 400 or "unbound"."""
    endpoint_typeid = str(endpoint_typeid or "").strip()
    invoke_path = str(invoke_path or "").strip()
    if not endpoint_typeid:
        raise ValueError("endpoint_typeid is required")
    if not invoke_path.startswith("/") or "://" in invoke_path:
        raise ValueError("invoke_path must be a hub-relative path")
    hub_origin = str(hub_origin or "").strip().rstrip("/")
    if hub_origin and not hub_origin.startswith(("http://", "https://")):
        raise ValueError("hub origin must be an http(s) URL")
    return HubLLMEndpoint(
        endpoint_typeid=endpoint_typeid,
        invoke_path=invoke_path.rstrip("/"),
        provider=str(provider or ""),
        name=str(name or ""),
        public=bool(public),
        hub_origin=hub_origin if public else "",
        models_allow=tuple(str(m) for m in (models_allow or ()) if str(m).strip()),
        tiers=_clean_tiers(tiers),
        default_model=default_model,
        effective_default_model=effective_default_model,
    )


def _parse(raw) -> HubLLMEndpoint | None:
    if not isinstance(raw, dict):
        return None
    try:
        return _validated(
            raw.get("endpoint_typeid"),
            raw.get("invoke_path"),
            raw.get("provider"),
            raw.get("name"),
            raw.get("public") is True,
            raw.get("hub_origin"),
            raw.get("models_allow"),
            raw.get("tiers"),
            raw.get("default_model"),
            raw.get("effective_default_model"),
        )
    except ValueError:
        # A record written by a newer/older build must not brick spawn: unbound.
        return None


def get_hub_llm_endpoint() -> HubLLMEndpoint | None:
    """The endpoint the hub bound this instance to, or ``None`` when unbound."""
    key = get_instance_settings().instance_name
    stamp = _config_stamp()
    if key in _cache and _stamp.get(key) == stamp:
        return _cache[key]
    bound = _parse(app_config.get_config(_CONFIG_KEY))
    _cache[key] = bound
    _stamp[key] = stamp
    return bound


def set_hub_llm_endpoint(
    endpoint_typeid: str,
    invoke_path: str,
    *,
    provider: str = "",
    name: str = "",
    public: bool = False,
    hub_origin: str = "",
    models_allow=(),
    tiers=None,
    default_model=None,
    effective_default_model=None,
) -> HubLLMEndpoint:
    """Persist the hub's binding for this instance and return it.

    Raises ``ValueError`` on an empty id or a path that is not hub-relative. The
    sole writer is the ``llm-endpoint`` box action, which only the hub calls.
    """
    bound = _validated(endpoint_typeid, invoke_path, provider, name, public, hub_origin, models_allow, tiers,
                       default_model, effective_default_model)
    app_config.set_config(_CONFIG_KEY, bound.to_dict())
    instance = get_instance_settings().instance_name
    _cache[instance] = bound
    _stamp[instance] = _config_stamp()
    return bound


def clear_hub_llm_endpoint() -> bool:
    """Drop the binding. Returns whether one was set."""
    was_bound = get_hub_llm_endpoint() is not None
    app_config.set_config(_CONFIG_KEY, None)
    instance = get_instance_settings().instance_name
    _cache[instance] = None
    _stamp[instance] = _config_stamp()
    return was_bound


def reset_cache() -> None:
    """Drop the memos. For tests, which move instance dirs under the module's feet."""
    _cache.clear()
    _stamp.clear()
    _list_cache.clear()
    _inflight.clear()


def hub_origin(endpoint_typeid: str = "") -> str:
    """The hub ORIGIN (``FLOWPAD_HUB_URL`` without the ``/api/v1`` prefix), read at
    call time so a re-pointed hub is honoured without re-binding.

    Asked about a specific endpoint, a PUBLIC binding to it answers first: a loginless box
    has no hub of its own, only the one it was told that budget lives on.
    """
    from flow_sdk.cloud_client.client import ApiConfig  # noqa: PLC0415

    bound = get_hub_llm_endpoint() if endpoint_typeid else None
    if bound is not None and bound.hub_origin and bound.endpoint_typeid == endpoint_typeid:
        return bound.hub_origin
    return ApiConfig.from_env().app_base_url or ""


def public_binding(endpoint_typeid: str = "") -> HubLLMEndpoint | None:
    """This box's binding when it is a PUBLIC one (and, if asked, to that endpoint), else ``None``.

    The one predicate behind "may this box spend a hub endpoint without a hub login".
    """
    bound = get_hub_llm_endpoint()
    if bound is None or not bound.public:
        return None
    if endpoint_typeid and bound.endpoint_typeid != endpoint_typeid:
        return None
    return bound


def hub_llm_endpoint_invoke_url() -> str | None:
    """The absolute invoke URL a harness points at (no trailing slash), or ``None``
    when unbound. Computed, never stored."""
    bound = get_hub_llm_endpoint()
    if bound is None:
        return None
    return f"{hub_origin(bound.endpoint_typeid)}{bound.invoke_path}"


# ── what this user may spend ──────────────────────────────────────────────────
#
# The binding above is what the hub PUSHED. This is everything the signed-in user could be given
# instead: their own allocations plus anything shared with them.

#: instance name -> (fetched_at, endpoints)
_list_cache: dict[str, tuple[float, list["LLMEndpoint"]]] = {}

#: Endpoint typeids of budgets the hub refused a turn on: each funds nothing until the hub reports money
#: left on its chain (``hub_endpoint_binding.recheck_budgets_used``). Whether a budget has money is the
#: hub's answer, given at invoke time, so this is learnt from a refused turn and never guessed.
BUDGETS_USED: set[str] = set()


def invalidate_endpoint_listing() -> None:
    """Drop the readable endpoint cache; read visibility never revokes a binding."""
    name = get_instance_settings().instance_name
    _list_cache.pop(name, None)
    # A read already in flight may predate the change that caused this call: the next caller
    # starts a fresh one rather than joining it.
    for key in [k for k in _inflight if k[0] == name]:
        _inflight.pop(key, None)


def _allows(row: dict, action: str) -> bool | None:
    """Whether the hub's permission expansion lets the caller run ``action`` on this endpoint --
    ``update`` (may CHANGE it) or ``allocate`` (may carve a sub-budget from it).

    ``None`` when the row carries no expansion at all -- an older hub, or a read that did not ask
    for one. Unknown is not "no": a caller that treated it as "no" would read every row on an
    admin's screen as a wallet handed to them.
    """
    expand = row.get("expand") if isinstance(row, dict) else None
    actions = expand.get("allowed_actions") if isinstance(expand, dict) else None
    return (action in actions) if isinstance(actions, list) else None


def _root_provider(row: dict) -> str | None:
    """Who actually pays for this endpoint, out of the hub's permission expansion.

    A chain row (an allowance, a team or org pool) has no provider of its own: its ``provider``
    field is the entity default, ``openrouter``, whoever pays. The hub answers the real one beside
    ``mine`` (``LLMEndpoint.expand_permissions``). ``None`` when the row carries no expansion.
    """
    expand = row.get("expand") if isinstance(row, dict) else None
    provider = expand.get("root_provider") if isinstance(expand, dict) else None
    return provider if isinstance(provider, str) and provider else None


def _is_mine(row: dict) -> bool | None:
    """Whether this endpoint is the caller's OWN to spend, out of the hub's permission expansion.

    The SAME block ``_allows`` reads, answering the other question about it: "may I change
    this" and "is this mine" are not the same, and neither implies the other. The hub answers it
    while it holds both the caller and the row (``LLMEndpoint.expand_permissions``), so there is no
    second read and nothing to join here.

    ``None`` when the row carries no expansion -- a catalog row, which is asked for deliberately
    without one, or a read that did not ask. Unknown is not "no".
    """
    expand = row.get("expand") if isinstance(row, dict) else None
    mine = expand.get("mine") if isinstance(expand, dict) else None
    return mine if isinstance(mine, bool) else None


def _clean_tiers(raw) -> dict[str, str]:
    """``{size: model}`` with every empty or non-string model dropped; ``{}`` for anything not a dict."""
    if not isinstance(raw, dict):
        return {}
    return {str(size): model for size, model in raw.items() if isinstance(model, str) and model}


def _row_tiers(row: dict) -> dict[str, str]:
    """``{sm, md, lg}`` -> model, from the hub's ``expand.tiers`` (sizes inherited down the row's chain).

    A size the chain does not declare is left out, so a spawn asking for it is refused in words
    rather than handed a guess. A row with no expansion (a catalog row) falls back to its OWN
    ``tiers`` -- exact for a root, which is what the catalog serves; ``{}`` from an older hub.
    """
    expand = row.get("expand") if isinstance(row, dict) else None
    tiers = expand.get("tiers") if isinstance(expand, dict) else None
    return _clean_tiers(tiers if isinstance(tiers, dict) else (row.get("tiers") if isinstance(row, dict) else None))


async def fetch_model_config(endpoint_typeid: str, *, public: bool = False, model: str | None = None):
    """Fresh narrow metadata, never the stale inventory cache; concrete old-hub calls remain usable.

    A hub that did not answer is asked again, then ``LLMTimeout``; one that refused is ``LLMError`` at once.
    """
    from flow_sdk.builtin.llm_endpoint import PUBLIC_ENDPOINT_TOKEN
    from flow_sdk.cloud_client.hub_proxy import HubProxy, _unwrap
    from flow_sdk.cloud_client.shared.errors import HubError
    from flow_sdk.external_apis.llm.errors import LLMError, LLMTimeout
    from flow_sdk.external_apis.llm.model_selection import TEXT_TIERS, EndpointModelConfig
    from flow_sdk.fs_store.type_id import TypeId
    from flow_sdk.schema.data_spec.hub_failure_spec import HubFailureKind
    from flow_sdk.schema.types import EntityType

    parsed = TypeId(endpoint_typeid)
    if parsed.type != EntityType.LLM_ENDPOINT:
        raise LLMError("Model configuration requires an LLM endpoint")
    url = f"{hub_origin(endpoint_typeid)}/api/v1/graph/llm_endpoint/{parsed.id}/model-config"
    for attempt in range(1, _MODEL_CONFIG_TRIES + 1):
        try:
            response = await HubProxy.send(
                "GET",
                url,
                anonymous=public,
                quiet=True,
                headers={"Authorization": f"Bearer {PUBLIC_ENDPOINT_TOKEN}"} if public else None,
            )
            # Only a missing/unsupported route on an older hub permits bypassing
            # metadata. Authorization, transport and malformed success responses
            # are real failures, even when a concrete model was supplied.
            if response.status_code in (404, 405, 501) and model and model not in TEXT_TIERS and model != "embedding":
                return EndpointModelConfig(
                    endpoint_typeid=endpoint_typeid, tiers={}, default_model=None, effective_default_model=None
                )
            config = EndpointModelConfig.model_validate(_unwrap(response, strict=True))
            if str(TypeId(config.endpoint_typeid)) != str(parsed):
                raise ValueError("endpoint identity mismatch")
            return config
        except Exception as exc:
            silent = isinstance(exc, HubError) and exc.kind in (HubFailureKind.OFFLINE, HubFailureKind.SERVER_ERROR)
            if not silent or exc.status_code == 501:  # 501: an older hub without this route
                raise LLMError(
                    "Cannot read this endpoint's model configuration; restore hub access or update the hub"
                ) from exc
            if attempt == _MODEL_CONFIG_TRIES:
                raise LLMTimeout("Flowpad did not answer in time; try again in a moment") from exc
            logger.warning("[llm] model-config try %d of %d failed: %s", attempt, _MODEL_CONFIG_TRIES, exc)
        await asyncio.sleep(_MODEL_CONFIG_PAUSE_SECONDS)


async def fetch_hub_llm_endpoints(*, cached_only: bool = False) -> list["LLMEndpoint"]:
    """Every ``LLMEndpoint`` the signed-in hub user may spend, as the hub serializes them.

    The hub scopes a type listing to the caller (the principal is the query's source entity), so this
    returns exactly what that user holds a role on -- their own allocations and anything shared with
    them -- and nothing about the pools they merely draw THROUGH.

    Answers ``[]`` when logged out or when the hub is unreachable, rather than raising: a signed-out
    box is an ordinary state here, the same way ``get_lm_api(FLOWPAD)`` answers ``None``. A picker
    that cannot reach the hub should show nothing, not fail the screen it sits on -- and a failed
    refresh keeps the last good list rather than emptying it.

    ``cached_only`` answers from the memo and never calls out. It is for paths the HUB itself
    initiates -- binding an endpoint, for one -- where reaching back to the hub mid-request buys
    nothing and makes a hub-side call depend on a second hub-side call completing.
    """
    from flow_sdk.cli.auth.hub_login import hub_auth_available  # noqa: PLC0415

    name = get_instance_settings().instance_name
    cached = _list_cache.get(name)
    stale = cached[1] if cached is not None else []
    # The memo is consulted before anything else: resolving the hub key is a config read plus a
    # keychain round-trip, and a cache hit should cost neither.
    if cached is not None and (time.monotonic() - cached[0]) < _LIST_TTL_SECONDS:
        return stale
    if cached_only:
        return stale

    # A budget is a thing a hub USER may spend, so with nobody signed in there is no question to
    # ask. Asking anyway is what put "Cloud Request Failed ... 401: Forbidden access" on an idle
    # box: every surface that lists endpoints (the Assets tree root, the funding chip, the picker)
    # drives this read on open, ``client_hooks._on_response`` reports every 401 verbatim, and
    # enough of them in one window pull the "hub errors suppressed" toast in behind it. Same
    # predicate, same reason, as the gates in ``handle_conversation_list`` and ``stream_inbox.catchup``.
    #
    # BELOW the memo deliberately, so a cache hit still costs nothing -- the comment above stays
    # true, and the ``cached_only`` spawn path (documented as never calling out, and already
    # resolving the key for itself in ``llm_source._hub_has_token``) does not pay a second
    # credential read for a request it was never going to make.
    #
    # ``hub_auth_available`` and not ``resolve_hub_api_key(require_live=True)``: the expensive one
    # buys nothing here. Its extra check is ``creds.is_expired``, which is the SAME check
    # ``_on_request`` already makes before attaching the key -- and on a hit that raises
    # ``HubAuthExpiredError`` instead of sending, so a locally-expired login never reached the hub
    # to be 401'd in the first place. A hub-side expiry, meanwhile, leaves ``expires_at`` None
    # (``is_expired`` answers False) and passes both predicates alike. Signed out is the state
    # this gate can actually see, and the cheap predicate sees it exactly as well.
    #
    # ``stale`` (``[]`` on a cold box) rather than a bare ``[]``, for the same reason the failure
    # paths below return it: the memo above already answers from it for a TTL, so emptying the
    # picker here would only make the list blink out at an arbitrary 30s boundary.
    if not hub_auth_available():
        return stale

    key = (name, id(asyncio.get_running_loop()))
    from flow_sdk.utils.loop_locks import join_flight  # noqa: PLC0415

    pending = join_flight(_inflight, key, lambda: _read_hub_listing(name, stale))
    # An expired memo is still the right answer to show NOW: the hub's scoped listing takes
    # seconds (p50 2.6s on prod), and waiting on it made every open after 30s idle pay it.
    # The refresh above lands in the memo for the next read; only a cold box waits.
    if cached is not None:
        return stale
    return await asyncio.shield(pending)


async def _read_hub_listing(name: str, stale: list["LLMEndpoint"]) -> list["LLMEndpoint"]:
    """The two hub reads behind ``fetch_hub_llm_endpoints``, unioned and memoised."""
    from flow_sdk.builtin.llm_endpoint import LLMEndpoint, LLMEndpointKind  # noqa: PLC0415
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

    # ``HubProxy.try_call`` rather than a hand-built client: it is the one chokepoint that honours Local
    # privacy mode (nothing may leave the box) and it reuses the pooled client. It answers None on
    # any failure, including logged-out.
    # TWO reads, unioned, because the hub answers "what may I spend" in two places and neither is
    # complete alone. The ordinary type listing is ACCESS-SCOPED: it returns rows this user holds a
    # role edge on. The seeded global root holds no role edge for anybody -- it is stamped
    # ``authenticated_roles: reader`` -- so it appears only in ``catalog``, the deliberately
    # un-scoped discovery listing. Reading just the first silently omits the one endpoint EVERY
    # signed-in user can always spend, which is the difference between a picker that offers a
    # fallback and one that tells a logged-in user they have nothing. ``use-llm-endpoints.ts``
    # already unions both; this is the box catching up.
    def _rows(body) -> list | None:
        """Rows out of a ``HubProxy.try_call`` answer, or ``None`` when the CALL failed.

        Three shapes, all real, all observed against a live hub: the type listing answers
        the envelope dict; the ``catalog`` ACTION answers a bare list; and a successful but
        EMPTY listing answers ``{}`` with no ``data`` key at all. Only ``HubProxy.try_call``'s own
        ``None`` means failure -- an empty answer means zero rows, and conflating the two
        made the union return early and never read the catalog, which is exactly the row
        this function exists to add."""
        if body is None:
            return None
        if isinstance(body, list):
            return body
        data = body.get("data") if isinstance(body, dict) else None
        return data if isinstance(data, list) else []

    # ``expand=permissions`` on the SCOPED listing only, and the asymmetry is the point. It answers
    # "may this person change this budget", which separates a wallet handed TO them from one they
    # administer FOR somebody else -- on the wire those two are otherwise identical rows. The
    # catalog is deliberately asked WITHOUT it: those rows reach every signed-in user through a
    # stamp rather than a role edge, and a "cannot change it" there would read as "it was given to
    # me", turning the shared pool into everybody's personal wallet.
    # Cache freshness starts when the read begins, rather than after network latency.
    requested_at = time.monotonic()
    # The two reads are independent, so they go out together.
    scoped, catalog = await asyncio.gather(
        HubProxy.try_call("GET", "llm_endpoint", params={"expand": "permissions"}, strict=True),
        HubProxy.try_call("GET", "llm_endpoint", action="catalog", strict=True),
    )
    rows = _rows(scoped)
    if rows is None:
        return stale
    held = {str(row.get("id") or "") for row in rows if isinstance(row, dict)}
    # A failed catalog read costs only the fallback: answering with the scoped rows beats
    # answering with nothing.
    rows = list(rows) + list(_rows(catalog) or [])
    fields = set(LLMEndpoint.model_fields)
    endpoints: list[LLMEndpoint] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        row_id = str(row.get("id") or "")
        if row_id and row_id in seen:
            continue  # an endpoint this user holds a role on is ALSO in the catalog
        try:
            # The hub serializes more than this projection declares (expansions, attribution). Take
            # only what we mirror, so a hub that grows a field cannot break the picker.
            payload = {k: v for k, v in row.items() if k in fields}
            # ``kind`` is OURS, not the hub's: everything this call returns is by definition a hub
            # budget. Forcing it means a hub that one day ships a field of the same name with a
            # different meaning cannot turn a hub endpoint into a local one.
            payload["kind"] = LLMEndpointKind.HUB
            # ``None`` unless this row came from the scoped listing WITH an answer -- see the field.
            payload["can_administer"] = _allows(row, "update") if row_id in held else None
            payload["can_allocate"] = _allows(row, "allocate") if row_id in held else None
            # Off the SAME expansion block as ``can_administer`` above -- one read answers both.
            payload["is_mine"] = _is_mine(row) if row_id in held else None
            # Name who pays, not the entity default a chain row carries.
            if root_provider := _root_provider(row):
                payload["provider"] = root_provider
            # The model each size runs, inherited down the hub chain.
            payload["tiers"] = _row_tiers(row)
            expansion = row.get("expand") or {}
            payload["effective_default_model"] = expansion.get("effective_default_model", row.get("effective_default_model"))
            endpoints.append(LLMEndpoint(**payload))
            if row_id:
                seen.add(row_id)
        except Exception as exc:  # noqa: BLE001 -- one malformed row must not lose the rest
            logger.warning("fetch_hub_llm_endpoints: skipped a row: %s: %s", type(exc).__name__, exc)
    _list_cache[name] = (requested_at, endpoints)
    return endpoints

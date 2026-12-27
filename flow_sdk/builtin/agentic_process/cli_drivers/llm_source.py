"""Which ``LLMSource`` funds a spawn — the inventory, the overlay, and the resolver.

The shape itself lives in ``schema/data_spec/llm_source_spec`` (stdlib + pydantic, no
cycle). This module is everything that needs to look at the box: what sources exist for
a harness right now, which of them may fund it, and which one wins.

Two producers, deliberately separate:

* **inventory** (``_inventory``) — what EXISTS: installed harnesses and their cached
  login state, configured provider keys, the hub endpoints this box may spend. Cheap,
  context-free, and served by the memos that already exist.
* **overlay** (``list_llm_candidates``) — what may fund THIS process: eligibility, rank,
  reasons. Pure and per-call.

Keeping them apart is not tidiness. It is what lets the resolver promise the thing that
matters: **resolution makes no network calls.** It needs a typeid, a local key read and
cached availability -- nothing else. Merge the two and the first person to need a fresh
endpoint list puts an ``await`` on the hub in front of every worker spawn.

The ladder, most specific first::

    1. process.llm_endpoint_typeid    hard -- this process was told to spend it
    2. project.llm_endpoint_typeid    hard -- the project enforces it
    3. Capability.auth_mode/provider  hard -- what the user explicitly asked for
    4. device -> api_key -> endpoint  soft -- the default order, when nobody asked

Everything EXPLICIT is hard; only the default order is soft. When a hard rung cannot be
honoured we raise, naming what imposed it -- falling back would lose the accounting the
constraint existed to guarantee and silently spend something the caller did not choose.
Rung 4 is the only one that yields, because nothing was asked for in the first place.

### Why the device rung is not simply "first"

``Capability.login_state`` is ``Persist.FALSE`` -- DB-only, never mirrored into
metadata.json. The startup sweep RESOLVES it (``discovery._resolve_login_states``) and
re-probes on every boot, so it is normally a real verdict rather than ``None`` by the time
anything resolves a spawn. ``_mirror_probe_to_login_state`` deliberately never writes a
verdict for a probe that did not decide, so ``None`` still means *"nobody has asked"*, not
*"asked and it failed"* -- it just is no longer the COMMON state.

It used to be. Nothing probed at startup, so ``None`` was what every box had, and the rule
below silently resolved every unbound desktop box to a device login nobody had verified --
a spawn handed no credentials at all when that login did not exist.

That leaves two failure modes pulling in opposite directions:

* treat ``None`` as usable and a fresh sandbox -- claude installed, never logged in --
  picks device login and hangs the turn on a vendor login picker;
* treat ``None`` as unusable and every desktop user who never opened the harness screen
  loses a device login that works perfectly well.

The signal that separates them is the **box binding**: the hub pushing an endpoint to a
box is a deliberate act that says what that box is for. So an unproven device login
keeps its place at the head of the order on an unbound box (which is exactly today's
behaviour, preserved), and yields to the endpoint on a bound one. A device login the
box has positively been TOLD is signed out is ineligible either way -- that is a
verdict, and we honour verdicts.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, NamedTuple

from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import driver_api_auth_spec
from flow_sdk.builtin.agentic_process.launch_health import CLI_CRASHES, WINNING_REFUSALS
from flow_sdk.cli.auth.lm_api_keys import KEY_REJECTIONS
from flow_sdk.flowpad_types.enums.lm_provider_enums import LMApiProvider
from flow_sdk.instance_settings.llm_endpoint import BUDGETS_USED
from flow_sdk.schema.data_spec.llm_source_spec import (
    LLMScope,
    LLMSource,
    LLMSourceAuthority,
    LLMSourceOrigin,
    LLMSourceRefusal,
)

if TYPE_CHECKING:
    from flow_sdk.builtin.llm_endpoint import LLMEndpoint
    from flow_sdk.core.status import InstallState, LoginState

logger = logging.getLogger(__name__)


def _rank(kind: str) -> int:
    """The rank band of a source kind (``device`` / ``api_key`` / ``endpoint``) in the user's order
    (``preferences.llm_source_order``). Only rung 4 (nobody asked) reads it -- a process, project or
    explicit harness choice still wins."""
    from flow_sdk.preferences import llm_source_order  # noqa: PLC0415

    return llm_source_order().index(kind) * 10


def _hub_stub(
    typeid: str,
    *,
    name: str = "",
    provider: str = "",
    public: bool = False,
    tiers: dict | None = None,
    default_model: str | None = None,
    effective_default_model: str | None = None,
) -> "LLMEndpoint":
    """A hub endpoint we know only by typeid.

    Used for the two cases where a budget is named before any listing describes it: the
    pushed binding arriving ahead of the cache, and a constraint naming an endpoint this box
    has never seen. When *typeid* is a valid ``llm_endpoint`` TypeId, keep its real hub id
    so direct callers (``LLMEndpoint.client()``, ``runner._box_llm()``) invoke the real
    budget instead of a minted projection UUID that the hub rejects with 403. Fall back to a
    deterministic projection only for non-TypeId keys so status polls never flap.
    """
    from flow_sdk.builtin.llm_endpoint import LLMEndpoint  # noqa: PLC0415
    from flow_sdk.fs_store.type_id import TypeId  # noqa: PLC0415

    fields = dict(
        name=name,
        provider=provider,
        public=public,
        tiers=dict(tiers or {}),
        default_model=default_model,
        effective_default_model=effective_default_model,
    )
    try:
        parsed = TypeId(str(typeid))
    except (TypeError, ValueError):
        parsed = None
    if parsed is not None and parsed.type == LLMEndpoint.get_type() and parsed.id:
        return LLMEndpoint(id=parsed.id, kind="hub", **fields)
    return LLMEndpoint.projection("hub", typeid, **fields)


class Constraint(NamedTuple):
    """The endpoint a scope is REQUIRED to answer with (``resolve_constraint``), and what the pin says of it."""

    typeid: str
    origin: LLMSourceOrigin
    public: bool = False
    #: The endpoint's sizes, when the pin carries them (a public budget's brief); else none known.
    tiers: dict | None = None


class Candidate(NamedTuple):
    """One endpoint and this harness's verdict on it.

    The pair travels together because the verdict names an endpoint and almost every caller
    needs both: the picker renders the row's provider beside the verdict's reason, and a
    spawn reads the row's key and model slugs after the verdict chose it. Returning them
    separately would make every consumer rebuild the join.
    """

    endpoint: "LLMEndpoint"
    source: LLMSource


class LLMSourceError(Exception):
    """No source can fund this spawn. Carries every candidate's reason.

    The message is a rendering of the list, not a separate sentence written here: the
    whole point of ``LLMSource.reason`` is that one explanation serves the picker and
    the failure alike.
    """

    def __init__(self, worker_type: str, sources: list[LLMSource]):
        self.worker_type = worker_type
        self.sources = list(sources)
        lines = [f"  - {s.name or s.endpoint_typeid}: {s.reason or 'unavailable'}" for s in self.sources]
        body = "\n".join(lines) if lines else "  (no source of any kind is configured)"
        super().__init__(f"{worker_type} has no usable LLM source:\n{body}")


# ── inventory ────────────────────────────────────────────────────────────────────


def _device_source(
    worker_type: str, install: "InstallState", login: "LoginState", stored: "LLMEndpoint | None" = None
) -> Candidate:
    """The vendor device login for *worker_type*, judged on the STATUS record's facts.

    Funding never re-derives a status fact: whether the CLI is installed and whether it is
    signed in come from ``core.status`` and are only TRANSLATED here into "may this pay".
    Only a login a probe confirmed can fund a turn. A login nobody has checked is not
    presumed to work -- presuming it is what made every absent vendor CLI the active
    funding source on a box with nothing installed; the spawn path probes an unchecked
    harness before it resolves (``resolve_llm_endpoint``), so this costs a check, not a turn.
    """
    from flow_sdk.builtin.llm_endpoint import LLMEndpoint  # noqa: PLC0415
    from flow_sdk.core.status import InstallState, LoginState  # noqa: PLC0415

    name = f"{worker_type} device login"
    # The stored row (its model sizes and custom names) when the user configured one; same typeid.
    endpoint = stored if stored is not None else LLMEndpoint.device_projection(worker_type, name=name)
    typeid = str(endpoint.typeid)

    def verdict(
        *,
        reason: str = "",
        code: LLMSourceRefusal | None = None,
        authority: LLMSourceAuthority = LLMSourceAuthority.CACHED,
    ) -> Candidate:
        eligible = not reason
        return Candidate(
            endpoint,
            LLMSource(
                endpoint_typeid=typeid,
                name=name,
                rank=_rank("device"),
                eligible=eligible,
                auto=eligible,
                authority=authority,
                detail="signed in" if eligible else "",
                reason=reason,
                reason_code=code.value if code else "",
            ),
        )

    if install not in (InstallState.INSTALLED, InstallState.BUILT_IN):
        return verdict(
            reason=f"{worker_type} is not installed",
            code=LLMSourceRefusal.NOT_INSTALLED,
            authority=LLMSourceAuthority.PROVEN,
        )
    if crashed := CLI_CRASHES.get(worker_type):
        return verdict(reason=f"{worker_type} crashed on start: {crashed[:200]}", code=LLMSourceRefusal.CLI_CRASHED)
    if login is LoginState.SIGNED_IN:
        return verdict()
    refusals = {
        LoginState.SIGNED_OUT: (f"{worker_type} is signed out", LLMSourceRefusal.SIGNED_OUT),
        LoginState.ERROR: (f"{worker_type} sign-in failed", LLMSourceRefusal.LOGIN_FAILED),
        LoginState.SIGNING_IN: (f"{worker_type} is still signing in", LLMSourceRefusal.SIGNING_IN),
        LoginState.N_A: (f"{worker_type} has no login of its own", LLMSourceRefusal.NO_LOGIN),
    }
    if login is LoginState.NOT_CHECKED:
        return verdict(
            reason=f"{worker_type} sign-in has not been checked",
            code=LLMSourceRefusal.LOGIN_NOT_CHECKED,
            authority=LLMSourceAuthority.PRESUMED,
        )
    reason, code = refusals[login]
    return verdict(reason=reason, code=code)


def _key_sources(spec, rows: dict, stored: set[str], hints: dict[str, str] | None = None) -> list[Candidate]:
    """One candidate per provider this harness supports, over that provider's endpoint row.

    *rows* is the local ``api_key`` endpoints keyed by secret name, *stored* is the set of
    PROVIDERS with a stored key and *hints* their masked
    ``****last4`` (both from ``core.status.stored_keys``) — all read ONCE by the caller, because this
    runs per harness and the answers do not vary between them.

    Presence is tested against those NAMES, never by decrypting a value. Reading a secret
    opens, decrypts and re-parses the whole sod blob; asking four harnesses whether a key
    exists would do that four times to learn something the listing already knows.

    A provider with no row yet gets an unsaved projection with a stable id, so the picker can
    offer it greyed and a selection cannot flap between reads.

    Validity is deliberately NOT checked: probing a provider is a network call, and a spawn
    must never wait on a provider's account API to find out whether it may start. A bad key
    fails at the first request, loudly and quickly.
    """
    from flow_sdk.builtin.llm_endpoint import LM_SECRET_PREFIX, LLMEndpoint  # noqa: PLC0415

    out: list[Candidate] = []
    providers = dict.fromkeys((*(p.value for p in spec.supported_providers), *(row.provider for row in rows.values())))
    for provider in providers:
        if provider == LMApiProvider.FLOWPAD:
            continue  # the hub endpoint is its own kind, not a "key"
        secret_name = f"{LM_SECRET_PREFIX}{provider}"
        endpoint = rows.get(secret_name) or LLMEndpoint.key_projection(provider)
        # An ``OPENROUTER_API_KEY`` in the environment is a convenience for in-process calls,
        # not a statement about what this box is configured to spend, so it is not consulted.
        has_key = provider in stored
        rejected = KEY_REJECTIONS.get(provider) if has_key else None
        reason, code = (
            (f"{provider} rejected the stored key: {rejected['reason']}", "key_rejected")
            if rejected
            else ("", "")
            if has_key
            else (f"no {provider} key is stored on this machine", "no_key")
        )
        if provider not in spec.supported_providers:
            reason, code = f"this harness cannot use local {provider} credentials", "unsupported_provider"
        elif not endpoint.enabled:
            reason, code = "this endpoint is disabled", "endpoint_disabled"
        out.append(
            Candidate(
                endpoint,
                LLMSource(
                    endpoint_typeid=str(endpoint.typeid),
                    name=endpoint.name or f"{provider} key",
                    # Display only: the masked hint of the stored key, so the picker can say
                    # WHICH key funds this; nothing for a slot with no key.
                    detail=(hints or {}).get(provider, "") if has_key else "",
                    rank=_rank("api_key"),
                    eligible=not reason,
                    auto=not reason,
                    # CACHED, not PROVEN: a key's NAME was listed, its value was never tried.
                    authority=LLMSourceAuthority.CACHED,
                    reason=reason,
                    reason_code=code,
                ),
            )
        )
    return out


def _endpoint_sources(spec, endpoints, bound, hub_logged_in: bool) -> list[Candidate]:
    """The hub endpoints this harness could spend.

    Availability is *presumed*: whether a chain ends in a root with a live credential is
    the hub's answer to give, and it gives it at invoke time. Only the bound endpoint is
    ``auto`` -- the others are offers, and choosing between budgets is not a decision to
    make silently on someone's behalf.
    """

    if spec.hub_endpoint_binding is None:
        return []
    bound_typeid = bound.endpoint_typeid if bound else ""
    rows: dict[str, "LLMEndpoint"] = {str(e.typeid): e for e in endpoints}
    if bound_typeid and bound_typeid not in rows:
        # A Reader listing is not invocation authority: Runner-only grants are absent.
        # Preserve the hub's explicit choice and let invoke enforce current access. Never
        # silently switch to a personal subscription because the budget was not readable.
        rows[bound_typeid] = _hub_stub(
            bound_typeid,
            name=bound.name if bound else "",
            provider=bound.provider if bound else "",
            public=bool(bound and bound.public),
            tiers=bound.tiers if bound else None,
            default_model=bound.default_model if bound else None,
            effective_default_model=bound.effective_default_model if bound else None,
        )
    out: list[Candidate] = []
    rank = _rank("endpoint")  # one preference read, not one per budget
    for typeid, endpoint in rows.items():
        name = endpoint.name or "hub endpoint"
        reason, code = "", ""
        # A PUBLIC endpoint is the one hub budget a box can spend without signing for it: the
        # hub admits whoever holds the id (see ``LLMEndpoint.resolve_api_key``).
        if not hub_logged_in and not endpoint.public:
            reason, code = "this box is not logged in to the hub", LLMSourceRefusal.HUB_SIGNED_OUT.value
        elif not endpoint.enabled:
            reason, code = f"endpoint {name} is disabled", LLMSourceRefusal.ENDPOINT_DISABLED.value
        elif typeid in BUDGETS_USED:  # the hub refused a turn on it: spent until the hub says otherwise
            reason, code = f"the budget of {name} is used up", LLMSourceRefusal.BUDGET_USED.value
        out.append(
            Candidate(
                endpoint,
                LLMSource(
                    endpoint_typeid=typeid,
                    name=name,
                    # The listing row's ``provider`` is the entity default for any allowance (a chain has no
                    # provider of its own); the binding the hub pushed names who actually pays.
                    detail=(
                        bound.provider if bound and typeid == bound_typeid and bound.provider else endpoint.provider
                    ),
                    rank=rank,
                    eligible=not reason,
                    auto=(not reason) and typeid == bound_typeid,
                    authority=LLMSourceAuthority.PRESUMED,
                    reason=reason,
                    reason_code=code,
                ),
            )
        )
    return out


async def _inventory(worker_type: str) -> tuple[list[Candidate], Any]:
    """Every endpoint that EXISTS for *worker_type*, with what we know about each, and the
    harness ``Capability`` it was read from.

    The capability comes back because the caller needs it for the preference overlay and it
    is the same row: fetching it twice per harness is four wasted round trips on a status
    the picker polls.

    No context, no ranking decisions beyond the static bands -- and no network calls: the
    endpoint listing is read from the memo (``cached_only``), because this runs in the spawn
    path. Secret NAMES are listed rather than read, so nothing here decrypts the store.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.capability import Capability
    from flow_sdk.builtin.llm_endpoint import LLMEndpoint
    from flow_sdk.core.status import (
        InstallState,
        harness_install,
        login_state,
        stored_keys,
    )
    from flow_sdk.instance_settings.llm_endpoint import (
        fetch_hub_llm_endpoints,
        get_hub_llm_endpoint,
    )

    spec = driver_api_auth_spec(worker_type)
    if spec is None:
        return [], None
    # Legacy ``Capability.model_map`` sizes/custom names move onto endpoint rows first (once per
    # process, idempotent), so the device row and key rows read below already carry them.
    from flow_sdk.builtin.agentic_process.cli_drivers.device_endpoints import migrate_capability_model_maps

    await migrate_capability_model_maps()

    cap = await Capability.get_by_kind(worker_capability_kind(worker_type))
    bound = get_hub_llm_endpoint()
    endpoints = await fetch_hub_llm_endpoints(cached_only=True)
    rows = await LLMEndpoint.key_endpoints()
    # Every status fact comes from the status layer, never re-derived here.
    install = harness_install(worker_type)
    keys = stored_keys()  # one walk of the secret listing, for both views
    stored = set(keys)
    hints = {provider: key["hint"] for provider, key in keys.items()}

    # A harness with no account of its own has no device rung to rank (``has_device_login``).
    candidates = (
        [
            _device_source(
                worker_type,
                install,
                login_state(install, spec.has_device_login, cap),
                await LLMEndpoint.find_device(worker_type),
            )
        ]
        if spec.has_device_login
        else []
    )
    candidates += _key_sources(spec, rows, stored, hints)
    candidates += _endpoint_sources(spec, endpoints, bound, _hub_has_token())
    if install not in (InstallState.INSTALLED, InstallState.BUILT_IN):
        # Nothing funds a harness that cannot run: a stored key or a hub budget would only be
        # spent by a CLI that is not on this machine. Every source stays LISTED (the picker
        # still shows what exists) but none is eligible, so no surface can report it funded.
        why = f"{worker_type} is not installed"
        candidates = [
            c
            if not c.source.eligible
            else Candidate(c.endpoint, c.source.ineligible(why, LLMSourceRefusal.NOT_INSTALLED))
            for c in candidates
        ]
    return candidates, cap


# ── overlay ──────────────────────────────────────────────────────────────────────


def _hub_has_token() -> bool:
    """Whether this process holds a hub token the hub has not refused -- what spending a hub
    budget takes, and all it takes.

    Every invoke carries the token and the hub authorizes it against the endpoint in the URL
    (role, models_allow, limits), so a stale or revoked one is answered there with a 401/403.
    NOT the hub socket's "who am I" (``core.status.hub_status``): that is the live-events
    channel, and gating funding on it refused every hub budget to any process that never opens
    one (an SDK script) and to a backend whose socket had restarted unverified. A key the hub
    already REJECTED stays refused. Imported per call so a monkeypatch on it applies.
    """
    from flow_sdk.cli.auth.hub_login import hub_auth_available, resolve_hub_api_key  # noqa: PLC0415
    from flow_sdk.core.status import HubLogin, hub_status  # noqa: PLC0415

    # ``hub_auth_available`` first: a login's user record (or the CI ``cloud_api_key``) is a plain
    # read, where the key itself decrypts the credential store -- and the picker asks this per
    # harness on every status poll. Only a key-only box (no user record) pays for the decrypt.
    has_token = hub_auth_available() or bool(resolve_hub_api_key())
    return has_token and hub_status().login is not HubLogin.REJECTED


def _hub_spendable() -> bool:
    """Whether this box can spend ANY hub endpoint: it can sign, or it is bound to a public one.

    What decides if a stored "use Flowpad" preference is live. A loginless box bound to a
    public endpoint chose Flowpad on purpose, and dropping that choice as "signed out" would
    fund it from whatever else happens to be on the machine.
    """
    from flow_sdk.instance_settings.llm_endpoint import public_binding  # noqa: PLC0415

    return _hub_has_token() or public_binding() is not None


async def resolve_constraint(scope: LLMScope) -> Constraint | None:
    """The endpoint this question is REQUIRED to answer with, and who required it.

    Process beats project. A scope with no project contributes nothing rather than
    failing closed -- ``project_id`` is legitimately empty for embedded and inline
    processes, and those must keep working.

    Takes an :class:`LLMScope`, not a process, so the two rungs above the user's preference
    are askable by something that HAS no process. The picker is exactly that, and while this
    read the fields off a process the picker skipped rungs 1 and 2 entirely -- so a project
    pin was invisible on the one screen whose job is to say what funds a spawn.
    """
    if scope.process_llm_endpoint_typeid:
        return Constraint(
            scope.process_llm_endpoint_typeid,
            LLMSourceOrigin.PROCESS,
            scope.process_llm_endpoint_public,
            dict(scope.process_llm_endpoint_tiers),
        )

    from flow_sdk.builtin.project import Project

    project = None
    if scope.project_id:
        project = await Project.get_by_id(scope.project_id)
    if project is None and scope.owner_typeid:
        # Same fallback the secret resolver uses -- see ``apply_worker_secret_env``.
        try:
            project = await Project.get_ancestor(scope.owner_typeid)
        except Exception:  # noqa: BLE001 -- no project is an ordinary state, not an error
            project = None
    typeid = str(getattr(project, "llm_endpoint_typeid", "") or "") if project is not None else ""
    if typeid:
        return Constraint(typeid, LLMSourceOrigin.PROJECT)
    return None


def _apply_constraint(
    candidates: list[Candidate],
    typeid: str,
    origin: LLMSourceOrigin,
    known_public: bool,
    known_tiers: dict | None,
    hub_logged_in: bool,
) -> list[Candidate]:
    """Render the constraint ONTO the list: the named endpoint stays, everything else
    comes back ineligible carrying the sentence that says why.

    This is what makes the list self-explaining -- the failure message and the picker's
    greyed rows are the same data, so they cannot disagree.

    The named row is matched by typeid whatever its KIND. A process pinned to a local
    ``api_key`` endpoint used to miss here (only hub rows matched), fall through to the
    hub stub below, and spawn against ``<hub>/llm_endpoint/<local id>/invoke`` -- a
    budget the hub has never heard of, answered with 403 ``target_not_found``.
    """
    scope = "this process" if origin is LLMSourceOrigin.PROCESS else "this project"
    why = f"{scope} requires endpoint {typeid}"
    out: list[Candidate] = []
    named = False
    for endpoint, source in candidates:
        if source.endpoint_typeid == typeid:
            named = True
            out.append(
                Candidate(endpoint, source.model_copy(update={"rank": -1, "auto": source.eligible, "origin": origin}))
            )
        else:
            out.append(Candidate(endpoint, source.ineligible(why, LLMSourceRefusal.PINNED_ELSEWHERE)))
    if not named:
        # Not in the inventory is not a refusal: the hub authorizes every invoke against
        # the endpoint in the URL, so a typeid we have not heard of can only earn a
        # 401/403 -- and a freshly shared endpoint must work before any cache knows it.
        # Eligibility still has to be judged here, not left to whoever materializes the
        # binding: a box that cannot sign for the endpoint cannot spend it, however
        # emphatically it was named.
        from flow_sdk.instance_settings.llm_endpoint import public_binding  # noqa: PLC0415

        # Public when the box holds a public binding to it, or the PIN itself says so
        # (``AgenticProcess.llm_endpoint_public`` -- one process spending a public budget).
        public = known_public or public_binding(typeid) is not None
        unusable = "" if hub_logged_in or public else "this box is not logged in to the hub"
        unusable_code = "" if not unusable else LLMSourceRefusal.HUB_SIGNED_OUT.value
        # The sizes the pin carries (a public budget's brief) are all a signed-out box can know of it.
        stub = _hub_stub(typeid, name=typeid, public=public, tiers=known_tiers)
        out.append(
            Candidate(
                stub,
                LLMSource(
                    endpoint_typeid=typeid,
                    name=typeid,
                    rank=-1,
                    eligible=not unusable,
                    auto=not unusable,
                    authority=LLMSourceAuthority.PRESUMED,
                    origin=origin,
                    reason=unusable,
                    reason_code=unusable_code,
                ),
            )
        )
    return out


def _preferred(cap) -> str:
    """The funding source the user explicitly asked for, or ``""``.

    Today that is the legacy ``auth_mode``/``api_provider`` pair, which names a PROVIDER
    rather than an endpoint. Collapsing it to a single preferred endpoint typeid is Phase 3
    and needs the picker to write the new field in the same change; reading a field nothing
    writes yet would be a dead branch under a docstring claiming otherwise.

    ``auth_mode == "device"`` is the FIELD DEFAULT and therefore indistinguishable from
    "never touched" -- so it is read as no preference, and the default order applies. Only an
    explicit ``api`` mode names a provider.

    A stated preference is a CONSTRAINT, not a hint: when the named source has no usable
    credential the spawn fails loudly rather than quietly spending something else. Silently
    substituting would spend a subscription or a budget the user did not choose -- and the
    fall-through it replaces (the vendor device-login picker) hangs the turn rather than
    failing it.

    Known limitation, unchanged: there is no way to say "device, explicitly", because
    ``device`` is the field's default. Expressing it needs a third state, which the Phase 3
    picker is the right place to introduce.
    """
    if cap is None or getattr(cap, "auth_mode", "device") != "api":
        return ""
    return str(getattr(cap, "api_provider", "") or "")


def _matches_preference(endpoint, source: LLMSource, preferred: str) -> bool:
    """Whether this candidate is the one the user asked for.

    ``"flowpad"`` is the legacy ``api_provider`` value meaning "the hub endpoint". It was
    never a provider; it stood in for a KIND, from when a stored key had no row and a hub
    budget had to be modelled as a provider whose key is the hub login. So it matches on
    kind, not on ``endpoint.provider``, which now holds the root's real provider
    (``openrouter``) and would never equal it. Any other value names a stored key's provider.
    """
    from flow_sdk.builtin.llm_endpoint import LLMEndpointKind  # noqa: PLC0415

    if preferred == LMApiProvider.FLOWPAD.value:
        return endpoint.kind == LLMEndpointKind.HUB
    return endpoint.kind == LLMEndpointKind.API_KEY and endpoint.provider == preferred


def _apply_preference(
    candidates: list[Candidate], cap, worker_type: str, scope: LLMScope = LLMScope()
) -> list[Candidate]:
    """Rung 3 -- the user's stated preference -- rendered ONTO the list, the same way
    ``_apply_constraint`` renders rungs 1 and 2.

    Pure, and separate from :func:`list_llm_candidates`, because the overlay answers "what
    funds a spawn" while the picker asks "what may the user choose". Those are different
    questions about one inventory, and the picker must not ask this one: filtering the list
    of choices BY the current choice is circular, and it is what left a box pinned to a
    vanished endpoint with no row it could click. See :func:`llm_picker_view`.

    **A Flowpad preference is not applied while this box is signed out of the hub.** A
    preference names which source to prefer; it cannot conjure one this box has no key to
    sign for. Applied anyway it did not select the hub budget -- there is no hub candidate
    at all when signed out -- it only made everything ELSE ineligible, so a machine with a
    working device login and a stored key had nothing to spawn with:

        claude has no usable LLM source:
          - claude device login: claude is set to use flowpad
          - openrouter key: claude is set to use flowpad

    Ignoring it drops the box through to the ranking underneath, which is exactly where a
    box with no stated preference already lands. Nothing about the order is redefined here
    and the preference is not cleared -- it is a stored choice that becomes live again the
    moment the box signs in, and rewriting it on a transient sign-out would silently
    discard a decision the user made.

    Nor is one that names a source the agent's enforced provider rules out: two rules that each
    refuse the other's source would leave nothing to spend, and the agent's is the one that holds.
    """
    preferred = _preferred(cap)
    if not preferred:
        return candidates
    if scope.agent_provider_enforced and not any(
        _matches_preference(*c, preferred) and payer_of(c.endpoint) == scope.agent_provider for c in candidates
    ):
        return candidates
    if preferred == LMApiProvider.FLOWPAD.value and not _hub_spendable():
        return candidates
    name = next((c.source.name for c in candidates if _matches_preference(*c, preferred)), preferred)
    why = f"{worker_type} is set to use {name}"
    return [
        Candidate(endpoint, source.model_copy(update={"rank": -1, "origin": LLMSourceOrigin.USER}))
        if _matches_preference(endpoint, source, preferred)
        else Candidate(endpoint, source.ineligible(why, LLMSourceRefusal.PINNED_ELSEWHERE))
        for endpoint, source in candidates
    ]


def payer_of(endpoint: "LLMEndpoint") -> str:
    """Whose models an endpoint runs on: a login's vendor, a key's provider, a budget's real payer (the binding the
    hub pushed names it; else the listing row, which carries the root's)."""
    from flow_sdk.builtin.llm_endpoint import LLMEndpointKind  # noqa: PLC0415
    from flow_sdk.instance_settings.llm_endpoint import get_hub_llm_endpoint  # noqa: PLC0415

    if endpoint.kind == LLMEndpointKind.DEVICE:
        spec = driver_api_auth_spec(endpoint.harness)
        return str((spec and spec.device_provider) or "")
    if endpoint.kind == LLMEndpointKind.HUB:
        bound = get_hub_llm_endpoint()
        if bound is not None and bound.provider and bound.endpoint_typeid == str(endpoint.typeid):
            return bound.provider
    return endpoint.provider


def _apply_agent_provider(candidates: list[Candidate], scope: LLMScope) -> list[Candidate]:
    """The provider the process's agent names, rendered onto the list like the rungs around it.

    Enforced, only its own sources may pay, whatever pinned or preferred another. Recommended, its sources go first
    when nobody asked for one: the person's own choice still wins.
    """
    if not scope.agent_provider:
        return candidates
    if scope.agent_provider_enforced:
        why = f"this agent runs only on {scope.agent_provider}"
        return [
            c
            if payer_of(c.endpoint) == scope.agent_provider
            else Candidate(c.endpoint, c.source.ineligible(why, LLMSourceRefusal.PINNED_ELSEWHERE))
            for c in candidates
        ]
    if any(c.source.origin is not LLMSourceOrigin.DEFAULT for c in candidates):
        return candidates
    return [
        Candidate(c.endpoint, c.source.model_copy(update={"rank": -1, "origin": LLMSourceOrigin.AGENT}))
        if c.source.eligible and payer_of(c.endpoint) == scope.agent_provider
        else c
        for c in candidates
    ]


def _overlay(
    candidates: list[Candidate],
    cap,
    worker_type: str,
    constraint: Constraint | None,
    scope: LLMScope = LLMScope(),
) -> list[Candidate]:
    """The ranked answer for an inventory that has ALREADY been read.

    Pure, and split out for one reason: ``_inventory`` is not memoized. It costs a capability
    read, a stored-key listing, a shadow-root scan and a sodot round-trip per harness, and
    ``PickerView`` promises "three answers from ONE inventory read". A picker that reached for
    the answer by calling ``list_llm_candidates`` read the whole thing a second time — four
    harnesses became eight inventories per status poll. The constraint is passed in for the
    same reason: it is not harness-dependent, so a batch resolves it once for all four.
    """
    if constraint is not None:
        ranked = _apply_constraint(candidates, *constraint, _hub_has_token())
    else:
        ranked = _apply_preference(candidates, cap, worker_type, scope)
    return sorted(_apply_agent_provider(ranked, scope), key=lambda c: c.source.rank)


async def list_llm_candidates(worker_type: str, scope: LLMScope = LLMScope()) -> list[Candidate]:
    """Every endpoint that could fund *worker_type*, ranked, each with its verdict — within
    *scope* when one is given, otherwise the box-wide view.

    The endpoint travels with the verdict so a caller never has to re-read a row to learn
    the provider, the key or the model slugs behind an answer this function already chose.

    **This is the one list source.** A spawn passes ``LLMScope.of_process(process)`` and the
    picker passes ``LLMScope.of_project(project_id)``; the rungs applied are the same either
    way, which is the whole reason the scope is a value rather than a process. Anything that
    answers "what funds this harness" and does not come through here is a second resolver.
    """
    candidates, cap = await _inventory(worker_type)
    if not candidates:
        return []
    return _overlay(candidates, cap, worker_type, await resolve_constraint(scope), scope)


# ── resolution ───────────────────────────────────────────────────────────────────


def pick_llm_candidate(candidates: list[Candidate]) -> Candidate | None:
    """The winner of a ranked list: *first eligible AND auto*, else *first eligible*.

    The second pass picks a usable source nobody marked automatic -- an unbound hub endpoint
    on a box with nothing else -- rather than refusing a spawn something could fund.

    One function, so the answer a spawn uses and the answer a picker displays cannot drift
    apart. That drift is precisely what made a stale ``login_state`` tell users their working
    harness was signed out.
    """
    for candidate in candidates:
        if candidate.source.eligible and candidate.source.auto:
            return candidate
    for candidate in candidates:
        if candidate.source.eligible:
            return candidate
    return None


async def resolve_box_llm_endpoint(worker_type: str, scope: LLMScope = LLMScope()) -> Candidate | None:
    """The box-wide answer, with the endpoint behind it — narrowed by *scope* when given."""
    return pick_llm_candidate(await list_llm_candidates(worker_type, scope))


class PickerView(NamedTuple):
    """What the LLM Sources screen renders for one harness.

    Three answers from ONE inventory read. Two calls would be the obvious spelling and the
    wrong one: ``_inventory`` costs a capability read, a key listing, a secret-store walk and
    a keychain round-trip per harness, on a status the picker polls.
    """

    #: Every source this harness HAS, each judged on its own credential alone -- no overlay.
    #: This is the list the user chooses FROM, so a row is ineligible here only when the row
    #: itself cannot be used (signed out, no key stored), never because something else was
    #: picked. That distinction is the whole point: ``ineligible`` carries no field saying
    #: WHICH of the two happened, and ``reason`` is documented render-verbatim, never
    #: branched on -- so a picker fed the overlay cannot tell "fix your login" from "you
    #: chose otherwise", and greys out the row that would undo the choice.
    offers: list[Candidate]
    #: The source that actually funds a spawn today -- the overlay's winner, unchanged.
    chosen: Candidate | None
    #: When nothing can fund the harness, the top-ranked refusal, verbatim. The screen has no
    #: other way to say WHY a box is stuck once the choices stop carrying the overlay's
    #: sentence, and "the list is the explanation" has to keep holding.
    blocked: str
    #: A stated preference that is NOT in force, and why -- empty when the preference (if any)
    #: is being honoured. Distinct from ``blocked``: nothing is stuck, something is funding the
    #: harness, and the screen would otherwise show a Flowpad preference silently having no
    #: effect. Saying it is the difference between "your setting is being ignored, here is
    #: why" and a box that appears to disobey its own configuration.
    note: str = ""
    blocked_code: str = ""  # ``blocked`` as an LLMSourceRefusal code, for the launch card


async def llm_picker_view(worker_type: str, scope: LLMScope = LLMScope()) -> PickerView:
    """The picker's three answers for *worker_type*, within *scope*.

    ``offers`` is deliberately NOT ``list_llm_candidates``: that applies the overlay, which is
    correct for a spawn and circular for a picker. See :func:`_apply_preference`.

    ``chosen`` and ``blocked`` DO go through it, so the winner this reports is the winner a
    spawn in the same scope gets — including a project pin, which the offer list cannot show
    because an offer is judged on its own credential alone.
    """
    return await picker_view_for(worker_type, await resolve_constraint(scope), scope)


async def picker_view_for(worker_type: str, constraint: Constraint | None, scope: LLMScope = LLMScope()) -> PickerView:
    """:func:`llm_picker_view` for a constraint that has already been resolved.

    The batch form. ``resolve_constraint`` is a project lookup and does not depend on the harness, so
    a caller answering for every harness at once resolves it once and hands it here rather
    than paying the same ``Project.get_by_id`` four times.
    """
    inventory, cap = await _inventory(worker_type)
    if not inventory:
        return PickerView([], None, "")
    overlaid = _overlay(inventory, cap, worker_type, constraint, scope)
    chosen = pick_llm_candidate(overlaid)
    code, named = ("", None) if chosen else _blocked(overlaid, worker_type)
    return PickerView(
        offers=sorted(inventory, key=lambda c: c.source.rank),
        chosen=chosen,
        blocked=named.reason if named else "",
        note=_ignored_preference_note(worker_type, cap, constraint),
        blocked_code=code,
    )


def _blocked(overlaid: list[Candidate], worker_type: str) -> tuple[str, LLMSource | None]:
    """Why nothing funds the harness: the code that names the fix, and the source to name with it
    (the one carrying that code, so the sentence and the code agree; else the top refusal)."""
    top = next((c.source for c in overlaid if c.source.reason), None)
    code = _blocked_code(top, overlaid, worker_type)
    return code, next((c.source for c in overlaid if c.source.reason_code == code), top)


def _blocked_code(top: LLMSource | None, overlaid: list[Candidate], worker_type: str) -> str:
    # The top refusal — but a rejected key or a spent budget wins, and signed in with no budget list yet is budget_not_ready.
    code, spec = (top.reason_code if top else ""), driver_api_auth_spec(worker_type)
    if code in ("not_installed", "cli_crashed", "pinned_elsewhere"):
        return code
    codes = {c.source.reason_code for c in overlaid}
    if won := next((w for w in WINNING_REFUSALS if w in codes), None):
        return won
    return "budget_not_ready" if spec and spec.hub_endpoint_binding and _hub_budget_pending() else code


def _hub_budget_pending() -> bool:  # signed in to the hub, endpoint list never fetched this run
    from flow_sdk.instance_settings.llm_endpoint import _list_cache, get_instance_settings  # noqa: PLC0415

    return _hub_has_token() and get_instance_settings().instance_name not in _list_cache


def _ignored_preference_note(worker_type: str, cap, constraint) -> str:
    """The sentence for a Flowpad preference this box cannot act on.

    ``_apply_preference`` drops such a preference so the ranking underneath still funds the
    harness. That rescue is silent by construction, and silence is its own bug here: the
    screen shows "use Flowpad" selected while something else plainly does the spending, and
    a reader has no way to connect the two. This is the connection.

    Says nothing when a constraint is in force -- a process or project pin already outranks
    the preference, so reporting the preference as "ignored" would blame the wrong rung.
    """
    if constraint is not None or _preferred(cap) != LMApiProvider.FLOWPAD.value or _hub_spendable():
        return ""
    return (
        f"{worker_type} is set to use Flowpad, but this box is signed out of Flowpad — "
        f"falling back to its other sources until you sign in."
    )


def _worker_type_of(process) -> str:
    return getattr(getattr(process, "driver", None), "name", None) or getattr(process, "worker_type", "")


async def resolve_llm_endpoint(process) -> Candidate:
    """The endpoint that funds this spawn, and the verdict that chose it.

    What a spawn actually wants: the key, the provider and the model slugs all hang off the
    row, so handing back only the verdict would make the caller look the row up again — and
    a second lookup is a second chance to disagree with the answer.
    """
    worker_type = _worker_type_of(process)
    await check_unchecked_login(worker_type)
    if BUDGETS_USED:  # a spawn is an action: ask the hub whether a spent budget has money again
        from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import (  # noqa: PLC0415
            recheck_budgets_used,
        )

        await recheck_budgets_used()
    candidates = await list_llm_candidates(worker_type, LLMScope.of_process(process))
    chosen = pick_llm_candidate(candidates)
    if chosen is None:
        _announce_no_token_source(process, worker_type, candidates)
        raise LLMSourceError(worker_type, [c.source for c in candidates])
    return chosen


def _announce_no_token_source(process, worker_type: str, candidates: list[Candidate]) -> None:
    """``agent.no_token_source``, with the picker's own blocked code and the source it names."""
    from flow_sdk.builtin.agentic_process.agent_on_tag import emit_no_token_source  # noqa: PLC0415

    code, named = _blocked(candidates, worker_type)
    emit_no_token_source(
        str(getattr(process, "id", "") or ""), worker_type, code, named.endpoint_typeid if named else ""
    )


async def note_budget_used(process) -> None:
    """The hub refused this process's turn because its budget is spent. Remember it on the endpoint
    that was funding the process — the hop that ran out may be a pool further up its chain — and
    announce ``agent.no_token_source`` when no other source can take over."""
    worker_type = _worker_type_of(process)
    scope = LLMScope.of_process(process)
    chosen = pick_llm_candidate(await list_llm_candidates(worker_type, scope))
    from flow_sdk.builtin.llm_endpoint import LLMEndpointKind  # noqa: PLC0415

    if chosen is None or chosen.endpoint.kind != LLMEndpointKind.HUB:
        return  # not a hub budget's refusal: nothing here to mark

    BUDGETS_USED.add(chosen.source.endpoint_typeid)
    candidates = await list_llm_candidates(worker_type, scope)
    if pick_llm_candidate(candidates) is None:
        _announce_no_token_source(process, worker_type, candidates)


async def check_unchecked_login(worker_type: str) -> None:
    """Probe an installed harness whose login nobody has checked, before a spawn resolves.

    Funding never presumes a login works, so an unchecked one is ineligible; the boot sweep
    normally checks every installed CLI, and this covers the window before it (or a probe it
    could not complete). A spawn is an action, so probing here is allowed -- a status READ
    never probes.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (  # noqa: PLC0415
        worker_capability_kind,
    )
    from flow_sdk.builtin.capability import Capability  # noqa: PLC0415
    from flow_sdk.core.status import LoginState, harness_install, login_state  # noqa: PLC0415

    spec = driver_api_auth_spec(worker_type)
    if spec is None or not spec.has_device_login:
        return
    cap = await Capability.get_by_kind(worker_capability_kind(worker_type))
    if cap is None or login_state(harness_install(worker_type), True, cap) is not LoginState.NOT_CHECKED:
        return
    await cap.refresh_login_state()

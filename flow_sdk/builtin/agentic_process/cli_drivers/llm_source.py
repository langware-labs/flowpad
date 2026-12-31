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

The ladder, most specific first -- it names the ONE source that may pay::

    1. process.llm_endpoint_typeid    this process was told to spend it
    2. project.llm_endpoint_typeid    the project enforces it
    3. SOURCE_CHOICES                 what a person picked for this project, until restart
    4. Capability.auth_mode/provider  what this machine was set up to spend
    5. the hub's binding              on a machine the hub runs, or a public budget
    6. the default                    the first kind this harness has (``llm_source_order``):
                                      its own login, for every harness that has one

**A source is never switched without consent.** Whatever the ladder names is the only source a
spawn may spend. When it stops working -- a login expired, a budget ran out, a key was refused --
nothing takes its place: the spawn is refused with that source's own reason, ``agent.no_token_source``
is announced, and a person picks (rung 3). Every other source stays listed, ruled out as
``not_chosen``. Falling through to "the next one that works" is what once moved running sessions onto
a hub budget nobody had picked, and spent it.

``Capability.login_state`` is resolved by the startup sweep (``discovery._resolve_login_states``) and,
for a login nobody has checked, by the spawn itself (``check_unchecked_login``). An unchecked login is
never presumed to work.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, NamedTuple

from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import driver_api_auth_spec
from flow_sdk.builtin.agentic_process.launch_health import CLI_CRASHES, WINNING_REFUSALS
from flow_sdk.cli.auth.lm_api_keys import KEY_REJECTIONS
from flow_sdk.core.capabilities.models import now_iso
from flow_sdk.flowpad_types.enums.lm_provider_enums import LMApiProvider
from flow_sdk.instance_settings.llm_endpoint import BUDGETS_USED, SOURCE_CHOICES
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
    (``preferences.llm_source_order``). Only the default (nobody asked) reads it -- anything
    more specific on the ladder still wins."""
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


async def _project_of(scope: LLMScope):
    """The project a scope is about: the one it names, else its owner's nearest ancestor project
    (the same fallback the secret resolver uses -- see ``apply_worker_secret_env``)."""
    from flow_sdk.builtin.project import Project  # noqa: PLC0415

    project = await Project.get_by_id(scope.project_id) if scope.project_id else None
    if project is None and scope.owner_typeid:
        try:
            project = await Project.get_ancestor(scope.owner_typeid)
        except Exception:  # noqa: BLE001 -- no project is an ordinary state, not an error
            project = None
    return project


async def scope_of_process(process) -> LLMScope:
    """``LLMScope.of_process``, naming its project even when only an ancestor does -- so a choice made
    for the project covers an embedded process too."""
    scope = LLMScope.of_process(process)
    if scope.project_id:
        return scope
    project = await _project_of(scope)
    return scope if project is None else scope.model_copy(update={"project_id": str(project.id)})


async def scope_of_owner(typeid: str) -> LLMScope:
    """The scope of work that has no process of its own: its owner's project, when it has one."""
    scope = LLMScope(owner_typeid=typeid)
    project = await _project_of(scope) if typeid else None
    return scope if project is None else scope.model_copy(update={"project_id": str(project.id)})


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

    project = await _project_of(scope)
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
    if origin is LLMSourceOrigin.USER:
        why, code = "another source was picked for this project", LLMSourceRefusal.NOT_CHOSEN
    else:
        scope = "this process" if origin is LLMSourceOrigin.PROCESS else "this project"
        why, code = f"{scope} requires endpoint {typeid}", LLMSourceRefusal.PINNED_ELSEWHERE
    out: list[Candidate] = []
    named = False
    for endpoint, source in candidates:
        if source.endpoint_typeid == typeid:
            named = True
            out.append(
                Candidate(endpoint, source.model_copy(update={"rank": -1, "auto": source.eligible, "origin": origin}))
            )
        else:
            out.append(Candidate(endpoint, source.ineligible(why, code)))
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
    """The provider this machine was SET UP to spend (``flow llm user use``, first-run setup), or ``""``.

    ``auth_mode == "device"`` is the field default, so it is read as "nothing was set up" and the default
    applies -- which is the login anyway. A person's pick in the app is not here: it is
    ``SOURCE_CHOICES``, which can name the login explicitly and ends with the restart.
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


def _only(candidates: list[Candidate], named: Candidate | None, why: str, origin: LLMSourceOrigin,
          code: LLMSourceRefusal = LLMSourceRefusal.NOT_CHOSEN) -> list[Candidate]:
    """The list with ``named`` as the only source that may pay. Every other USABLE source is ruled out
    with ``why``; one that could not pay anyway keeps its own reason, which is the one worth reading."""
    out = []
    for c in candidates:
        if c is named:
            update = {"rank": -1, "auto": c.source.eligible, "origin": origin}
            out.append(Candidate(c.endpoint, c.source.model_copy(update=update)))
        else:
            out.append(Candidate(c.endpoint, c.source.ineligible(why, code)) if c.source.eligible else c)
    return out


def _apply_preference(
    candidates: list[Candidate], cap, worker_type: str, scope: LLMScope = LLMScope()
) -> list[Candidate] | None:
    """Rung 4 -- what this machine was set up to spend -- rendered ONTO the list; None when nothing was.

    A setup is a constraint: when its source cannot pay, the spawn is refused and says so. That holds for
    a Flowpad setup on a box signed out of the hub too -- spending the login or a stored key instead
    would be a switch nobody agreed to.

    The picker's OFFERS do not come through here (:func:`llm_picker_view`): filtering the list of choices
    by the current choice is circular, and it once left a box with no row it could click.

    Not applied when it names a source the agent's enforced provider rules out: two rules that each
    refuse the other's source would leave nothing to spend, and the agent's is the one that holds.
    """
    preferred = _preferred(cap)
    if not preferred:
        return None
    matching = [c for c in candidates if _matches_preference(*c, preferred)]
    if scope.agent_provider_enforced and not any(payer_of(c.endpoint) == scope.agent_provider for c in matching):
        return None
    # "Flowpad" can match several budgets: the bound one is the one it was set up with.
    named = next((c for c in matching if _is_bound(c)), None) or next(iter(matching), None)
    if preferred == LMApiProvider.FLOWPAD.value and not _hub_spendable():
        why, code = f"{worker_type} is set to use Flowpad, but this box is signed out of Flowpad", LLMSourceRefusal.HUB_SIGNED_OUT
    else:
        why, code = f"{worker_type} is set to use {named.source.name if named else preferred}", LLMSourceRefusal.PINNED_ELSEWHERE
    return _only(candidates, named, why, LLMSourceOrigin.USER, code)


def _is_bound(candidate: Candidate) -> bool:
    from flow_sdk.instance_settings.llm_endpoint import get_hub_llm_endpoint  # noqa: PLC0415

    bound = get_hub_llm_endpoint()
    return bound is not None and candidate.source.endpoint_typeid == bound.endpoint_typeid


def _budget_is_given(cap) -> bool:
    """Whether the bound budget needs nobody's consent: the hub runs this machine and gave it the budget,
    or it is a PUBLIC one, which a box is only ever bound to on purpose. Not once the harness's own login
    was refused mid-turn: that person was on their login, and is asked."""
    from flow_sdk.instance_settings.llm_endpoint import public_binding  # noqa: PLC0415
    from flow_sdk.instance_settings.runtime import get_assigned_runtime  # noqa: PLC0415

    if getattr(cap, "login_denied", None):
        return False
    return get_assigned_runtime() is not None or public_binding() is not None


#: What a source that is only a SLOT is refused with: nothing is configured there, so the harness does not have it.
_ABSENT = (LLMSourceRefusal.NO_KEY, LLMSourceRefusal.UNSUPPORTED_PROVIDER, LLMSourceRefusal.NO_LOGIN)


def _default_source(candidates: list[Candidate], cap, scope: LLMScope) -> tuple[Candidate | None, LLMSourceOrigin]:
    """Rungs 5 and 6: the source a harness runs on when nobody picked one.

    The FIRST one it has, working or not -- its login when it has one. A refused first source stays the
    answer (and the refusal), because taking the next would be the silent switch.
    """
    from flow_sdk.builtin.llm_endpoint import LLMEndpointKind  # noqa: PLC0415

    has = [
        c
        for c in candidates
        if c.source.reason_code not in _ABSENT
        and (c.endpoint.kind != LLMEndpointKind.HUB or _is_bound(c))  # an unbound budget is only an offer
    ]
    has.sort(key=lambda c: c.source.rank)
    if scope.agent_provider:
        own = [c for c in has if payer_of(c.endpoint) == scope.agent_provider]
        if own or scope.agent_provider_enforced:
            return next(iter(own), None), LLMSourceOrigin.AGENT
    first = next(iter(has), None)
    if first is not None and first.endpoint.kind == LLMEndpointKind.DEVICE and not first.source.eligible:
        given = next((c for c in has if _is_bound(c)), None) if _budget_is_given(cap) else None
        return given or first, LLMSourceOrigin.DEFAULT
    return first, LLMSourceOrigin.DEFAULT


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
    """An agent that ENFORCES its provider runs only on that provider's sources, whatever else was pinned
    or picked. (One that only recommends it names the default -- :func:`_default_source`.)"""
    if not scope.agent_provider or not scope.agent_provider_enforced:
        return candidates
    why = f"this agent runs only on {scope.agent_provider}"
    return [
        c
        if payer_of(c.endpoint) == scope.agent_provider
        else Candidate(c.endpoint, c.source.ineligible(why, LLMSourceRefusal.PINNED_ELSEWHERE))
        for c in candidates
    ]


def choice_key(project_id: str, worker_type: str) -> tuple[str, str]:
    """The ``SOURCE_CHOICES`` key: by capability kind, the one spelling every caller agrees on."""
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (  # noqa: PLC0415
        worker_capability_kind,
    )

    return project_id, worker_capability_kind(worker_type)


def is_choice(worker_type: str, project_id: str, typeid: str) -> bool:
    """Whether ``typeid`` is what a person picked for this harness in this project since Flowpad started."""
    return bool(typeid) and SOURCE_CHOICES.get(choice_key(project_id, worker_type)) == typeid


def _choice(candidates: list[Candidate], worker_type: str, scope: LLMScope) -> str:
    """Rung 3: the source a person picked for this harness in this project, until Flowpad restarts. Skipped
    where it cannot apply: an agent that enforces another provider, or a login asked to answer an API call."""
    from flow_sdk.builtin.llm_endpoint import LLMEndpoint  # noqa: PLC0415

    typeid = SOURCE_CHOICES.get(choice_key(scope.project_id, worker_type), "")
    named = next((c for c in candidates if c.source.endpoint_typeid == typeid), None)
    if named is None and typeid == str(LLMEndpoint.device_projection(worker_type).typeid):
        return ""
    if scope.agent_provider_enforced and (named is None or payer_of(named.endpoint) != scope.agent_provider):
        return ""
    return typeid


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
    elif picked := _choice(candidates, worker_type, scope):
        ranked = _apply_constraint(candidates, picked, LLMSourceOrigin.USER, False, None, _hub_has_token())
    else:
        ranked = _apply_preference(candidates, cap, worker_type, scope)
        if ranked is None:
            named, origin = _default_source(candidates, cap, scope)
            ranked = _only(candidates, named, f"nobody picked this source for {worker_type}", origin)
    return sorted(_apply_agent_provider(ranked, scope), key=lambda c: c.source.rank)


async def list_llm_candidates(
    worker_type: str, scope: LLMScope = LLMScope(), usable: Callable[[Candidate], bool] | None = None
) -> list[Candidate]:
    """Every endpoint that could fund *worker_type*, ranked, each with its verdict — within
    *scope* when one is given, otherwise the box-wide view.

    The endpoint travels with the verdict so a caller never has to re-read a row to learn
    the provider, the key or the model slugs behind an answer this function already chose.

    **This is the one list source.** A spawn passes ``LLMScope.of_process(process)`` and the
    picker passes ``LLMScope.of_project(project_id)``; the rungs applied are the same either
    way, which is the whole reason the scope is a value rather than a process. Anything that
    answers "what funds this harness" and does not come through here is a second resolver.

    *usable* narrows the inventory BEFORE the ladder is applied: a model call through an API cannot use
    a vendor login, so its default is the first source that can answer one.
    """
    candidates, cap = await _inventory(worker_type)
    if usable is not None:
        candidates = [c for c in candidates if usable(c)]
    if not candidates:
        return []
    return _overlay(candidates, cap, worker_type, await resolve_constraint(scope), scope)


# ── resolution ───────────────────────────────────────────────────────────────────


def pick_llm_candidate(candidates: list[Candidate]) -> Candidate | None:
    """The source that pays: the one the ladder named, when it can. Never the next one that could.

    One function, so the answer a spawn uses and the answer a picker displays cannot drift apart.
    """
    return next((c for c in candidates if c.source.eligible and c.source.auto), None)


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
        blocked_code=code,
    )


def _blocked(overlaid: list[Candidate], worker_type: str) -> tuple[str, LLMSource | None]:
    """Why nothing funds the harness: the code that names the fix, and the source it is about -- the one
    the ladder named (rank -1), so an unrelated spent budget never hides "signed out"."""
    named = next((c.source for c in overlaid if c.source.rank < 0 and c.source.reason), None)
    top = named or next((c.source for c in overlaid if c.source.reason), None)
    code, spec = (top.reason_code if top else ""), driver_api_auth_spec(worker_type)
    waits_for_budgets = named is None or named.origin is not LLMSourceOrigin.DEFAULT
    if (
        waits_for_budgets
        and code not in ("not_installed", "cli_crashed", "pinned_elsewhere", *WINNING_REFUSALS)
        and spec
        and spec.hub_endpoint_binding
        and _hub_budget_pending()
    ):
        return "budget_not_ready", top  # signed in to the hub, its budget list not read yet
    return code, top


def _hub_budget_pending() -> bool:  # signed in to the hub, endpoint list never fetched this run
    from flow_sdk.instance_settings.llm_endpoint import _list_cache, get_instance_settings  # noqa: PLC0415

    return _hub_has_token() and get_instance_settings().instance_name not in _list_cache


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
    scope = await scope_of_process(process)
    candidates = await list_llm_candidates(worker_type, scope)
    chosen = pick_llm_candidate(candidates)
    if chosen is None:
        _announce_no_token_source(process, worker_type, candidates, scope)
        raise LLMSourceError(worker_type, [c.source for c in candidates])
    return chosen


def _announce_no_token_source(process, worker_type: str, candidates: list[Candidate], scope: LLMScope) -> None:
    """``agent.no_token_source``, with the picker's own blocked code and the source it names."""
    from flow_sdk.builtin.agentic_process.agent_on_tag import emit_no_token_source  # noqa: PLC0415

    code, named = _blocked(candidates, worker_type)
    emit_no_token_source(
        str(getattr(process, "id", "") or ""),
        worker_type,
        code,
        named.endpoint_typeid if named else "",
        scope.project_id,
    )


def ran_on(process, candidates: list[Candidate]) -> Candidate | None:
    """The source this process's worker was started on -- which a pick made since may no longer name."""
    typeid = getattr(process, "resolved_llm_endpoint_typeid", None)
    started = next((c for c in candidates if typeid and c.source.endpoint_typeid == typeid), None)
    return started or pick_llm_candidate(candidates)


async def source_notice(process, candidate: Candidate) -> dict | None:
    """The ``SourceNoticeSpec`` of a launch on ``candidate``; None when the session already runs on it. Kept
    apart from ``resolved_llm_endpoint_typeid``, which a refused launch empties: the last source that really
    paid is what "now using" is measured against."""
    from flow_sdk.schema.data_spec.llm_source_spec import SourceNoticeSpec  # noqa: PLC0415

    typeid = candidate.source.endpoint_typeid
    last = getattr(process, "source_notice", None) or {}
    if last.get("endpoint_typeid") == typeid:
        return None
    return SourceNoticeSpec(
        at=now_iso(),
        endpoint_typeid=typeid,
        name=candidate.source.name,
        kind=str(candidate.endpoint.kind),
        provider=str(candidate.endpoint.provider or ""),
        previous=last.get("endpoint_typeid", ""),
        until_restart=is_choice(_worker_type_of(process), (await scope_of_process(process)).project_id, typeid),
    ).model_dump(mode="json")


async def source_changed(process) -> bool:
    """Whether a worker started now would run on another source than the live one does."""
    typeid = getattr(process, "resolved_llm_endpoint_typeid", None)
    if not typeid:
        return False
    chosen = pick_llm_candidate(await list_llm_candidates(_worker_type_of(process), await scope_of_process(process)))
    return chosen is not None and chosen.source.endpoint_typeid != typeid


async def note_source_refused(process) -> None:
    """The source this process's turn ran on stopped paying: announce it, unless a pick made since
    already pays for the next turn."""
    worker_type = _worker_type_of(process)
    scope = await scope_of_process(process)
    candidates = await list_llm_candidates(worker_type, scope)
    if pick_llm_candidate(candidates) is None:
        _announce_no_token_source(process, worker_type, candidates, scope)


async def note_signed_out(process, message: str) -> None:
    """The harness itself said, mid-turn, that its login no longer works. Recorded on its ``Capability``
    whatever window is open -- a session nobody is watching must stop its login from paying too."""
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (  # noqa: PLC0415
        worker_capability_kind,
    )
    from flow_sdk.builtin.capability import Capability  # noqa: PLC0415
    from flow_sdk.builtin.llm_endpoint import LLMEndpointKind  # noqa: PLC0415

    worker_type = _worker_type_of(process)
    source = ran_on(process, await list_llm_candidates(worker_type, await scope_of_process(process)))
    if source is None or source.endpoint.kind != LLMEndpointKind.DEVICE:
        return
    cap = await Capability.get_by_kind(worker_capability_kind(worker_type))
    if cap is not None and await cap.record_signed_out(message):
        await note_source_refused(process)


async def note_plan_limit(process) -> None:
    """The vendor's own plan is used up until it resets. The login still works, so nothing is marked: the
    person is told, and may pick another source meanwhile."""
    from flow_sdk.builtin.agentic_process.agent_on_tag import emit_no_token_source  # noqa: PLC0415
    from flow_sdk.builtin.llm_endpoint import LLMEndpointKind  # noqa: PLC0415

    worker_type = _worker_type_of(process)
    scope = await scope_of_process(process)
    chosen = ran_on(process, await list_llm_candidates(worker_type, scope))
    if chosen is not None and chosen.endpoint.kind == LLMEndpointKind.DEVICE:
        emit_no_token_source(
            str(process.id), worker_type, LLMSourceRefusal.PLAN_LIMIT.value, chosen.source.endpoint_typeid, scope.project_id
        )


async def note_budget_used(process) -> None:
    """The hub refused this process's turn because its budget is spent. Remember it on the endpoint
    that was funding the process — the hop that ran out may be a pool further up its chain — and
    announce ``agent.no_token_source``: nothing takes over from it by itself."""
    worker_type = _worker_type_of(process)
    chosen = ran_on(process, await list_llm_candidates(worker_type, await scope_of_process(process)))
    from flow_sdk.builtin.llm_endpoint import LLMEndpointKind  # noqa: PLC0415

    if chosen is None or chosen.endpoint.kind != LLMEndpointKind.HUB:
        return  # not a hub budget's refusal: nothing here to mark

    BUDGETS_USED.add(chosen.source.endpoint_typeid)
    await note_source_refused(process)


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

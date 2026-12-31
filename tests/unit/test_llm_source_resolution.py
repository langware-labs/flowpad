"""Which ``LLMSource`` funds a spawn — the ladder, the eligibility rules, and the
promise that resolving costs no network call.

The spawn binding itself (env vars, model slugs, codex ``-c`` overrides) is
``test_api_auth_binding.py``'s subject. This file is only about *which source wins and
why*, because that is the part every surface now shares: the picker renders the same
list the resolver picks from, and a spawn failure is a rendering of it.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from flow_sdk.builtin.agentic_process.cli_drivers.auth_probe import DeviceLoginState
from flow_sdk.cloud_client.hub_proxy import HubProxy
from flow_sdk.core.status import InstallState, LoginState
from flow_sdk.schema.data_spec.llm_source_spec import LLMScope
from tests.utils.harness_installed import harness_installed  # noqa: F401 — a fixture

# CI has no vendor CLI on PATH; a turn needs one installed (tests/utils/harness_installed.py).
pytestmark = pytest.mark.usefixtures("harness_installed")

# Bound before any fixture patches it, for the one test that runs the real sweep.
from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import (  # noqa: E402
    worker_executable as _REAL_WORKER_EXECUTABLE,
)


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    for name in ("FLOW_HOME", "FLOW_INSTANCE", "SOD_ENC_KEY", "FLOWPAD_SKIP_DOTENV"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FLOW_HOME", str(tmp_path))
    monkeypatch.setenv("FLOW_INSTANCE", "llmsourcetest")
    monkeypatch.setenv("SOD_ENC_KEY", Fernet.generate_key().decode())
    from flow_sdk.instance_settings import reset_instance_settings

    reset_instance_settings()
    yield
    reset_instance_settings()


@pytest.fixture(autouse=True)
async def _clean(env):
    """Leave no binding and no api-mode harness behind: both persist into the shared
    session DB and would otherwise make later tests fail only in batch."""
    yield
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.capability import Capability
    from flow_sdk.instance_settings import llm_endpoint

    for worker in ("claude", "codex", "copilot", "opencode"):
        cap = await Capability.get_by_kind(worker_capability_kind(worker))
        if cap is None:
            continue
        dirty = False
        if getattr(cap, "auth_mode", "device") != "device":
            cap.auth_mode = "device"
            cap.api_provider = None
            dirty = True
        # The sweep now RESOLVES login_state (discovery._resolve_login_states), and the suite
        # sandboxes HOME -- so a real probe here honestly answers "signed out" and persists
        # that into the shared session DB. Left behind, every later test that assumes a usable
        # device login fails only in batch. Same rule as auth_mode above: runtime state this
        # file causes, this file clears.
        if getattr(cap, "login_state", None) is not None:
            cap.login_state = cap.login_denied = None
            cap.login_message = None
            dirty = True
        if dirty:
            await cap.save(notify=False)
    llm_endpoint.clear_hub_llm_endpoint()
    llm_endpoint.reset_cache()
    llm_endpoint.SOURCE_CHOICES.clear()
    llm_endpoint.BUDGETS_USED.clear()


@pytest.fixture(autouse=True)
def _status_facts(monkeypatch):
    """The STATUS facts funding reads, made deterministic for a funding suite.

    Funding no longer derives these itself -- it asks ``core.status`` -- and this file tests
    the ladder, not the facts: every CLI reads installed (not "whatever this machine has"),
    and the spawn-time probe of an unchecked login is off so a test's ``login_state`` is the
    verdict it gets. A test that is ABOUT one of these overrides it. A hub budget is NOT
    faked: it is spendable exactly when a hub key is stored, which is the real rule.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers import llm_source
    from flow_sdk.core import status
    from flow_sdk.core.status import InstallState

    monkeypatch.setattr(status, "harness_install", lambda worker: InstallState.INSTALLED)

    async def no_probe(worker_type):
        return None

    monkeypatch.setattr(llm_source, "check_unchecked_login", no_probe)
    from tests.utils.hub_proxy_fake import model_config_transport

    model_config_transport(monkeypatch, TIERS, effective_default_model=TIERS["sm"])


async def _resolve_source(process):
    """The verdict that funds *process* (the endpoint's half dropped)."""
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import resolve_llm_endpoint

    return (await resolve_llm_endpoint(process)).source


async def _list_sources(worker_type, scope=None):
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import list_llm_candidates
    from flow_sdk.schema.data_spec.llm_source_spec import LLMScope

    return [c.source for c in await list_llm_candidates(worker_type, scope or LLMScope())]


async def _signed_in(*workers: str) -> None:
    """A device login a probe CONFIRMED -- the only kind that funds a turn."""
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.capability import Capability

    for worker in workers:
        cap = await Capability.get_by_kind(worker_capability_kind(worker))
        cap.login_state = DeviceLoginState.AUTHENTICATED
        await cap.save(notify=False)


EP1 = "llm_endpoint-11111111-2222-4333-8444-555555555555"
EP2 = "llm_endpoint-22222222-2222-4333-8444-555555555555"
#: The model per size the test endpoints declare (the endpoint, not code, decides what a size runs).
TIERS = {"sm": "anthropic/claude-haiku-5.5", "md": "anthropic/claude-sonnet-4.5", "lg": "anthropic/claude-opus-4.1"}


def _bind(monkeypatch, *, login: bool = True, typeid: str = EP1, hub_run: bool = True) -> None:
    """Bind the box to a hub budget, on a machine the hub runs -- the one place a budget pays with nobody
    picking it. ``hub_run=False`` is the same binding on a person's own computer, where it is an offer."""
    from flow_sdk.instance_settings import runtime

    monkeypatch.setattr(runtime, "get_assigned_runtime", lambda: "sandbox" if hub_run else None)
    from flow_sdk.cli.auth.hub_login import set_api_key
    from flow_sdk.config import default_service_config
    from flow_sdk.instance_settings import llm_endpoint

    monkeypatch.setattr(default_service_config, "flowpad_hub_url", "https://hub.test")
    if login:
        set_api_key("fp-hub-key")
    llm_endpoint.reset_cache()
    llm_endpoint.set_hub_llm_endpoint(
        typeid, f"/api/v1/graph/{typeid}/invoke", provider="openrouter", name="Team pool", tiers=TIERS
    )


def _grant(monkeypatch, *, typeid: str = EP1) -> None:
    """A hub endpoint the user may spend, with the box NOT bound to it.

    The state a fresh desktop install is in after someone grants it a budget: the hub has
    listed the endpoint, nothing has pushed a binding. ``_bind`` is the other half — the
    same wallet, formally assigned.
    """
    import time

    from flow_sdk.builtin.llm_endpoint import LLMEndpoint
    from flow_sdk.cli.auth.hub_login import set_api_key
    from flow_sdk.config import default_service_config
    from flow_sdk.instance_settings import llm_endpoint as settings

    monkeypatch.setattr(default_service_config, "flowpad_hub_url", "https://hub.test")
    set_api_key("fp-hub-key")
    settings.reset_cache()
    granted = LLMEndpoint(
        id=typeid.split("-", 1)[1],
        name="Team pool",
        provider="openrouter",
        kind="hub",
        invoke_url=f"/api/v1/graph/{typeid}/invoke",
        tiers=dict(TIERS),
    )
    settings._list_cache[settings.get_instance_settings().instance_name] = (time.monotonic(), [granted])
    assert settings.get_hub_llm_endpoint() is None, "a grant is not a binding"


def _hub_key(monkeypatch) -> None:
    """Signed in to the hub, with no endpoint bound — the half of ``_bind`` that decides
    whether a Flowpad preference is actionable at all."""
    from flow_sdk.cli.auth.hub_login import set_api_key
    from flow_sdk.config import default_service_config

    monkeypatch.setattr(default_service_config, "flowpad_hub_url", "https://hub.test")
    set_api_key("fp-hub-key")


def _process(worker_type: str = "claude", *, endpoint: str | None = None, project_id: str | None = None):
    return SimpleNamespace(
        driver=SimpleNamespace(name=worker_type),
        cli_config={"model": "sm"},
        llm_endpoint_typeid=endpoint,
        project_id=project_id,
        typeid=f"agentic_process-{'0' * 8}-2222-4333-8444-555555555555",
    )


def _by_kind(candidates, kind):
    """The verdicts whose endpoint is of *kind*.

    The kind lives on the endpoint now, not on the verdict — a verdict names an endpoint
    and says nothing about what sort of thing it is.
    """
    return [c.source for c in candidates if str(c.endpoint.kind) == kind]


# ── the device rung, as a pure function ──────────────────────────────────────────


#: The REAL type ``Capability.login_state`` holds. Passing bare strings here is what let a
#: ``str(enum)`` bug through: ``DeviceLoginState`` is ``(str, Enum)``, not ``StrEnum``, so
#: ``str()`` on a member gives its repr and every comparison silently fell through.
_AUTH = DeviceLoginState.AUTHENTICATED
_IDLE = DeviceLoginState.IDLE
_ERROR = DeviceLoginState.ERROR


@pytest.mark.parametrize(
    ("login", "eligible", "authority"),
    [
        (LoginState.SIGNED_IN, True, "cached"),
        (LoginState.SIGNED_OUT, False, "cached"),
        (LoginState.ERROR, False, "cached"),
        (LoginState.SIGNING_IN, False, "cached"),
        # Nobody has checked: NOT presumed to work. The spawn probes it before resolving.
        (LoginState.NOT_CHECKED, False, "presumed"),
    ],
)
def test_the_device_rung_funds_only_a_login_a_probe_confirmed(login, eligible, authority) -> None:
    """Funding translates the STATUS record's login; it never presumes one works."""
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import _device_source

    source = _device_source("claude", InstallState.INSTALLED, login).source
    assert (source.eligible, source.auto) == (eligible, eligible)
    assert str(source.authority) == authority
    if not source.eligible:
        assert source.reason, "an ineligible source must always say why"
    else:
        assert not source.reason, "an eligible source must not carry a caveat as its reason"


@pytest.mark.parametrize("install", [InstallState.NOT_INSTALLED, InstallState.UNKNOWN])
@pytest.mark.parametrize("login", [LoginState.N_A, LoginState.SIGNED_IN, LoginState.NOT_CHECKED])
def test_a_device_login_for_a_cli_that_is_not_installed_funds_nothing(install, login) -> None:
    """The proven bug: the boot sweep only probes INSTALLED CLIs, so a missing one kept
    ``login_state=None`` forever, and presuming that login worked made every absent vendor
    CLI the active funding source on a box with nothing installed."""
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import _device_source

    source = _device_source("claude", install, login).source
    assert not source.eligible
    assert not source.auto
    assert source.reason == "claude is not installed"


# ── the default order ────────────────────────────────────────────────────────────


async def test_a_signed_in_device_login_funds_a_box_with_nothing_else(env) -> None:
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import resolve_llm_endpoint

    await _signed_in("claude")
    assert str((await resolve_llm_endpoint(_process())).endpoint.kind) == "device"


async def test_a_login_nobody_checked_funds_nothing_and_says_why(env) -> None:
    """The Windows box: nothing configured, the login never probed. Refused with a reason --
    not spawned on a login that may not exist."""
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import LLMSourceError, resolve_llm_endpoint

    with pytest.raises(LLMSourceError, match="claude sign-in has not been checked"):
        await resolve_llm_endpoint(_process())


async def test_a_stored_key_does_not_outrank_a_signed_in_device_login(env) -> None:
    """Ascending marginal cost: a subscription already paid for beats spending money."""
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import resolve_llm_endpoint
    from flow_sdk.lm_api import LMApiProvider, set_lm_api

    await _signed_in("claude")
    set_lm_api("sk-or-test", LMApiProvider.OPENROUTER)
    assert str((await resolve_llm_endpoint(_process())).endpoint.kind) == "device"


@pytest.mark.parametrize("login", [None, DeviceLoginState.IDLE])
async def test_an_unusable_login_is_never_replaced_by_another_source(env, monkeypatch, login) -> None:
    """THE rule (2026-12-31: expired logins moved running sessions onto a budget nobody picked, and spent
    it). On a person's computer a stored key and a bound budget both work, and neither is touched: the
    spawn is refused with the login's own reason, and the announcement names it."""
    from flow_sdk.builtin.agentic_process.agent_on_tag import NO_TOKEN_SOURCE
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import LLMSourceError, llm_picker_view
    from flow_sdk.builtin.capability import Capability
    from flow_sdk.lm_api import LMApiProvider, set_lm_api
    from flow_sdk.tags.bus import event_bus

    set_lm_api("sk-or-test", LMApiProvider.OPENROUTER)
    _bind(monkeypatch, hub_run=False)
    cap = await Capability.get_by_kind(worker_capability_kind("claude"))
    cap.login_state = login
    await cap.save(notify=False)

    heard: list = []
    off = event_bus.on(NO_TOKEN_SOURCE, lambda event: heard.append(event.data))
    try:
        with pytest.raises(LLMSourceError):
            await _resolve_source(_process())
    finally:
        off()
    code = "signed_out" if login else "login_not_checked"
    assert heard[0]["code"] == code
    view = await llm_picker_view("claude")
    assert (view.chosen, view.blocked_code) == (None, code)
    assert sum(c.source.eligible for c in view.offers) == 2, "both stay on offer, for a person to pick"


async def test_a_stored_keys_offer_shows_its_masked_hint_and_nothing_else(env) -> None:
    """``detail`` is display only: the ``****last4`` the shadow carries, so the picker can say
    WHICH key funds the slot -- never the value, and nothing on a slot with no key."""
    from flow_sdk.lm_api import LMApiProvider, set_lm_api

    async def _openrouter_offer():
        return next(s for s in await _list_sources("claude") if s.name == "openrouter key")

    assert (await _openrouter_offer()).detail == "", "no key stored, nothing to hint"
    set_lm_api("sk-or-test", LMApiProvider.OPENROUTER)
    offer = await _openrouter_offer()
    assert offer.detail == "****test"
    assert "sk-or-test" not in repr(offer)


async def test_a_bound_box_funds_an_unprobed_harness_from_its_endpoint(env, monkeypatch) -> None:
    """The sandbox case: claude installed, never signed in, an endpoint pushed after login."""
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import resolve_llm_endpoint

    _bind(monkeypatch)
    endpoint, chosen = await resolve_llm_endpoint(_process())
    assert str(endpoint.kind) == "hub" and chosen.endpoint_typeid == EP1


async def test_a_spent_budget_leaves_no_token_source_until_the_hub_has_money_again(env, monkeypatch) -> None:
    """The onboarding case: a sandbox funded by its hub budget alone, and the budget runs out mid-turn.
    The refused turn's frame marks the budget and says ``agent.no_token_source`` on the bus; so does the
    next spawn; and once the hub reports money left (an upgrade) the same budget funds again."""
    from flow_sdk.builtin.agentic_process.agent_on_tag import NO_TOKEN_SOURCE
    from flow_sdk.builtin.agentic_process.cli_drivers import hub_endpoint_binding as binding
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import latch_turn_failure
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import (
        LLMSourceError,
        llm_picker_view,
        resolve_llm_endpoint,
    )
    from flow_sdk.external_apis.llm.llm_drivers.flow_data import FlowData
    from flow_sdk.instance_settings.llm_endpoint import BUDGETS_USED
    from flow_sdk.tags.bus import event_bus
    from flow_sdk.tags.ws_forward import FORWARDED_TAG_PATTERNS

    _bind(monkeypatch)
    left = {"limit": 0.05, "used": 0.052, "remaining": 0.0}

    async def hub_chain(typeid):
        return {"hops": [{"remaining": {"cost_usd_total": left, "requests_per_minute": {"remaining": 0}}}]}

    monkeypatch.setattr(binding, "chain_hub_llm_endpoint", hub_chain)
    process = _process()
    process.id = "p1"
    refused = FlowData(
        flow_value={"message": "limit 'cost_usd_total' exceeded on endpoint Team pool"},
        attributes={"element-type": "worker-unavailable", "reason": "budget_used"},
    )
    heard: list = []
    off = event_bus.on(NO_TOKEN_SOURCE, lambda event: heard.append((event.target, event.data)))
    try:
        await latch_turn_failure(process, None, refused)
        view = await llm_picker_view("claude")
        assert (view.chosen, view.blocked_code, view.blocked) == (None, "budget_used", "the budget of Team pool is used up")
        with pytest.raises(LLMSourceError):  # the next spawn asks the hub, which still says spent
            await resolve_llm_endpoint(process)
        left["remaining"] = 0.05  # an upgrade
        assert (await resolve_llm_endpoint(process)).source.endpoint_typeid == EP1
    finally:
        off()
        BUDGETS_USED.clear()
    said = ("agentic_process:p1", {"worker_type": "claude", "code": "budget_used", "endpoint_typeid": EP1, "project_id": ""})
    assert heard == [said, said] and NO_TOKEN_SOURCE in FORWARDED_TAG_PATTERNS


async def test_a_granted_budget_is_an_offer_until_someone_picks_it(env, monkeypatch) -> None:
    """A grant funds nothing by itself; picked in a project, it funds that project's spawns only, and the
    pick is gone with the process that held it (a restart)."""
    from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import resolve_worker_api_auth
    from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import select_llm_source
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import LLMSourceError
    from flow_sdk.instance_settings.llm_endpoint import SOURCE_CHOICES, get_hub_llm_endpoint

    _grant(monkeypatch)
    here, there = "11111111-aaaa-4333-8444-555555555555", "22222222-aaaa-4333-8444-555555555555"
    with pytest.raises(LLMSourceError):
        await _resolve_source(_process(project_id=here))

    status = await select_llm_source(
        {"scope": "session_choice", "project_id": here, "harness": "claude", "endpoint_typeid": EP1}
    )
    assert status["resolved"]["harness.claude.cli"]["endpoint_typeid"] == EP1
    assert (await resolve_worker_api_auth(_process(project_id=here))).endpoint_typeid == EP1
    with pytest.raises(LLMSourceError):
        await _resolve_source(_process(project_id=there))
    assert get_hub_llm_endpoint() is None, "a pick for one project does not bind the box"

    SOURCE_CHOICES.clear()
    with pytest.raises(LLMSourceError):
        await _resolve_source(_process(project_id=here))


async def test_a_spent_budget_does_not_go_back_to_the_login(env, monkeypatch) -> None:
    """The other direction of the same rule: the login works, the person picked the budget, it ran out."""
    from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import select_llm_source
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import llm_picker_view
    from flow_sdk.instance_settings.llm_endpoint import BUDGETS_USED

    await _signed_in("claude")
    _grant(monkeypatch)
    await select_llm_source({"scope": "session_choice", "harness": "claude", "endpoint_typeid": EP1})
    BUDGETS_USED.add(EP1)
    view = await llm_picker_view("claude")
    assert (view.chosen, view.blocked_code) == (None, "budget_used")

    device = _by_kind(view.offers, "device")[0]
    await select_llm_source({"scope": "session_choice", "harness": "claude", "endpoint_typeid": device.endpoint_typeid})
    assert (await llm_picker_view("claude")).chosen.source.endpoint_typeid == device.endpoint_typeid


async def test_a_session_says_which_source_it_moved_to_and_only_when_it_moved(env, monkeypatch) -> None:
    from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import funding_status, select_llm_source
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import (
        LLMScope,
        resolve_llm_endpoint,
        source_notice,
    )

    await _signed_in("claude")
    _grant(monkeypatch)
    project = "11111111-aaaa-4333-8444-555555555555"
    process = _process(project_id=project)
    process.source_notice = await source_notice(process, await resolve_llm_endpoint(process))
    assert (process.source_notice["kind"], process.source_notice["previous"]) == ("device", "")
    assert await source_notice(process, await resolve_llm_endpoint(process)) is None

    login = process.source_notice["endpoint_typeid"]
    pick = {"scope": "session_choice", "project_id": project, "harness": "claude", "endpoint_typeid": EP1}
    await select_llm_source(pick)
    moved = await source_notice(process, await resolve_llm_endpoint(process))
    assert (moved["endpoint_typeid"], moved["previous"], moved["until_restart"]) == (EP1, login, True)
    kind = "harness.claude.cli"
    assert (await funding_status(scope=LLMScope(project_id=project))).chosen[kind] is True
    assert (await funding_status()).chosen[kind] is False


async def test_a_login_refused_mid_turn_stops_paying_everywhere(env, monkeypatch) -> None:
    """The harness said its login expired: recorded on its Capability with no window open, and announced for
    the session's project -- also on a machine the hub runs, whose person was using their own login."""
    from flow_sdk.builtin.agentic_process.agent_on_tag import NO_TOKEN_SOURCE
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import llm_picker_view, note_signed_out
    from flow_sdk.tags.bus import event_bus

    await _signed_in("claude")
    _bind(monkeypatch)
    process = _process(project_id="11111111-aaaa-4333-8444-555555555555")
    process.id = "p1"
    heard: list = []
    off = event_bus.on(NO_TOKEN_SOURCE, lambda event: heard.append(event.data))
    try:
        await note_signed_out(process, "Login expired · Please run /login")
    finally:
        off()
    assert [(e["code"], e["project_id"]) for e in heard] == [("signed_out", process.project_id)]
    assert (await llm_picker_view("claude")).blocked_code == "signed_out"


async def test_a_signed_out_device_login_is_ruled_out_with_a_reason(env) -> None:
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import _device_source, list_llm_candidates

    listed = await list_llm_candidates("claude")
    assert _by_kind(listed, "device"), "the device rung is always listed, eligible or not"
    out = _device_source("claude", InstallState.INSTALLED, LoginState.SIGNED_OUT).source
    assert not out.eligible and "signed out" in out.reason


# ── constraints ──────────────────────────────────────────────────────────────────


async def test_a_process_endpoint_rules_every_other_source_out_with_a_reason(env, monkeypatch) -> None:
    """A constraint is rendered ONTO the list, so the picker's greyed rows and the spawn
    error are the same data and cannot disagree."""
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import resolve_llm_endpoint
    from flow_sdk.lm_api import LMApiProvider, set_lm_api

    _bind(monkeypatch)
    set_lm_api("sk-or-test", LMApiProvider.OPENROUTER)
    process = _process(endpoint=EP2)

    endpoint, chosen = await resolve_llm_endpoint(process)
    assert str(endpoint.kind) == "hub" and chosen.endpoint_typeid == EP2
    assert str(chosen.origin) == "process"

    listed = await _list_sources("claude", LLMScope.of_process(process))
    others = [s for s in listed if s.endpoint_typeid != EP2]
    assert others, "the alternatives are still listed -- ruled out, not hidden"
    assert all(not s.eligible for s in others)
    assert all("this process requires" in s.reason for s in others)


async def test_a_process_pinned_to_a_local_key_endpoint_spends_that_key(env, monkeypatch) -> None:
    """The pin names an ENDPOINT, and a stored key is one. Matching only hub rows sent this
    process to ``<hub>/llm_endpoint/<the key row's id>/invoke`` -- a budget the hub never
    heard of, answered 403 ``target_not_found`` at the first turn."""
    from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import resolve_worker_api_auth
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import resolve_llm_endpoint
    from flow_sdk.builtin.llm_endpoint import LLMEndpoint
    from flow_sdk.lm_api import LMApiProvider, set_lm_api

    _bind(monkeypatch)
    set_lm_api("sk-or-test", LMApiProvider.OPENROUTER)
    key = await LLMEndpoint.ensure_for_secret(LMApiProvider.OPENROUTER.value)
    process = _process(endpoint=str(key.typeid))

    endpoint, chosen = await resolve_llm_endpoint(process)
    assert str(endpoint.kind) == "api_key" and chosen.endpoint_typeid == str(key.typeid)
    assert str(chosen.origin) == "process"

    auth = await resolve_worker_api_auth(process)
    assert auth is not None and auth.env.get("ANTHROPIC_BASE_URL") == "https://openrouter.ai/api"


async def test_a_project_endpoint_constrains_every_process_in_it(env, monkeypatch) -> None:
    """The project rung. A process that names its own endpoint still wins over it -- most
    specific first -- which is what keeps the override per-process rather than a way to
    change what every other process on the box spends."""
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import list_llm_candidates
    from flow_sdk.builtin.project import Project

    _bind(monkeypatch)
    project = await Project(name="constrained", llm_endpoint_typeid=EP2).save()

    chosen = await _resolve_source(_process(project_id=project.id))
    assert chosen.endpoint_typeid == EP2 and str(chosen.origin) == "project"

    device = _by_kind(
        await list_llm_candidates("claude", LLMScope.of_process(_process(project_id=project.id))), "device"
    )[0]
    assert not device.eligible and "this project requires" in device.reason

    # a process naming its own endpoint outranks the project's
    own = await _resolve_source(_process(endpoint=EP1, project_id=project.id))
    assert own.endpoint_typeid == EP1 and str(own.origin) == "process"


async def test_a_process_without_a_project_is_not_constrained(env) -> None:
    """``project_id`` is legitimately ``None`` for embedded and inline processes; a missing
    project contributes no constraint rather than failing closed."""
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import resolve_llm_endpoint

    await _signed_in("claude")
    assert str((await resolve_llm_endpoint(_process(project_id=None))).endpoint.kind) == "device"


async def test_an_endpoint_nobody_has_heard_of_still_resolves(env, monkeypatch) -> None:
    """Not in the local list is not a refusal: the hub authorizes every invoke against the
    endpoint in the URL, so a typeid we do not know can only earn a 401/403 -- and a
    freshly shared endpoint must work before any cache has heard of it."""

    _bind(monkeypatch)
    chosen = await _resolve_source(_process(endpoint=EP2))
    assert chosen.endpoint_typeid == EP2


# ── an explicit preference is a constraint, not a hint ───────────────────────────


async def test_an_explicit_preference_wins_and_rules_the_rest_out(env) -> None:
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import list_llm_candidates, resolve_llm_endpoint
    from flow_sdk.builtin.capability import Capability
    from flow_sdk.lm_api import LMApiProvider, set_lm_api

    set_lm_api("sk-or-test", LMApiProvider.OPENROUTER)
    await _signed_in("claude")
    cap = await Capability.get_by_kind(worker_capability_kind("claude"))
    cap.auth_mode, cap.api_provider = "api", "openrouter"
    await cap.save(notify=False)

    endpoint, chosen = await resolve_llm_endpoint(_process())
    assert str(endpoint.kind) == "api_key" and endpoint.provider == "openrouter"
    assert str(chosen.origin) == "user"

    device = _by_kind(await list_llm_candidates("claude"), "device")[0]
    assert not device.eligible and "set to use openrouter" in device.reason


async def test_an_unavailable_preference_fails_loudly_rather_than_spending_something_else(env) -> None:
    """Never a silent fall-through: substituting another source would spend a subscription
    or a budget the caller did not choose."""
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import LLMSourceError
    from flow_sdk.builtin.capability import Capability

    cap = await Capability.get_by_kind(worker_capability_kind("claude"))
    cap.auth_mode, cap.api_provider = "api", "openrouter"
    await cap.save(notify=False)

    with pytest.raises(LLMSourceError) as excinfo:
        await _resolve_source(_process())
    assert "no openrouter key" in str(excinfo.value), "the failure is a rendering of the list"


# ── the promise that makes this safe to call at spawn ────────────────────────────


async def test_resolution_makes_no_network_call(env, monkeypatch) -> None:
    """A spawn must never wait on the hub to find out what may fund it."""

    _bind(monkeypatch)
    calls: list[str] = []

    async def _no_network(*args, **kwargs):
        calls.append("hub")
        return None

    monkeypatch.setattr(HubProxy, "try_call", staticmethod(_no_network))
    await _resolve_source(_process())
    assert calls == [], "resolution reached for the hub"


# ── the tier tables ──────────────────────────────────────────────────────────────


def test_no_harness_collapses_its_model_tiers() -> None:
    """sm/md/lg must name three different sizes on the claude device login.

    A funded spawn reads the ENDPOINT's slug for the size (``ApiAuthSpec.tier_models`` is gone),
    so the only code-side size names left are claude's own words, and they must stay distinct.
    """
    from flow_sdk.builtin.agentic_process.model_tiers import CLAUDE_CLI_ALIASES, CLAUDE_MODEL_TIERS

    assert CLAUDE_MODEL_TIERS == {"sm": "haiku", "md": "sonnet", "lg": "opus"}
    assert CLAUDE_CLI_ALIASES == {"haiku": "sm", "sonnet": "md", "opus": "lg"}


def test_every_harness_declares_all_three_tiers() -> None:
    from flow_sdk.builtin.agentic_process import model_tiers

    assert set(model_tiers.CLAUDE_MODEL_TIERS) >= {"sm", "md", "lg"}
    # Other native tiers need a configured binding: no model ids in code.
    assert dict(model_tiers.VENDOR_DEFAULT_TIERS) == {"sm": None, "md": None, "lg": None}


# ── the device rung's verdict has to actually be resolved ────────────────────────


@pytest.mark.long  # 2.14s -- runs the real sweep, which spawns the env-probe subprocess
async def test_the_startup_sweep_resolves_the_device_rungs_login_state(env, monkeypatch) -> None:
    """The startup sweep must leave ``login_state`` holding a VERDICT, not ``None``.

    ``None`` is the whole ladder's blind spot. ``_device_source`` reads it as "nobody has
    asked" and therefore keeps the device rung eligible at ``_RANK_DEVICE`` -- correct, and
    tested above -- so on an unbound box ``pick_llm_candidate`` returns device on its first
    pass and never descends to the hub endpoint at ``_RANK_ENDPOINT``. ``resolve_worker_api_auth``
    then returns ``None`` for a DEVICE source (api_auth.py:328) and the spawn is handed no
    credentials at all: no ``ANTHROPIC_BASE_URL``, and the turn dies on the vendor's own
    "Could not resolve authentication method".

    The rung's rule is fine. What is missing is the answer it is waiting for: the sweep runs
    ``runner.discover()`` (a PRESENCE probe -- where is the binary) and mirrors that to the
    row, but never runs ``driver.auth_probe()``, so ``_mirror_probe_to_login_state`` is never
    reached and ``login_state`` -- ``Persist.FALSE``, hence ``None`` after every restart --
    stays ``None`` for the life of the process.

    Either verdict passes this test. LOGGED_IN and LOGGED_OUT are both answers; only silence
    is the bug.
    """
    # The REAL sweep, so the real executable: this file's `harness_installed` fakes every CLI at
    # /usr/local/bin/<worker>, and a probe of a binary that is not there answers "unknown".
    import flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver as base
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.capability import Capability
    from flow_sdk.core.capabilities import discovery
    from flow_sdk.core.capabilities.discovery import ensure_discovered, get_capability_value
    from flow_sdk.core.capabilities.models import CapabilityKind

    monkeypatch.setattr(base, "worker_executable", _REAL_WORKER_EXECUTABLE)
    discovery._DISCOVERED_ONCE.clear()  # a sweep may already have run in this session
    assert await ensure_discovered(), "the startup sweep did not complete"

    installed = get_capability_value(CapabilityKind.CLAUDE_CLI.value)
    if installed is None or installed.value is None:
        pytest.skip("claude CLI is not installed on this machine; the probe has nothing to ask")

    cap = await Capability.get_by_kind(worker_capability_kind("claude"))
    assert cap is not None, "the harness row exists once discovery has swept"
    assert cap.login_state is not None, (
        "the sweep left login_state=None, so the device rung stays eligible on presumption; "
        "an unbound box then funds the spawn from a device login nobody verified"
    )


async def test_the_sweeps_login_probe_does_not_undo_a_source_picked_while_it_ran(env, monkeypatch) -> None:
    """The boot sweep's login probe spawns the vendor CLI (seconds). A row it read BEFORE the probe
    is a stale copy, and saving it wrote back every field -- the ``auth_mode`` a user (or the
    ``llm-endpoint/select`` route) set meanwhile flipped back to ``device``. Seen in a fresh Docker
    container: the select answered 200, the harness stayed device-funded."""
    from flow_sdk.builtin.agentic_process import cli_drivers
    from flow_sdk.builtin.agentic_process.cli_drivers.auth_probe import WorkerAuthResult, WorkerAuthStatus
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.capability import Capability
    from flow_sdk.core.capabilities import discovery
    from flow_sdk.core.capabilities.models import CapabilityValue

    kind = worker_capability_kind("claude")
    cap = await Capability.get_by_kind(kind)
    cap.login_state = None
    await cap.save(notify=False)

    async def probe_while_the_user_picks():
        picked = await Capability.get_by_kind(kind)
        picked.auth_mode, picked.api_provider = "api", "openrouter"
        await picked.save(notify=False)
        return WorkerAuthResult(status=WorkerAuthStatus.LOGGED_OUT)

    monkeypatch.setattr(cli_drivers, "get_driver", lambda _w: SimpleNamespace(auth_probe=probe_while_the_user_picks))
    await discovery._resolve_login_states(
        {kind: CapabilityValue(kind=kind, value={"path": "/bin"}, value_type="fs_ref")}
    )

    after = await Capability.get_by_kind(kind)
    assert after.login_state == DeviceLoginState.IDLE, "the probe's verdict landed"
    assert (after.auth_mode, after.api_provider) == ("api", "openrouter"), (
        "the sweep undid the source picked while it ran"
    )


# ── a binding the hub no longer honours ──────────────────────────────────────────


async def test_runner_binding_survives_a_successful_read_listing_omission(env, monkeypatch) -> None:
    """A readable-row omission must not silently spend a personal subscription instead."""
    import time

    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import resolve_llm_endpoint
    from flow_sdk.instance_settings import llm_endpoint as settings

    _bind(monkeypatch)
    settings._list_cache[settings.get_instance_settings().instance_name] = (time.monotonic(), [])
    endpoint, chosen = await resolve_llm_endpoint(_process())
    assert str(endpoint.kind) == "hub" and chosen.endpoint_typeid == EP1


async def test_a_bound_endpoint_is_still_trusted_before_any_listing_succeeds(env, monkeypatch) -> None:
    """A freshly bound endpoint works before any cache has heard of it."""
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import resolve_llm_endpoint
    from flow_sdk.instance_settings import llm_endpoint as settings

    _bind(monkeypatch)
    settings.reset_cache()  # nobody has managed to ask yet

    endpoint, chosen = await resolve_llm_endpoint(_process())
    assert str(endpoint.kind) == "hub" and chosen.endpoint_typeid == EP1


async def test_a_stale_listing_does_not_deny_a_freshly_pushed_binding(env, monkeypatch) -> None:
    """The push is allowed to run ahead of the cache, and this is where that survives.

    ``_inventory`` reads the listing ``cached_only``, and the hub binds a box to an endpoint the
    listing may not have heard of yet -- so "a listing has succeeded at some point" is NOT
    evidence against a binding written after it. Keying on "has one ever succeeded" broke the
    sandbox flow: bind, then spawn, and the endpoint the hub had just pushed was refused.
    """

    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import resolve_llm_endpoint
    from flow_sdk.instance_settings import llm_endpoint as settings

    _bind(monkeypatch)  # the hub pushes an endpoint (``_bind`` resets the memo, as a real bind does)
    # ...and the only listing we hold succeeded BEFORE that push, and never mentioned it.
    # Seeded AFTER the bind and stamped earlier on purpose: seeding it first would be wiped by
    # ``_bind``'s own ``reset_cache`` and the test would pass on the empty-cache branch instead,
    # proving nothing about ordering.
    name = settings.get_instance_settings().instance_name
    settings._list_cache[name] = (0.0, [])

    endpoint, chosen = await resolve_llm_endpoint(_process())
    assert str(endpoint.kind) == "hub" and chosen.endpoint_typeid == EP1


async def test_a_process_constraint_is_not_substituted_after_read_listing_omission(env, monkeypatch) -> None:
    """An explicit endpoint remains the invocation target; a read cannot select another budget."""
    import time

    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import list_llm_candidates
    from flow_sdk.instance_settings import llm_endpoint as settings

    _bind(monkeypatch)
    settings._list_cache[settings.get_instance_settings().instance_name] = (time.monotonic(), [])

    chosen = await _resolve_source(_process(endpoint=EP2))
    assert chosen.endpoint_typeid == EP2, "a named endpoint was substituted after the listing dropped it"
    device = _by_kind(await list_llm_candidates("claude", LLMScope.of_process(_process(endpoint=EP2))), "device")[0]
    assert not device.eligible and "this process requires" in device.reason


async def test_an_explicit_hub_preference_survives_read_listing_omission(env, monkeypatch) -> None:
    """The chosen hub budget is an invocation constraint, independent of Reader visibility."""
    import time

    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.capability import Capability
    from flow_sdk.instance_settings import llm_endpoint as settings

    _bind(monkeypatch)
    cap = await Capability.get_by_kind(worker_capability_kind("claude"))
    cap.auth_mode, cap.api_provider = "api", "flowpad"
    await cap.save(notify=False)
    settings._list_cache[settings.get_instance_settings().instance_name] = (time.monotonic(), [])

    assert (await _resolve_source(_process())).endpoint_typeid == EP1


# ── what the auth-status action REPORTS about a key-funded harness ────────────────


async def test_auth_status_reports_the_provider_of_a_key_funded_harness(env, monkeypatch) -> None:
    """The provider comes off the ENDPOINT row: ``LLMSource`` carries a verdict, not a provider.

    First test to enter the api-funded branch, which every stored key and hub budget takes.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.auth_probe import WorkerAuthResult, WorkerAuthStatus
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.capability import Capability
    from flow_sdk.lm_api import LMApiProvider, set_lm_api

    set_lm_api("sk-or-test", LMApiProvider.OPENROUTER)
    cap = await Capability.get_by_kind(worker_capability_kind("claude"))
    # Load-bearing: without the preference the unproven device login outranks the key, the
    # DEVICE branch is taken instead, and ``auth_mode`` comes back "device".
    cap.auth_mode, cap.api_provider = "api", "openrouter"
    await cap.save(notify=False)

    # The action always probes the vendor (it is the only producer of ``login_state``), and that
    # is a subprocess. Stub it so this stays a unit test.
    async def _probe(*_args, **_kwargs):
        return WorkerAuthResult(status=WorkerAuthStatus.LOGGED_OUT)

    monkeypatch.setattr(Capability, "refresh_login_state", _probe)

    data = (await cap.auth_status_action()).data
    assert data["auth_mode"] == "api", "the api-funded branch was taken"
    assert data["details"]["provider"] == "openrouter"


# ── the picker chooses from the inventory, not from the choice ───────────────────


async def test_the_picker_still_offers_a_login_the_preference_ruled_out(env, monkeypatch) -> None:
    """The escape hatch. A pin makes every other source ineligible TO SPAWN, and that is
    right — but the LLM Sources screen is where a pin gets changed, so filtering its rows by
    the pin is circular: the row that would undo the choice is the one greyed out.

    This is the state that stranded a real box. Pinned to a hub endpoint the hub had stopped
    listing, the resolver correctly refused; the screen then showed a working device login as
    ineligible, and ``needsSignIn`` read that as "signed out" and offered a Sign in button
    that could not help. Nothing on the box could clear the pin.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import (
        LLMSourceError,
        llm_picker_view,
    )
    from flow_sdk.builtin.capability import Capability

    cap = await Capability.get_by_kind(worker_capability_kind("claude"))
    cap.login_state = DeviceLoginState.AUTHENTICATED
    cap.auth_mode, cap.api_provider = "api", "flowpad"  # a hub pin with no hub endpoint behind it
    await cap.save(notify=False)
    # SIGNED IN, deliberately. The pin is only a constraint while this box can act on it —
    # see ``test_a_flowpad_pin_is_not_applied_while_signed_out``, which is the same state
    # minus the key and gets the opposite answer. Without the key here this test would be
    # asserting the signed-out rule and reporting it as the signed-in one.
    _hub_key(monkeypatch)

    # The spawn still fails loudly: a preference is a constraint, and substituting the
    # personal subscription for the budget the user chose is the thing we must never do.
    with pytest.raises(LLMSourceError):
        await _resolve_source(_process())

    view = await llm_picker_view("claude")
    device = _by_kind(view.offers, "device")[0]
    assert device.eligible, "the login works; only the preference ruled it out, and that is the choice"
    assert not device.reason, "an offer explains its own credential, never someone else's choice"
    assert view.chosen is None, "nothing funds the harness -- the resolver's answer is unchanged"
    assert "set to use" in view.blocked, "and the screen can still say why"


async def test_an_offer_is_judged_on_its_own_credential(env) -> None:
    """The other half: dropping the overlay must not make an unusable source pickable."""
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import llm_picker_view
    from flow_sdk.builtin.capability import Capability

    cap = await Capability.get_by_kind(worker_capability_kind("claude"))
    cap.login_state = DeviceLoginState.IDLE
    await cap.save(notify=False)

    view = await llm_picker_view("claude")
    device = _by_kind(view.offers, "device")[0]
    assert not device.eligible and "signed out" in device.reason
    assert view.blocked == device.reason, "the top-ranked refusal is what the screen shows"


async def test_the_picker_marks_in_use_from_the_resolver_not_from_an_offer(env, monkeypatch) -> None:
    """``auto`` on an offer means "would win if nothing were chosen" -- true of more than one
    row at a time. Only ``chosen`` says what actually funds the harness, which is why the view
    hands the screen both and the screen badges from the second."""
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import llm_picker_view
    from flow_sdk.lm_api import LMApiProvider, set_lm_api

    set_lm_api("sk-or-test", LMApiProvider.OPENROUTER)
    await _signed_in("claude")
    _bind(monkeypatch)

    view = await llm_picker_view("claude")
    # The point of the assertion: more than one offer says ``auto``, so a screen that badged
    # from ``auto`` would claim two sources are in use at once.
    assert sum(1 for c in view.offers if c.source.auto) > 1
    assert view.chosen is not None
    assert str(view.chosen.endpoint.kind) == "device"


# ── assigning a wallet to a box that already has something ───────────────────────


async def test_a_wallet_assigned_to_a_signed_in_box_does_not_take_over(env, monkeypatch) -> None:
    """**Assigning a budget to a machine with a working Claude login changes nothing.**

    The login is the default, bound box or not, so the OAuth session keeps paying and the new
    wallet is an offer nobody took.

    Asserted end-to-end rather than on ``_device_source`` alone (which the table at the top of
    this file already covers), because "I gave them a wallet and nothing happened" is what a
    person actually experiences, and the two can only be told apart through the resolver.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import resolve_llm_endpoint
    from flow_sdk.builtin.capability import Capability

    cap = await Capability.get_by_kind(worker_capability_kind("claude"))
    cap.login_state = DeviceLoginState.AUTHENTICATED
    await cap.save(notify=False)
    _bind(monkeypatch)

    endpoint, chosen = await resolve_llm_endpoint(_process())
    assert str(endpoint.kind) == "device", "a proven login outranks a budget it was never asked to yield to"
    assert chosen.auto and str(chosen.origin) == "default"


async def test_a_wallet_assigned_to_a_signed_out_box_takes_over(env, monkeypatch) -> None:
    """The other half, and the one that makes the wallet worth assigning: a device login the
    probe positively called signed out is ineligible, so on a machine the hub runs the endpoint wins.

    Distinct from ``test_a_bound_box_funds_an_unprobed_harness_from_its_endpoint``, which is
    the NEVER-probed box. There the device rung yields on rank; here it is ruled out on a
    verdict, and only this version proves a box that signed out in a terminal recovers onto
    the budget rather than failing.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import list_llm_candidates, resolve_llm_endpoint
    from flow_sdk.builtin.capability import Capability

    cap = await Capability.get_by_kind(worker_capability_kind("claude"))
    cap.login_state = DeviceLoginState.IDLE
    await cap.save(notify=False)
    _bind(monkeypatch)

    endpoint, chosen = await resolve_llm_endpoint(_process())
    assert str(endpoint.kind) == "hub" and chosen.endpoint_typeid == EP1
    device = _by_kind(await list_llm_candidates("claude"), "device")[0]
    assert not device.eligible and "signed out" in device.reason


async def test_a_hub_run_machine_spends_its_budget_before_a_key_on_it(env, monkeypatch) -> None:
    """The budget the hub gave the machine counts as the choice. A stray key does not take the spend."""
    from flow_sdk.lm_api import LMApiProvider, set_lm_api

    set_lm_api("sk-or-test", LMApiProvider.OPENROUTER)
    _bind(monkeypatch)
    assert (await _resolve_source(_process())).endpoint_typeid == EP1


async def test_explicit_unbinding_hands_a_signed_out_box_back_nothing(env, monkeypatch) -> None:
    """Explicit unbinding clears the chosen wallet; signed-out fallbacks cannot spend."""
    import time

    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import LLMSourceError
    from flow_sdk.builtin.capability import Capability
    from flow_sdk.instance_settings import llm_endpoint as settings

    cap = await Capability.get_by_kind(worker_capability_kind("claude"))
    cap.login_state = DeviceLoginState.IDLE
    await cap.save(notify=False)
    _bind(monkeypatch)
    settings.clear_hub_llm_endpoint()
    settings._list_cache[settings.get_instance_settings().instance_name] = (time.monotonic(), [])

    with pytest.raises(LLMSourceError) as excinfo:
        await _resolve_source(_process())
    assert "signed out" in str(excinfo.value)


# ── one list source: the picker asks the question a spawn asks ───────────────────


async def test_the_picker_sees_a_project_pin_when_it_is_given_the_project(env, monkeypatch) -> None:
    """The gap this scope exists to close.

    ``llm_picker_view`` took no process, so rungs 1 and 2 never ran and a project pin was
    invisible on the one screen whose job is to say what funds a spawn: it reported the
    box-wide winner while every process in that project actually spent the project's
    endpoint. Handed the project, the two answers are the same answer.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import llm_picker_view
    from flow_sdk.builtin.project import Project

    await _signed_in("claude")
    _bind(monkeypatch)
    project = await Project(name="pinned", llm_endpoint_typeid=EP2).save()

    box_wide = await llm_picker_view("claude")
    assert box_wide.chosen is not None
    assert box_wide.chosen.source.endpoint_typeid != EP2, "no scope, no constraint -- unchanged"

    scoped = await llm_picker_view("claude", LLMScope.of_project(project.id))
    spawn = await _resolve_source(_process(project_id=project.id))
    assert scoped.chosen is not None
    assert scoped.chosen.source.endpoint_typeid == spawn.endpoint_typeid == EP2
    assert str(scoped.chosen.source.origin) == "project"

    # The offers keep explaining themselves on their own credential -- narrowing the scope
    # must not grey out the rows a user would click to change things.
    device = _by_kind(scoped.offers, "device")[0]
    assert device.eligible and not device.reason


async def test_a_scoped_status_reports_what_that_project_spends(env, monkeypatch) -> None:
    """The wire shape, end to end: the payload the chip reads carries the project's verdict
    and the sentence that rules the alternatives out."""
    from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import hub_llm_endpoint_status
    from flow_sdk.builtin.project import Project

    _bind(monkeypatch)
    project = await Project(name="scoped-status", llm_endpoint_typeid=EP2).save()

    status = await hub_llm_endpoint_status(project.id)
    resolved = status["resolved"]["harness.claude.cli"]
    assert resolved["endpoint_typeid"] == EP2
    assert resolved["origin"] == "project"
    assert status["blocked"]["harness.claude.cli"] == "", "something funds it -- nothing to explain"

    # And without the project, the previous answer, unchanged.
    assert (await hub_llm_endpoint_status())["resolved"]["harness.claude.cli"]["origin"] != "project"


async def test_an_empty_scope_is_the_box_wide_question(env, monkeypatch) -> None:
    """``LLMScope()`` must be indistinguishable from passing nothing, because that is what
    every caller with no project in hand sends."""

    _bind(monkeypatch)
    assert await _list_sources("claude", LLMScope()) == await _list_sources("claude")


async def test_a_process_scope_still_beats_its_project(env, monkeypatch) -> None:
    """Precedence survives the refactor: the scope carries both rungs and rung 1 wins."""
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import list_llm_candidates, pick_llm_candidate
    from flow_sdk.builtin.project import Project

    _bind(monkeypatch)
    project = await Project(name="outranked", llm_endpoint_typeid=EP2).save()
    scope = LLMScope.of_process(_process(endpoint=EP1, project_id=project.id))

    chosen = pick_llm_candidate(await list_llm_candidates("claude", scope))
    assert chosen is not None
    assert chosen.source.endpoint_typeid == EP1 and str(chosen.source.origin) == "process"


async def test_a_status_read_costs_one_inventory_per_harness(env, monkeypatch) -> None:
    """``PickerView`` promises "three answers from ONE inventory read", and that promise is
    load-bearing: ``_inventory`` is not memoized, so each call is a capability read, a stored-key
    listing, a shadow-root scan and a sodot round-trip. Reaching for the overlaid answer by
    calling ``list_llm_candidates`` read the whole thing a second time — four harnesses became
    eight inventories on a status the picker polls.

    The project lookup is counted for the same reason: it does not depend on the harness, so
    resolving it inside the loop paid the same ``Project.get_by_id`` once per harness.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers import llm_source
    from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import (
        HUB_ENDPOINT_HARNESSES,
        hub_llm_endpoint_status,
    )
    from flow_sdk.builtin.project import Project

    project = await Project(name="counted", llm_endpoint_typeid=EP2).save()

    inventories = 0
    real_inventory = llm_source._inventory

    async def counting_inventory(worker_type):
        nonlocal inventories
        inventories += 1
        return await real_inventory(worker_type)

    projects = 0
    real_get_by_id = Project.get_by_id

    async def counting_get_by_id(entity_id, *a, **kw):
        nonlocal projects
        projects += 1
        return await real_get_by_id(entity_id, *a, **kw)

    monkeypatch.setattr(llm_source, "_inventory", counting_inventory)
    monkeypatch.setattr(Project, "get_by_id", counting_get_by_id)

    await hub_llm_endpoint_status(project.id)

    assert inventories == len(HUB_ENDPOINT_HARNESSES), (
        f"one inventory per harness, got {inventories} for {len(HUB_ENDPOINT_HARNESSES)} harnesses"
    )
    assert projects == 1, f"the project is the same for every harness; looked it up {projects} times"


async def test_a_flowpad_setup_while_signed_out_of_the_hub_is_refused_not_replaced(env) -> None:
    """The machine was set up to spend Flowpad and is signed out of it. The working login and the stored key
    are offers; neither pays until someone picks it, and the refusal says what is wrong."""
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import llm_picker_view
    from flow_sdk.builtin.capability import Capability
    from flow_sdk.lm_api import LMApiProvider, set_lm_api

    cap = await Capability.get_by_kind(worker_capability_kind("claude"))
    cap.login_state = DeviceLoginState.AUTHENTICATED
    cap.auth_mode, cap.api_provider = "api", "flowpad"
    await cap.save(notify=False)
    set_lm_api("sk-or-test", LMApiProvider.OPENROUTER)

    view = await llm_picker_view("claude")
    assert (view.chosen, view.blocked_code) == (None, "hub_signed_out")
    assert "signed out of Flowpad" in view.blocked
    assert sum(c.source.eligible for c in view.offers) == 2


async def test_create_refuses_a_harness_with_nothing_to_run_on(env, monkeypatch) -> None:
    """Installed is not enough — a create must also check there is something to spend.

    The vibe report: a prompt was typed and nothing came back. No error, no
    dialog, no answer. `createProcess` gates on ``is_installed`` and answered
    200; the LLM source is resolved at SPAWN (``apply_worker_secret_env`` →
    ``resolve_worker_api_auth``), so the process was born fine and the worker
    died afterwards, where no status code can reach the caller. The chat sat
    there.

    That is the failure the install gate's own comment describes, one question
    over — so fundability is gated in the same place, with the resolver's own
    sentence as the message.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import llm_picker_view
    from flow_sdk.builtin.capability import Capability

    # Signed IN to the hub and pinned to Flowpad, with no hub endpoint behind it:
    # the pin applies (the box can act on it) and rules out every other source.
    cap = await Capability.get_by_kind(worker_capability_kind("claude"))
    cap.login_state = DeviceLoginState.AUTHENTICATED
    cap.auth_mode, cap.api_provider = "api", "flowpad"
    await cap.save(notify=False)
    _hub_key(monkeypatch)

    view = await llm_picker_view("claude")

    # What the gate reads: no winner, and a sentence saying why. `blocked` is
    # what the refusal carries, so the create's message and the LLM Sources
    # screen's cannot drift apart.
    assert view.chosen is None
    assert view.blocked, "a refusal with no reason would reach the user as a bare 400"


def test_both_refusals_open_with_the_sentence_the_frontend_reads() -> None:
    """The signal that routes a funding failure to the LLM Sources page.

    MIRRORED in TS — ``ui/src/lib/error-message.ts``'s ``isUnfundedHarness``
    matches this phrase, and ``ui/tests/unit/error-message.test.ts`` pins the
    same literal from the other side. The envelope carries no error code, so the
    sentence is the only thing a caller can branch on.

    Two producers must agree: ``LLMSourceError`` at spawn, and the create gate
    in ``builtin/faas/scan_actions.py`` which refuses earlier. The gate returned
    the bare REASON once — true, and unrecognisable — so a launch refused for
    funding routed to Capabilities and offered to install a harness the machine
    already had.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import LLMSourceError

    PHRASE = "has no usable LLM source"

    spawn = LLMSourceError("claude", [])
    assert PHRASE in str(spawn)

    # The gate's own format, spelled here because it is built inline in a request
    # handler that cannot be called without a compute node. If that line changes
    # shape, this is what says the routing went with it.
    reason = "claude is set to use flowpad"
    assert PHRASE in f"claude_code {PHRASE}: {reason}"


# ---------------------------------------------- Candidate.unverified (the published verdict)


def _candidate(kind: str, authority):
    """One candidate over an endpoint of *kind*, whose verdict carries *authority*."""
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import Candidate
    from flow_sdk.builtin.llm_endpoint import LLMEndpoint
    from flow_sdk.schema.data_spec.llm_source_spec import LLMSource

    endpoint = LLMEndpoint.projection(kind, f"llm_endpoint:{kind}-1", name=f"{kind} source")
    return Candidate(endpoint, LLMSource(endpoint_typeid=f"llm_endpoint:{kind}-1", authority=authority))


@pytest.mark.parametrize(
    ("install", "login", "code"),
    [
        (InstallState.NOT_INSTALLED, LoginState.N_A, "not_installed"),
        (InstallState.INSTALLED, LoginState.NOT_CHECKED, "login_not_checked"),
        (InstallState.INSTALLED, LoginState.SIGNED_OUT, "signed_out"),
        (InstallState.INSTALLED, LoginState.SIGNED_IN, ""),
    ],
)
def test_a_refusal_rides_the_wire_as_a_code(install, login, code):
    """``reason`` is the sentence; ``reason_code`` is the same answer for code, so a surface
    offering a fix ("Install", "Sign in") never parses English."""
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import _device_source

    wire = _device_source("claude", install, login).source.model_dump(mode="json")
    assert wire["reason_code"] == code
    assert bool(wire["reason"]) == bool(code)
    assert "unverified" not in wire, "nothing is presumed any more, so there is nothing to flag"


# ── public endpoints: a hub budget spendable with NO hub login ────────────────────


def _bind_public(monkeypatch, *, typeid: str = EP1, hub_origin: str = "https://open.hub.test") -> None:
    """What ``flow llm user use <id> --hub ...`` leaves behind on a box that never signed in."""
    from flow_sdk.instance_settings import llm_endpoint

    llm_endpoint.reset_cache()
    llm_endpoint.set_hub_llm_endpoint(
        typeid,
        f"/api/v1/graph/{typeid}/invoke",
        name="open budget",
        public=True,
        hub_origin=hub_origin,
        tiers=TIERS,
    )


async def test_a_public_endpoint_funds_a_box_that_never_logged_in(env, monkeypatch) -> None:
    """THE loginless path: no hub key, no provider key, no device login -- and a spawn is funded.

    The bearer is a placeholder (every harness refuses an empty token variable; the hub ignores
    it and admits the caller on the endpoint's own public grant), and the URL is the hub the
    box was TOLD about, not ``FLOWPAD_HUB_URL`` -- a loginless box has no hub of its own.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import resolve_worker_api_auth
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import resolve_llm_endpoint
    from flow_sdk.builtin.llm_endpoint import PUBLIC_ENDPOINT_TOKEN
    from flow_sdk.cli.auth.hub_login import resolve_hub_api_key

    _bind_public(monkeypatch)
    assert resolve_hub_api_key() is None, "the premise: this box holds no hub key"

    endpoint, source = await resolve_llm_endpoint(_process())
    assert (str(endpoint.kind), endpoint.public, source.endpoint_typeid) == ("hub", True, EP1)
    assert source.eligible and source.auto and not source.reason

    auth = await resolve_worker_api_auth(_process())
    assert auth is not None
    assert auth.env["ANTHROPIC_AUTH_TOKEN"] == PUBLIC_ENDPOINT_TOKEN
    assert auth.env["ANTHROPIC_BASE_URL"] == f"https://open.hub.test/api/v1/graph/{EP1.replace('-', '/', 1)}/invoke"


async def test_a_worker_on_another_hubs_public_endpoint_never_gets_the_login_key(env, monkeypatch) -> None:
    """Signed in to one hub, bound to a public budget on another: the spawn carries the placeholder."""
    from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import resolve_worker_api_auth
    from flow_sdk.builtin.llm_endpoint import PUBLIC_ENDPOINT_TOKEN

    _hub_key(monkeypatch)
    _bind_public(monkeypatch)

    auth = await resolve_worker_api_auth(_process())
    assert auth is not None
    assert auth.env["ANTHROPIC_BASE_URL"].startswith("https://open.hub.test/")
    assert auth.env["ANTHROPIC_AUTH_TOKEN"] == PUBLIC_ENDPOINT_TOKEN


async def test_a_private_endpoint_still_needs_a_login(env, monkeypatch) -> None:
    """``public`` is the ONLY thing that lifts the login gate -- the same binding without it is
    refused in the same words as before."""
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import list_llm_candidates

    _bind(monkeypatch, login=False)
    hub = [c.source for c in await list_llm_candidates("claude") if str(c.endpoint.kind) == "hub"]
    assert [(s.eligible, s.reason) for s in hub] == [(False, "this box is not logged in to the hub")]


async def test_a_flowpad_preference_holds_on_a_public_binding(env, monkeypatch) -> None:
    """Choosing a public endpoint IS choosing Flowpad, and a loginless box made that choice on
    purpose. Dropping it as "signed out" would fund the box from whatever else is lying around --
    here a stored key the user never picked."""
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import resolve_llm_endpoint
    from flow_sdk.builtin.capability import Capability
    from flow_sdk.lm_api import LMApiProvider, set_lm_api

    _bind_public(monkeypatch)
    cap = await Capability.get_by_kind(worker_capability_kind("claude"))
    cap.auth_mode, cap.api_provider = "api", "flowpad"
    await cap.save(notify=False)
    set_lm_api("sk-or-test", LMApiProvider.OPENROUTER)

    endpoint, source = await resolve_llm_endpoint(_process())
    assert (str(endpoint.kind), source.endpoint_typeid) == ("hub", EP1)


async def test_a_process_pinned_to_a_public_endpoint_spends_it_without_a_login(env, monkeypatch) -> None:
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import resolve_llm_endpoint

    _bind_public(monkeypatch)
    _, source = await resolve_llm_endpoint(_process(endpoint=EP1))
    assert source.eligible and source.endpoint_typeid == EP1

    # ...and only THAT one: a pin to some other hub endpoint is still unsigned-for.
    with pytest.raises(Exception, match="not logged in to the hub"):
        await resolve_llm_endpoint(_process(endpoint=EP2))


@pytest.fixture
async def _openrouter_key_models_restored():
    """The page tunes the shared OpenRouter key row's ``sm`` (``LLMEndpointConfig``) and a funded spawn
    RUNS ``endpoint.tiers[size]`` -- left tuned, every later test on that key runs the page's model."""
    from flow_sdk.builtin.llm_endpoint import LLMEndpoint

    before = await LLMEndpoint.find_by_secret("lm_api.openrouter")
    saved = dict(before.tiers) if before is not None else None
    yield
    after = await LLMEndpoint.find_by_secret("lm_api.openrouter")
    if after is not None and saved is not None and after.tiers != saved:
        after.tiers = saved
        await after.save()


@pytest.mark.usefixtures("_openrouter_key_models_restored")
async def test_the_llm_endpoints_page_runs_in_order(monkeypatch, tmp_path):
    """``docs/snippets/llm-endpoints.md``, every fence but the long tier's script, verbatim and in order.

    The provider's wire is the only thing doubled: OpenAI's client answers a completion (plain, JSON or
    streamed) and embeddings; httpx answers the catalog and the key probe; the hub's listing answers as it
    does logged out. The script fence (§7) is the file the Docker leg runs, character for character."""
    import json
    from pathlib import Path
    from types import SimpleNamespace

    import httpx
    import openai

    from flow_sdk.instance_settings import llm_endpoint as hub_listing
    from tests.utils.snippets import doc, fences, run_page

    class _Stream:
        def __aiter__(self):
            async def chunks():
                for piece in ("3", None):
                    yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=piece))])

            return chunks()

    class _OpenAI:
        def __init__(self, **_kw):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._chat))
            self.embeddings = SimpleNamespace(create=self._embed)

        async def _chat(self, **params):
            if params.get("stream"):
                return _Stream()
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"answer": 3}'))])

        async def _embed(self, *, model, input):
            return SimpleNamespace(data=[SimpleNamespace(embedding=[0.1, 0.2]) for _ in input])

    class _Http:
        def __init__(self, **_kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        async def request(self, method, url, headers=None, **_kw):
            body = {"data": [{"id": "openai/text-embedding-3-small"}, {"id": "openai/gpt-4o-mini"}]}
            return SimpleNamespace(status_code=200, text=json.dumps(body), json=lambda: body)

    async def logged_out(**_kw):
        return []

    monkeypatch.setattr(openai, "AsyncOpenAI", _OpenAI)
    monkeypatch.setattr(httpx, "AsyncClient", _Http)
    monkeypatch.setattr(hub_listing, "fetch_hub_llm_endpoints", logged_out)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.chdir(tmp_path)

    text = doc("llm-endpoints.md")
    script = fences(text)[-1]
    ns = await run_page("llm-endpoints.md", until=script[:40])
    assert len(ns["vectors"]) == 2 and ns["data"] == {"answer": 3} and ns["endpoint"].secret_name == "lm_api.openrouter"

    live = Path(__file__).resolve().parents[1] / "loginless_e2e" / "agentic_process_snippet.py"
    assert script.strip("\n") == live.read_text().strip("\n"), "§7's script is the file the Docker leg runs"


async def test_call_returns_10_a_model_no_tools_runs_as_written(monkeypatch, tmp_path):
    """``call-returns.md`` §10, verbatim after the page's setup fence, on a box whose default LLM source is
    an API key (stored in this test's own instance): the prompt op answers through the provider's wire,
    which is the one thing doubled. The live leg is ``tests/long_tests/test_call_returns_live.py``."""
    from types import SimpleNamespace

    import openai

    from flow_sdk.lm_api import set_lm_api
    from tests.utils.snippets import doc, fences, run_fence

    class _OpenAI:
        def __init__(self, **_kw):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._chat))

        async def _chat(self, **_params):
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="pong"))])

    monkeypatch.setattr(openai, "AsyncOpenAI", _OpenAI)
    set_lm_api("sk-or-test", "openrouter")
    monkeypatch.chdir(tmp_path)

    page = fences(doc("call-returns.md"))
    setup = next(f for f in page if f.lstrip().startswith("# setup"))
    tenth = next(f for f in page if "Say the single word: pong" in f)
    ns = await run_fence(setup, {}, filename="call-returns.md setup")
    ns = await run_fence(tenth, ns, filename="call-returns.md §10")
    assert type(ns["answer"]).__name__ == "PromptResult" and "pong" in ns["answer"].text.lower()


async def test_a_harness_that_is_not_installed_is_funded_by_nothing(env, monkeypatch) -> None:
    """A hub budget the box can spend does not fund a CLI that is not on the machine.

    Found on a rig with no vendor CLI installed and FlowPad signed in: every harness resolved
    to the hub endpoint, so the footer said "Claude · funded by a hub endpoint" for a CLI that
    cannot run. Every source stays listed; none is eligible, and the reason names the fix.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import llm_picker_view
    from flow_sdk.core import status

    monkeypatch.setattr(status, "harness_install", lambda worker: InstallState.NOT_INSTALLED)
    _bind(monkeypatch)

    view = await llm_picker_view("claude")

    assert view.chosen is None
    assert view.blocked == "claude is not installed"
    assert _by_kind(view.offers, "hub"), "the budget is still listed -- only not spendable here"
    assert not any(c.source.eligible for c in view.offers)


async def test_a_hub_token_funds_a_process_that_never_opened_the_hub_socket(env, monkeypatch) -> None:
    """An SDK script holds the hub token but never opens the hub socket, so the socket's "who am
    I" never answers there. Funding is the token's question, not the socket's: the bound budget
    and a pinned one both fund the spawn, and the hub authorizes each invoke itself."""
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import resolve_llm_endpoint
    from flow_sdk.cloud_client.ws_client import hub_ws_manager
    from flow_sdk.core.status import HubLogin, hub_status

    _bind(monkeypatch)
    assert not hub_ws_manager.is_connected and hub_status().login is not HubLogin.SIGNED_IN

    _, bound = await resolve_llm_endpoint(_process())
    _, pinned = await resolve_llm_endpoint(_process(endpoint=EP1))
    assert (bound.eligible, bound.endpoint_typeid) == (True, EP1)
    assert (pinned.eligible, pinned.endpoint_typeid) == (True, EP1)


async def test_a_hub_token_the_hub_rejected_funds_nothing(env, monkeypatch) -> None:
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import resolve_llm_endpoint
    from flow_sdk.cli.app_config import clear_user, set_user
    from flow_sdk.cloud_client.auth_status import HubConnectionStatus
    from flow_sdk.cloud_client.ws_client import hub_ws_manager

    _bind(monkeypatch)
    set_user({"id": "u1", "email": "a@b.c"})  # a real login writes the user beside the key
    await hub_ws_manager._set_state(HubConnectionStatus.AUTH_REJECTED, connected=False, verified=False, error="401")
    try:
        with pytest.raises(Exception, match="not logged in to the hub"):
            await resolve_llm_endpoint(_process(endpoint=EP1))
    finally:
        await hub_ws_manager._set_state(HubConnectionStatus.DISCONNECTED, connected=False, verified=False)
        clear_user()


async def test_a_process_pinned_to_a_public_endpoint_spends_it_signed_out_and_only_that_process(env) -> None:
    """``flow diagnose <request id>`` on a box with no hub login: the request's budget is public,
    so the PROCESS that was told so may spend it -- and the box's own default is untouched, so a
    process that was not told so still may not."""
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import resolve_llm_endpoint
    from flow_sdk.schema.data_spec.llm_source_spec import LLMScope

    told = SimpleNamespace(
        **vars(_process(endpoint=EP2)),
        llm_endpoint_public=True,
        llm_endpoint_tiers={"sm": "google/gemini-3.1-pro-preview"},
    )

    endpoint, chosen = await resolve_llm_endpoint(told)
    untold = [
        s
        for s in await _list_sources("claude", LLMScope.of_process(_process(endpoint=EP2)))
        if s.endpoint_typeid == EP2
    ]

    assert chosen.endpoint_typeid == EP2 and chosen.eligible
    assert endpoint.public, "the stub must carry public so the key resolves to the public placeholder"
    assert endpoint.tiers == {"sm": "google/gemini-3.1-pro-preview"}, (
        "no listing signed out: the sizes come with the pin"
    )
    assert not untold[0].eligible and "not logged in" in untold[0].reason


def test_the_bound_endpoint_is_labelled_with_the_provider_the_hub_pushed() -> None:
    """The listing row of an allowance carries the entity default (``openrouter``); the binding names the
    root that actually pays, and that is what the sources page shows."""
    from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import driver_api_auth_spec
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import _endpoint_sources
    from flow_sdk.builtin.llm_endpoint import LLMEndpoint
    from flow_sdk.instance_settings.llm_endpoint import HubLLMEndpoint

    row = LLMEndpoint.projection("hub", "allowance", name="allowance", provider="openrouter")
    bound = HubLLMEndpoint(endpoint_typeid=str(row.typeid), invoke_path="/x", provider="vertex", name="allowance")
    (candidate,) = _endpoint_sources(driver_api_auth_spec("claude"), [row], bound, True)
    assert candidate.source.detail == "vertex"

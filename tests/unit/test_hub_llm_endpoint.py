"""The hub ``LLMEndpoint`` binding on the box: settings, provider plumbing, and
the bind/unbind that flips the harnesses.

Isolation matches tests/unit/test_api_auth_binding.py: a temp FLOW_HOME + fresh
instance singleton + SOD_ENC_KEY so the credential store resolves headlessly.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import HUB_ENDPOINT_HARNESSES
from flow_sdk.cloud_client.hub_proxy import HubProxy
from tests.utils.harness_installed import harness_installed  # noqa: F401 — a fixture

pytestmark = [
    pytest.mark.timeout(30),
    pytest.mark.usefixtures("harness_installed"),
]  # do not increase timeout without approval

INVOKE_PATH = "/api/v1/graph/llm_endpoint/ep1/invoke"


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    for name in ("FLOW_HOME", "FLOW_INSTANCE", "SOD_ENC_KEY", "FLOWPAD_SKIP_DOTENV"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FLOW_HOME", str(tmp_path))
    monkeypatch.setenv("FLOW_INSTANCE", "hubendpointtest")
    monkeypatch.setenv("SOD_ENC_KEY", Fernet.generate_key().decode())
    from flow_sdk.config import default_service_config
    from flow_sdk.instance_settings import llm_endpoint, reset_instance_settings

    monkeypatch.setattr(default_service_config, "flowpad_hub_url", "https://hub.test")
    reset_instance_settings()
    llm_endpoint.reset_cache()
    yield
    llm_endpoint.clear_hub_llm_endpoint()
    llm_endpoint.reset_cache()
    reset_instance_settings()


async def _forget_probed_login_states() -> None:
    """Put the harnesses back to "nobody has asked".

    ``login_state`` used to be ``None`` ambiently, because the only thing that ever wrote it
    was the login modal's button. The startup sweep now RESOLVES it
    (``discovery._resolve_login_states``), and the suite shares one session DB — so a real
    probe run by any earlier test leaks a verdict into every later one. The tests below are
    about the UNPROBED box specifically, so they have to state that precondition instead of
    inheriting it.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.capability import Capability

    for worker in ("claude", "codex", "copilot", "opencode"):
        cap = await Capability.get_by_kind(worker_capability_kind(worker))
        if cap is not None and getattr(cap, "login_state", None) is not None:
            cap.login_state = None
            cap.login_message = None
            await cap.save(notify=False)


async def _reset_stored_choices() -> None:
    """Back to "no stated preference" for every harness -- the default ladder these tests pin."""
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.capability import Capability

    for worker in ("claude", "codex", "copilot", "opencode", "deepagents"):
        cap = await Capability.get_by_kind(worker_capability_kind(worker))
        if cap is not None and getattr(cap, "auth_mode", "device") != "device":
            cap.auth_mode = "device"
            cap.api_provider = None
            await cap.save(notify=False)


@pytest.fixture(autouse=True)
async def _reset_harness_auth_mode():
    # Clear on the way IN as well as out: the session DB is shared, so a login verdict or a
    # stored choice left by ANY earlier test file leaks into these otherwise.
    await _forget_probed_login_states()
    await _reset_stored_choices()
    yield
    await _forget_probed_login_states()
    await _reset_stored_choices()


@pytest.fixture(autouse=True)
def _status_facts(monkeypatch):
    """The STATUS facts funding reads, made deterministic (see test_llm_source_resolution):
    every CLI installed, a hub budget spendable exactly when a hub key is stored (the real rule,
    not faked), no spawn probe."""
    from flow_sdk.builtin.agentic_process.cli_drivers import llm_source
    from flow_sdk.core import status
    from flow_sdk.core.status import InstallState

    monkeypatch.setattr(status, "harness_install", lambda worker: InstallState.INSTALLED)

    async def no_probe(worker_type):
        return None

    monkeypatch.setattr(llm_source, "check_unchecked_login", no_probe)


def _bound(status: dict) -> str | None:
    """The bound endpoint's typeid, read from the funding record's ``binding`` object."""
    return (status.get("binding") or {}).get("endpoint_typeid")


def _login() -> None:
    """Both halves of a real hub login, because the box asks about both.

    ``cloud_login.complete_login`` writes the credential AND the user record (``set_user``), and
    sign-out clears the record. Writing only the credential produced a state the product never
    has -- ``resolve_hub_api_key`` answered a key while ``hub_auth_available`` / ``is_logged_in``
    said signed out -- so any gate built on the cheap predicate read these tests as logged out.
    """
    from flow_sdk.cli.app_config import set_user
    from flow_sdk.cli.auth.hub_login import set_api_key

    set_api_key("fp-hub-key")
    set_user({"id": "99999999-2222-4333-8444-555555555555", "email": "box@local.test"})


# ── settings ────────────────────────────────────────────────────────────────


def test_settings_round_trip(env) -> None:
    from flow_sdk.instance_settings import llm_endpoint

    assert llm_endpoint.get_hub_llm_endpoint() is None
    assert llm_endpoint.hub_llm_endpoint_invoke_url() is None

    bound = llm_endpoint.set_hub_llm_endpoint("llm_endpoint:ep1", INVOKE_PATH + "/", provider="openrouter", name="OR")
    assert bound.invoke_path == INVOKE_PATH  # trailing slash normalised
    assert llm_endpoint.get_hub_llm_endpoint() == bound
    # Absolute URL = hub ORIGIN (no /api/v1) + the full hub path.
    assert llm_endpoint.hub_llm_endpoint_invoke_url() == "https://hub.test" + INVOKE_PATH

    # Survives the memo being dropped: it is persisted, not in-memory only.
    llm_endpoint.reset_cache()
    assert llm_endpoint.get_hub_llm_endpoint() == bound

    assert llm_endpoint.clear_hub_llm_endpoint() is True
    assert llm_endpoint.get_hub_llm_endpoint() is None
    assert llm_endpoint.clear_hub_llm_endpoint() is False


def test_settings_reject_garbage(env) -> None:
    from flow_sdk.instance_settings import llm_endpoint

    with pytest.raises(ValueError):
        llm_endpoint.set_hub_llm_endpoint("", INVOKE_PATH)
    with pytest.raises(ValueError):
        llm_endpoint.set_hub_llm_endpoint("llm_endpoint:ep1", "https://evil.example/invoke")
    with pytest.raises(ValueError):
        llm_endpoint.set_hub_llm_endpoint("llm_endpoint:ep1", "graph/no-leading-slash")


# ── lm_api plumbing for the FLOWPAD provider ─────────────────────────────────


def test_get_lm_api_flowpad_is_hub_login_iff_bound(env) -> None:
    from flow_sdk.instance_settings import llm_endpoint
    from flow_sdk.lm_api import LMApiProvider, get_lm_api

    _login()
    assert get_lm_api(LMApiProvider.FLOWPAD) is None  # logged in, but unbound
    llm_endpoint.set_hub_llm_endpoint("llm_endpoint:ep1", INVOKE_PATH)
    assert get_lm_api(LMApiProvider.FLOWPAD) == "fp-hub-key"
    assert get_lm_api("flowpad") == "fp-hub-key"


def test_get_lm_api_flowpad_none_when_logged_out(env) -> None:
    from flow_sdk.cli.auth.hub_login import delete_api_key
    from flow_sdk.instance_settings import llm_endpoint
    from flow_sdk.lm_api import LMApiProvider, get_lm_api

    delete_api_key()
    llm_endpoint.set_hub_llm_endpoint("llm_endpoint:ep1", INVOKE_PATH)
    assert get_lm_api(LMApiProvider.FLOWPAD) is None


def test_set_lm_api_flowpad_is_refused(env) -> None:
    from flow_sdk.lm_api import LMApiProvider, set_lm_api

    with pytest.raises(ValueError):
        set_lm_api("anything", LMApiProvider.FLOWPAD)


async def test_delete_lm_api_flowpad_leaves_binding(env) -> None:
    from flow_sdk.instance_settings import llm_endpoint
    from flow_sdk.lm_api import LMApiProvider, delete_lm_api

    llm_endpoint.set_hub_llm_endpoint("llm_endpoint:ep1", INVOKE_PATH)
    await delete_lm_api(LMApiProvider.FLOWPAD)
    assert llm_endpoint.get_hub_llm_endpoint() is not None  # the hub owns unbinding


def test_list_lm_api_shows_managed_row_only_when_bound(env) -> None:
    from flow_sdk.cli.auth.hub_login import delete_api_key
    from flow_sdk.instance_settings import llm_endpoint
    from flow_sdk.lm_api import list_lm_api

    assert [r for r in list_lm_api() if r["provider"] == "flowpad"] == []

    _login()
    llm_endpoint.set_hub_llm_endpoint("llm_endpoint:ep1", INVOKE_PATH)
    rows = [r for r in list_lm_api() if r["provider"] == "flowpad"]
    assert rows == [
        {
            "provider": "flowpad",
            "configured": True,
            "created_at": None,
            "managed": True,
            "detail": "llm_endpoint:ep1",
            # Unnamed binding: the row still carries the key, empty.
            "name": "",
        }
    ]

    # Bound but logged out: listed, not configured.
    delete_api_key()
    (row,) = [r for r in list_lm_api() if r["provider"] == "flowpad"]
    assert row["configured"] is False and row["managed"] is True


async def test_validate_flowpad_unbound_needs_no_network(env) -> None:
    from flow_sdk.lm_api import LMApiProvider, validate_lm_api

    _login()
    # Unbound: no key at all for this provider.
    assert await validate_lm_api(LMApiProvider.FLOWPAD) == {"valid": False, "message": "No key configured"}
    # In-hand key but unbound: no probe target, no network.
    assert (await validate_lm_api(LMApiProvider.FLOWPAD, key="x"))["message"] == "No hub LLM endpoint bound"


def test_validate_and_models_resolvers_target_the_endpoint(env) -> None:
    from flow_sdk.cli.auth.lm_api_keys import _models_endpoint, _validate_endpoint
    from flow_sdk.instance_settings import llm_endpoint
    from flow_sdk.lm_api import LMApiProvider

    assert _validate_endpoint(LMApiProvider.FLOWPAD) is None
    assert _models_endpoint(LMApiProvider.FLOWPAD) is None
    llm_endpoint.set_hub_llm_endpoint("llm_endpoint:ep1", INVOKE_PATH)
    url, build_headers = _validate_endpoint(LMApiProvider.FLOWPAD)
    assert url == "https://hub.test" + INVOKE_PATH + "/v1/models"
    assert build_headers("k") == {"Authorization": "Bearer k"}
    assert _models_endpoint(LMApiProvider.FLOWPAD) == (url, True)
    # The static providers are untouched.
    assert _validate_endpoint(LMApiProvider.OPENROUTER)[0] == "https://openrouter.ai/api/v1/key"


# ── bind / unbind ────────────────────────────────────────────────────────────


async def _harness_states() -> dict[str, tuple[str, str | None]]:
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.capability import Capability

    out = {}
    for worker in ("claude", "codex", "copilot"):
        cap = await Capability.get_by_kind(worker_capability_kind(worker))
        out[worker] = (cap.auth_mode, cap.api_provider)
    return out


async def test_bind_offers_the_endpoint_without_rewriting_the_users_choice(env, monkeypatch) -> None:
    """Binding makes the endpoint available, and on a machine the hub runs the resolver takes it -- WITHOUT touching
    ``auth_mode``/``api_provider``.

    Binding used to force every hub-capable harness to ``(api, flowpad)`` on every workspace
    open, discarding whatever the user had chosen and keeping no record of it -- while
    ``Capability`` itself documents that seeding must never clobber those fields. It was a
    workaround for a resolver gate that no longer exists. The endpoint still wins here; it
    just wins by being resolved rather than by overwriting a preference.
    """
    from types import SimpleNamespace

    from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import resolve_worker_api_auth
    from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import (
        bind_hub_llm_endpoint,
        hub_llm_endpoint_status,
    )

    monkeypatch.setattr("flow_sdk.instance_settings.runtime.get_assigned_runtime", lambda: "sandbox")
    _login()
    status = await bind_hub_llm_endpoint(
        {
            "endpoint_typeid": "llm_endpoint:ep1",
            "invoke_path": INVOKE_PATH,
            "provider": "openrouter",
            "name": "OR",
            "tiers": {"sm": "anthropic/claude-haiku-5.5", "md": "anthropic/claude-sonnet-4.5"},
        }
    )
    assert _bound(status) == "llm_endpoint:ep1"
    assert status["binding"]["invoke_url"] == "https://hub.test" + INVOKE_PATH
    assert len(status["active_for"]) == len(HUB_ENDPOINT_HARNESSES)

    assert all(state == ("device", None) for state in (await _harness_states()).values()), (
        "binding must not rewrite the user's stored choice"
    )
    assert await hub_llm_endpoint_status() == status

    # The spawn asks the hub for the endpoint's models; here the hub answers the sizes it pushed.
    from flow_sdk.external_apis.llm.model_selection import EndpointModelConfig
    from flow_sdk.instance_settings import llm_endpoint as endpoint_settings

    async def model_config(endpoint_typeid, **_kwargs):
        return EndpointModelConfig(
            endpoint_typeid=endpoint_typeid, tiers={"sm": "anthropic/claude-haiku-5.5"},
            default_model=None, effective_default_model=None,
        )

    monkeypatch.setattr(endpoint_settings, "fetch_model_config", model_config)

    process = SimpleNamespace(driver=SimpleNamespace(name="claude"), cli_config={"model": "sm"})
    auth = await resolve_worker_api_auth(process)
    assert auth.env["ANTHROPIC_BASE_URL"] == "https://hub.test" + INVOKE_PATH
    assert auth.env["ANTHROPIC_AUTH_TOKEN"] == "fp-hub-key"
    assert auth.model_slug == "anthropic/claude-haiku-5.5", "the pushed binding's sizes reach the spawn"


async def test_bind_is_idempotent(env) -> None:
    from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import bind_hub_llm_endpoint

    _login()
    payload = {"endpoint_typeid": "llm_endpoint:ep1", "invoke_path": INVOKE_PATH}
    first = await bind_hub_llm_endpoint(payload)
    second = await bind_hub_llm_endpoint(payload)
    assert first == second


async def test_bind_requires_login(env) -> None:
    from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import (
        HubEndpointBindError,
        bind_hub_llm_endpoint,
    )
    from flow_sdk.cli.auth.hub_login import delete_api_key
    from flow_sdk.instance_settings import llm_endpoint

    delete_api_key()
    with pytest.raises(HubEndpointBindError) as exc:
        await bind_hub_llm_endpoint({"endpoint_typeid": "llm_endpoint:ep1", "invoke_path": INVOKE_PATH})
    assert exc.value.status_code == 409
    assert llm_endpoint.get_hub_llm_endpoint() is None  # nothing persisted
    assert all(state == ("device", None) for state in (await _harness_states()).values())


async def test_bind_rejects_malformed_payload(env) -> None:
    from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import (
        HubEndpointBindError,
        bind_hub_llm_endpoint,
    )

    _login()
    for payload in (
        {},
        {"endpoint_typeid": "x"},
        {"invoke_path": INVOKE_PATH},
        {"endpoint_typeid": "x", "invoke_path": "http://evil/"},
    ):
        with pytest.raises(HubEndpointBindError) as exc:
            await bind_hub_llm_endpoint(payload)
        assert exc.value.status_code == 400


async def test_unbind_withdraws_the_offer(env) -> None:
    """Unbinding removes the endpoint and the resolver falls back down the ladder on its own.

    There is no ``reverted`` list any more because there is nothing to revert: binding stopped
    writing to ``Capability``, so unbinding has nothing of the user's to put back.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import (
        bind_hub_llm_endpoint,
        unbind_hub_llm_endpoint,
    )
    from flow_sdk.instance_settings import llm_endpoint
    from flow_sdk.lm_api import LMApiProvider, get_lm_api

    _login()
    await bind_hub_llm_endpoint({"endpoint_typeid": "llm_endpoint:ep1", "invoke_path": INVOKE_PATH})
    result = await unbind_hub_llm_endpoint()
    assert result["was_bound"] is True
    assert "reverted" not in result, "nothing is reverted: binding never wrote to Capability"
    assert _bound(result) is None and result["active_for"] == []
    assert llm_endpoint.get_hub_llm_endpoint() is None
    assert get_lm_api(LMApiProvider.FLOWPAD) is None
    assert all(state == ("device", None) for state in (await _harness_states()).values())


async def test_unbind_leaves_other_api_providers_alone(env) -> None:
    """A harness the user put on OpenRouter is not touched by the hub unbinding."""
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_capability_kind
    from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import unbind_hub_llm_endpoint
    from flow_sdk.builtin.capability import Capability

    cap = await Capability.get_by_kind(worker_capability_kind("codex"))
    cap.auth_mode = "api"
    cap.api_provider = "openrouter"
    await cap.save(notify=False)

    result = await unbind_hub_llm_endpoint()
    assert result["was_bound"] is False
    assert (await _harness_states())["codex"] == ("api", "openrouter")


# ── the entity, and the list of what this user may spend ────────────────────


def test_the_entity_mirrors_a_hub_payload_and_ignores_what_it_does_not_model() -> None:
    """The hub serializes more than this projection declares (attribution, expansions). Taking only
    the mirrored fields is what lets the hub grow a field without breaking the picker."""
    from flow_sdk.builtin.llm_endpoint import LLMEndpoint

    fields = set(LLMEndpoint.model_fields)
    row = {
        "id": "11111111-2222-4333-8444-555555555555",
        "type": "llm_endpoint",
        "name": "bob's dollar",
        "provider": "openrouter",
        "enabled": True,
        "limits": {"cost_usd_total": 1.0},
        "filters": {"models_allow": ["openai/*"]},
        "credential_hint": "",
        # things the hub sends that this projection deliberately does not model
        "created_by": "user-99999999-2222-4333-8444-555555555555",
        "expand": {"roles": ["reader"]},
    }
    endpoint = LLMEndpoint(**{k: v for k, v in row.items() if k in fields})

    assert endpoint.name == "bob's dollar"
    assert endpoint.limits.cost_usd_total == 1.0
    assert endpoint.filters.models_allow == ["openai/*"]
    assert endpoint.invoke_path() == "/api/v1/graph/llm_endpoint/11111111-2222-4333-8444-555555555555/invoke"
    assert not endpoint.is_root, "no credential hint means it draws on something else"
    assert "sources" not in LLMEndpoint.model_fields, (
        "sources is a hub-side relationship since allocation moved to `allocate`; "
        "mirroring one here would be inventing state the box cannot know"
    )


async def test_fetch_is_empty_when_logged_out(env, monkeypatch) -> None:
    """A signed-out box has nothing to offer, and does not ASK before saying so.

    Answering ``[]`` was never the whole contract. Every surface that lists budgets drives this
    read on open, and while logged out each one used to reach the hub anyway: the hub answered
    ``401: Forbidden access``, ``client_hooks._on_response`` reported it verbatim, and the user
    got a "Cloud Request Failed" warning on an idle box -- with "hub errors suppressed" behind it
    once enough surfaces opened at once. So the call itself is what this pins.
    """
    from flow_sdk.instance_settings.llm_endpoint import fetch_hub_llm_endpoints

    async def _boom(*args, **kwargs):
        raise AssertionError("the hub must not be asked while logged out")

    monkeypatch.setattr(HubProxy, "try_call", staticmethod(_boom))

    assert await fetch_hub_llm_endpoints() == []


async def test_status_carries_what_the_user_may_spend(env) -> None:
    """The list rides the status the harness modal already polls, beside the pushed binding."""
    from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import hub_llm_endpoint_status

    status = await hub_llm_endpoint_status()
    assert status["available"] == [], "logged out: nothing to choose from, and no error"
    assert _bound(status) is None


async def test_the_hub_initiated_paths_answer_from_the_memo(env, monkeypatch) -> None:
    """bind/unbind are called BY the hub. Reaching back into it mid-request would make the hub's own
    call wait on a second hub call, so those paths answer from the memo and never open a client.

    (A refreshing read that fails falls back to the memo too — deliberately, so a hub blip does not
    empty the picker — which is why this counts client construction rather than comparing results.)
    """
    import flow_sdk.instance_settings.llm_endpoint as settings
    from flow_sdk.builtin.llm_endpoint import LLMEndpoint
    from flow_sdk.instance_settings import get_instance_settings

    _login()
    settings._list_cache[get_instance_settings().instance_name] = (
        0.0,  # fetched at the epoch: any TTL has long expired
        [LLMEndpoint(id="11111111-2222-4333-8444-555555555555", name="memo")],
    )
    opened: list[int] = []

    async def _no_network(*args, **kwargs):
        # ``try_call`` swallows its own transport errors and answers ``None``; a stub that
        # raised would be testing a failure mode the real chokepoint cannot produce.
        opened.append(1)
        return None

    # ``try_call`` is the chokepoint the fetch actually goes through; patching a hand-built
    # client would silently stop counting anything.
    monkeypatch.setattr(HubProxy, "try_call", staticmethod(_no_network))

    assert [e.name for e in await settings.fetch_hub_llm_endpoints(cached_only=True)] == ["memo"]
    assert opened == [], "cached_only must not call out"

    assert [e.name for e in await settings.fetch_hub_llm_endpoints()] == ["memo"], (
        "a failed refresh keeps the last good list rather than emptying the picker"
    )
    await asyncio.gather(*settings._inflight.values())  # the refresh runs behind the answer
    assert opened == [1, 1], "a refreshing read really does reach for the hub (scoped + catalog)"


async def test_the_listing_unions_the_catalog_so_the_global_root_is_offered(env, monkeypatch) -> None:
    """The seeded global root holds no role edge for anybody -- it is stamped
    ``authenticated_role: reader`` -- so the ACCESS-SCOPED type listing never returns it and only
    the un-scoped ``catalog`` action does. Reading one listing silently drops the single endpoint
    every signed-in user can always spend.
    """
    from flow_sdk.instance_settings.llm_endpoint import fetch_hub_llm_endpoints

    _login()
    mine = {"id": "11111111-2222-4333-8444-555555555555", "type": "llm_endpoint", "name": "my allocation"}
    globalroot = {"id": "7f1c9d2e-0000-4a00-8000-11e0e0e0e0e0", "type": "llm_endpoint", "name": "global"}
    asked: list[str | None] = []

    async def _hub_get(method, entity_type, entity_id=None, action=None, **kwargs):
        # THE SHAPES ARE NOT THE SAME, and that is the point of this test. Verified against a
        # live hub: the type listing answers an envelope dict, the ``catalog`` ACTION answers a
        # BARE LIST. A stub that returned dicts for both passed while the real union silently
        # dropped every catalog row.
        asked.append(action)
        if action is None:
            return {"data": [mine]}
        return [globalroot, mine]  # the catalog repeats rows the caller has a role on

    monkeypatch.setattr(HubProxy, "try_call", staticmethod(_hub_get))
    names = [e.name for e in await fetch_hub_llm_endpoints()]

    assert asked == [None, "catalog"], "the two listings, and nothing else -- `mine` rides the first"
    assert names == ["my allocation", "global"], f"expected the union, de-duplicated; got {names}"


async def test_the_listing_names_who_pays_not_the_entity_default(env, monkeypatch) -> None:
    """A chain row carries the entity-default ``provider`` (``openrouter``) whoever pays; the hub says
    who does in the permission expansion, and the listing shows that."""
    from flow_sdk.instance_settings.llm_endpoint import fetch_hub_llm_endpoints

    _login()
    row = {
        "id": "11111111-2222-4333-8444-555555555555",
        "type": "llm_endpoint",
        "name": "me default",
        "provider": "openrouter",
        "expand": {"roles": ["reader"], "root_provider": "vertex"},
    }
    plain = {
        "id": "66666666-2222-4333-8444-555555555555",
        "type": "llm_endpoint",
        "name": "plain",
        "provider": "openai",
    }

    async def _hub_get(method, entity_type, entity_id=None, action=None, **kwargs):
        return None if action == "catalog" else {"data": [row, plain]}

    monkeypatch.setattr(HubProxy, "try_call", staticmethod(_hub_get))
    assert {e.name: e.provider for e in await fetch_hub_llm_endpoints()} == {"me default": "vertex", "plain": "openai"}


async def test_a_failed_catalog_read_still_offers_the_scoped_rows(env, monkeypatch) -> None:
    """Losing the fallback is not a reason to answer with nothing."""
    from flow_sdk.instance_settings.llm_endpoint import fetch_hub_llm_endpoints

    _login()

    async def _hub_get(method, entity_type, entity_id=None, action=None, **kwargs):
        return (
            None if action == "catalog" else {"data": [{"id": "1" * 8 + "-2222-4333-8444-" + "5" * 12, "name": "mine"}]}
        )

    monkeypatch.setattr(HubProxy, "try_call", staticmethod(_hub_get))
    assert [e.name for e in await fetch_hub_llm_endpoints()] == ["mine"]


async def test_an_empty_scoped_listing_still_reads_the_catalog(env, monkeypatch) -> None:
    """A hub with nothing allocated to this user answers the type listing with ``{}`` -- no
    ``data`` key at all -- which is SUCCESS with zero rows, not a failure. Reading that as a
    failure returned early and never reached the catalog, so the one endpoint every signed-in
    user can spend went missing precisely when it was the only one they had. Observed on a
    live hub, which is why this shape is pinned.
    """
    from flow_sdk.instance_settings.llm_endpoint import fetch_hub_llm_endpoints

    _login()
    globalroot = {"id": "7f1c9d2e-0000-4a00-8000-11e0e0e0e0e0", "type": "llm_endpoint", "name": "global"}

    async def _hub_get(method, entity_type, entity_id=None, action=None, **kwargs):
        return {} if action is None else [globalroot]

    monkeypatch.setattr(HubProxy, "try_call", staticmethod(_hub_get))
    assert [e.name for e in await fetch_hub_llm_endpoints()] == ["global"]


async def test_a_failed_scoped_listing_keeps_the_last_good_list(env, monkeypatch) -> None:
    """``HubProxy.try_call`` answers ``None`` on failure -- the ONE shape that means "do not trust this"."""
    import flow_sdk.instance_settings.llm_endpoint as settings
    from flow_sdk.builtin.llm_endpoint import LLMEndpoint
    from flow_sdk.instance_settings import get_instance_settings

    _login()
    settings._list_cache[get_instance_settings().instance_name] = (
        0.0,
        [LLMEndpoint(id="11111111-2222-4333-8444-555555555555", name="memo")],
    )

    async def _hub_get(method, entity_type, entity_id=None, action=None, **kwargs):
        return None

    monkeypatch.setattr(HubProxy, "try_call", staticmethod(_hub_get))
    assert [e.name for e in await settings.fetch_hub_llm_endpoints()] == ["memo"]


async def test_status_refresh_preserves_a_runner_binding_absent_from_read_listings(env, monkeypatch) -> None:
    """Runner can invoke without Reader; refreshing readable rows cannot unbind it."""
    import time

    from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import hub_llm_endpoint_status
    from flow_sdk.core.capabilities import discovery
    from flow_sdk.core.status import refresh_status
    from flow_sdk.instance_settings import llm_endpoint

    _login()
    llm_endpoint.set_hub_llm_endpoint("llm_endpoint:ep1", INVOKE_PATH, provider="openrouter")
    llm_endpoint._list_cache[llm_endpoint.get_instance_settings().instance_name] = (time.monotonic(), [])

    async def no_discovery(*args, **kwargs):
        pass

    monkeypatch.setattr(discovery, "run_discovery", no_discovery)
    await refresh_status()
    status = await hub_llm_endpoint_status()
    assert _bound(status) == "llm_endpoint:ep1"
    assert status["active_for"]


async def test_a_refresh_keeps_a_binding_when_the_hub_could_not_be_reached(env, monkeypatch) -> None:
    """An unreachable listing cannot revoke the explicit binding."""
    from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import hub_llm_endpoint_status
    from flow_sdk.instance_settings import llm_endpoint

    _login()
    llm_endpoint.set_hub_llm_endpoint("llm_endpoint:ep1", INVOKE_PATH, provider="openrouter", name="OR")
    llm_endpoint.reset_cache()  # no listing has ever succeeded
    llm_endpoint.set_hub_llm_endpoint("llm_endpoint:ep1", INVOKE_PATH, provider="openrouter", name="OR")

    status = await hub_llm_endpoint_status()
    assert _bound(status) == "llm_endpoint:ep1"
    assert llm_endpoint.get_hub_llm_endpoint() is not None, "a binding was dropped on no evidence"


async def test_binding_an_endpoint_the_listing_has_not_heard_of_survives_the_bind(env, monkeypatch) -> None:
    """A fresh allocation remains bound before the readable listing has heard of it."""
    import time

    from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import bind_hub_llm_endpoint
    from flow_sdk.instance_settings import llm_endpoint

    _login()
    # A listing that succeeded and knows nothing about what is about to be pushed.
    llm_endpoint._list_cache[llm_endpoint.get_instance_settings().instance_name] = (time.monotonic(), [])

    status = await bind_hub_llm_endpoint(
        {
            "endpoint_typeid": "llm_endpoint:brand-new",
            "invoke_path": INVOKE_PATH,
            "provider": "openrouter",
            "name": "New",
        }
    )
    assert _bound(status) == "llm_endpoint:brand-new", "the bind erased its own binding"
    assert llm_endpoint.get_hub_llm_endpoint() is not None


async def test_a_listing_started_before_binding_cannot_revoke_that_binding(env, monkeypatch) -> None:
    """An older read may finish after the hub pushes a new budget into the box."""
    from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import hub_llm_endpoint_status
    from flow_sdk.instance_settings import llm_endpoint

    _login()

    async def listing(_method, _type, *, action=None, **kwargs):
        if action is None:
            # The request's snapshot precedes this push, but its response arrives afterward.
            llm_endpoint.set_hub_llm_endpoint("llm_endpoint:ep1", INVOKE_PATH, provider="openrouter")
        return []

    monkeypatch.setattr(HubProxy, "try_call", staticmethod(listing))
    assert await llm_endpoint.fetch_hub_llm_endpoints() == []
    status = await hub_llm_endpoint_status()
    assert status["active_for"], "a pre-binding response hid the newly assigned budget"


async def test_a_refused_listing_is_not_authoritative_absence(env, monkeypatch) -> None:
    """HTTP 200 FAIL is a failed read, never evidence that a budget was revoked."""
    import httpx

    from flow_sdk.instance_settings import llm_endpoint

    _login()
    llm_endpoint.set_hub_llm_endpoint("llm_endpoint:ep1", INVOKE_PATH, provider="openrouter")

    async def refused(*args, **kwargs):
        return httpx.Response(200, json={"status": "FAIL", "message": "read refused", "data": None})

    monkeypatch.setattr(HubProxy, "send", staticmethod(refused))
    assert await llm_endpoint.fetch_hub_llm_endpoints() == []
    assert llm_endpoint.get_instance_settings().instance_name not in llm_endpoint._list_cache


async def test_the_listing_says_which_budgets_this_person_may_only_spend(env, monkeypatch) -> None:
    """The scoped listing is read WITH the hub's permission expansion, and the answer is what tells
    BOTH answers ride that one expansion: ``allowed_actions`` -> ``can_administer``, and ``mine``
    -> ``is_mine``. One read, two facts, and neither derivable from the other.

    Here the hub sends only the first, which is what an older hub does. ``can_administer`` is still
    answered and ``is_mine`` stays None -- unanswered, never "no".
    """
    from flow_sdk.instance_settings.llm_endpoint import fetch_hub_llm_endpoints

    _login()
    given = {
        "id": "11111111-2222-4333-8444-555555555555",
        "type": "llm_endpoint",
        "name": "Alice +20",
        "expand": {"allowed_actions": ["read", "invoke"]},
    }
    administered = {
        "id": "22222222-2222-4333-8444-555555555555",
        "type": "llm_endpoint",
        "name": "Alice +1",
        "expand": {"allowed_actions": ["read", "invoke", "update", "delete"]},
    }
    globalroot = {"id": "7f1c9d2e-0000-4a00-8000-11e0e0e0e0e0", "type": "llm_endpoint", "name": "global"}
    params_seen: list[dict | None] = []

    async def _hub_get(method, entity_type, entity_id=None, action=None, **kwargs):
        params_seen.append(kwargs.get("params"))
        if action is None:
            return {"data": [given, administered]}
        return [globalroot]

    monkeypatch.setattr(HubProxy, "try_call", staticmethod(_hub_get))
    by_name = {e.name: e for e in await fetch_hub_llm_endpoints()}

    assert params_seen[0] == {"expand": "permissions"}, "the scoped listing must ask for permissions"
    assert params_seen[1] is None, "the catalog is asked WITHOUT them -- see below"
    assert all(e.is_mine is None for e in by_name.values()), "no `mine` in the expansion -> unanswered"
    assert by_name["Alice +20"].can_administer is False, "a reader holds it; it was handed to them"
    assert by_name["Alice +1"].can_administer is True, "an administrator's own allowance for somebody else"
    # NOT False. The catalog's root reaches every signed-in user through a stamp rather than a role
    # edge, so "cannot change it" there would read as "it was given to me" and put the shared pool
    # in everybody's personal list.
    assert by_name["global"].can_administer is None
    # And it survives `to_wire`, or the box would answer the UI with the field missing.
    assert by_name["Alice +20"].to_wire()["can_administer"] is False


async def test_the_listing_marks_the_callers_own_allowances_by_the_hubs_holder_edge(env, monkeypatch) -> None:
    """Whose allowance a row is lives in a ``partof`` edge the hub walks itself and answers as
    ``expand.mine``, on the SAME expansion that carries ``allowed_actions``. So the box makes no
    second read and joins nothing -- it copies the answer onto the row.

    The row that matters is ``mine``: an admin's OWN allowance under a team they administer, which
    ``can_administer`` alone gets exactly wrong. They may edit it, and it is still theirs."""
    from flow_sdk.instance_settings.llm_endpoint import fetch_hub_llm_endpoints

    _login()
    mine = {
        "id": "11111111-2222-4333-8444-555555555555",
        "type": "llm_endpoint",
        "name": "mine",
        "expand": {"allowed_actions": ["read", "update"], "mine": True},
    }
    theirs = {
        "id": "22222222-2222-4333-8444-555555555555",
        "type": "llm_endpoint",
        "name": "theirs",
        "expand": {"allowed_actions": ["read", "update"], "mine": False},
    }
    calls: list[tuple] = []

    async def _hub_get(method, entity_type, entity_id=None, action=None, **kwargs):
        calls.append((entity_type, action))
        if action is None:
            return {"data": [mine, theirs]}
        return []

    monkeypatch.setattr(HubProxy, "try_call", staticmethod(_hub_get))
    by_name = {e.name: e for e in await fetch_hub_llm_endpoints()}

    assert by_name["mine"].is_mine is True
    assert by_name["mine"].can_administer is True, "an admin may edit their own allowance; it is still theirs"
    assert by_name["theirs"].is_mine is False
    assert by_name["mine"].to_wire()["is_mine"] is True
    # The point of the change: two reads, not three, and neither of them is token_plan.
    assert calls == [("llm_endpoint", None), ("llm_endpoint", "catalog")], calls


async def test_the_callers_own_allowance_survives_the_real_hub_envelope(env, monkeypatch) -> None:
    """The same promise as above, read through the REAL ``HubProxy.try_call`` against a hub speaking HTTP.

    Kept pointed at a real socket after the answer moved onto the listing's own expansion, because
    the lesson that earned this test still holds: the fake ``HubProxy.try_call`` above returns whatever shape
    the test author imagined, and the envelope the real one strips is exactly where a reader goes
    wrong. If ``expand.mine`` ever stopped surviving the round trip, every row would lose its
    attribution and an admin -- who administers every row -- would be shown none of them.
    """
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from urllib.parse import urlparse

    from flow_sdk.cloud_client.transport.hub_http import close_hub_client
    from flow_sdk.config import default_service_config
    from flow_sdk.instance_settings.llm_endpoint import fetch_hub_llm_endpoints

    mine_id = "11111111-2222-4333-8444-555555555555"
    theirs_id = "22222222-2222-4333-8444-555555555555"
    answers = {
        "/api/v1/graph/llm_endpoint": [
            # Both rows are administered by the caller; only the first is THEIRS. That is the pair
            # `can_administer` alone cannot tell apart, carried on one expansion.
            {
                "id": mine_id,
                "type": "llm_endpoint",
                "name": "mine",
                "expand": {"allowed_actions": ["read", "update"], "mine": True},
            },
            {
                "id": theirs_id,
                "type": "llm_endpoint",
                "name": "theirs",
                "expand": {"allowed_actions": ["read", "update"], "mine": False},
            },
        ],
        "/api/v1/graph/llm_endpoint/catalog": [],
    }

    class _Hub(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 -- http.server's name
            data = answers.get(urlparse(self.path).path)
            body = json.dumps({"status": "SUCCESS", "message": "success", "data": data}).encode()
            self.send_response(200 if data is not None else 404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    hub = HTTPServer(("127.0.0.1", 0), _Hub)
    threading.Thread(target=hub.serve_forever, daemon=True).start()
    monkeypatch.setattr(default_service_config, "flowpad_hub_url", f"http://127.0.0.1:{hub.server_port}")
    _login()
    try:
        by_name = {e.name: e for e in await fetch_hub_llm_endpoints()}
    finally:
        await close_hub_client()
        hub.shutdown()

    assert set(by_name) == {"mine", "theirs"}, "the listing itself must come through"
    assert by_name["mine"].is_mine is True
    assert by_name["theirs"].is_mine is False


async def test_a_hub_that_sends_no_expansion_leaves_the_answer_unknown(env, monkeypatch) -> None:
    """An older hub, or a read that did not ask. Unknown is not "it was given to me": guessing
    ``False`` would turn every row on an administrator's screen into their own wallet."""
    from flow_sdk.instance_settings.llm_endpoint import fetch_hub_llm_endpoints

    _login()

    async def _hub_get(method, entity_type, entity_id=None, action=None, **kwargs):
        if action is None:
            return {"data": [{"id": "11111111-2222-4333-8444-555555555555", "name": "no expansion"}]}
        return []

    monkeypatch.setattr(HubProxy, "try_call", staticmethod(_hub_get))
    assert (await fetch_hub_llm_endpoints())[0].can_administer is None


# ── a PUBLIC binding: bound by id, with no hub login ──────────────────────────────


def test_a_public_binding_round_trips_with_the_hub_it_was_told_about(env) -> None:
    """``public`` and the origin live ON the binding: a loginless box has no listing to learn
    either from, and no hub of its own for ``FLOWPAD_HUB_URL`` to name."""
    from flow_sdk.instance_settings import llm_endpoint

    llm_endpoint.set_hub_llm_endpoint("llm_endpoint:ep1", INVOKE_PATH, public=True, hub_origin="https://open.hub/")
    llm_endpoint.reset_cache()  # force the read back off disk

    bound = llm_endpoint.get_hub_llm_endpoint()
    assert bound is not None and (bound.public, bound.hub_origin) == (True, "https://open.hub")
    assert llm_endpoint.public_binding("llm_endpoint:ep1") is bound
    assert llm_endpoint.public_binding("llm_endpoint:other") is None
    assert llm_endpoint.hub_llm_endpoint_invoke_url() == f"https://open.hub{INVOKE_PATH}"
    # The origin belongs to THAT endpoint; any other hub call still goes to this box's own hub.
    assert llm_endpoint.hub_origin("llm_endpoint:other") == llm_endpoint.hub_origin()


def test_a_pushed_binding_never_carries_an_origin(env) -> None:
    """Only a public binding may name its hub. A pushed one that did would pin a signed-in box
    to wherever it was first bound -- the very thing reading the origin at call time avoids."""
    from flow_sdk.instance_settings import llm_endpoint

    bound = llm_endpoint.set_hub_llm_endpoint("llm_endpoint:ep1", INVOKE_PATH, hub_origin="https://elsewhere")
    assert (bound.public, bound.hub_origin) == (False, "")
    with pytest.raises(ValueError, match="http"):
        llm_endpoint.set_hub_llm_endpoint("llm_endpoint:ep1", INVOKE_PATH, public=True, hub_origin="open.hub")


async def test_a_refresh_never_drops_a_public_binding(env, monkeypatch) -> None:
    """A public binding survives readable-list omission, just like a Runner-only binding.

    A listing is scoped to what the CALLER holds. A public endpoint is spendable precisely by
    people who hold nothing on it, so it is absent from every such listing by construction --
    and a box that signs in to some unrelated account must not lose the budget it runs on.
    """
    import time

    from flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding import hub_llm_endpoint_status
    from flow_sdk.instance_settings import llm_endpoint

    _login()
    llm_endpoint.set_hub_llm_endpoint("llm_endpoint:open", INVOKE_PATH, public=True, hub_origin="https://open.hub")
    llm_endpoint._list_cache[llm_endpoint.get_instance_settings().instance_name] = (time.monotonic() + 1, [])

    status = await hub_llm_endpoint_status()
    assert (_bound(status), status["binding"]["public"]) == ("llm_endpoint:open", True)
    assert llm_endpoint.get_hub_llm_endpoint() is not None


def test_binding_written_by_another_process_is_seen_without_a_restart(env):
    """The hub's push lands in ONE process on the box; the chat service is another. A deployed
    agent kept calling a deleted allocation (403) until its machine restarted, because this
    process's memo never re-read ``config.json``. Another process's write is simulated by
    writing the file straight through ``app_config``, past this process's memo."""
    import os

    from flow_sdk.cli import app_config
    from flow_sdk.instance_settings import llm_endpoint

    llm_endpoint.set_hub_llm_endpoint("llm_endpoint-old", "/api/v1/graph/llm_endpoint/old/invoke")
    assert llm_endpoint.get_hub_llm_endpoint().endpoint_typeid == "llm_endpoint-old"

    app_config.set_config(
        "hub_llm_endpoint",
        {"endpoint_typeid": "llm_endpoint-new", "invoke_path": "/api/v1/graph/llm_endpoint/new/invoke"},
    )
    path = app_config._config_file_path()
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))  # a coarse clock still moves

    bound = llm_endpoint.get_hub_llm_endpoint()
    assert bound.endpoint_typeid == "llm_endpoint-new"
    assert bound.invoke_path == "/api/v1/graph/llm_endpoint/new/invoke"

    app_config.set_config("hub_llm_endpoint", None)
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000))
    assert llm_endpoint.get_hub_llm_endpoint() is None


async def test_an_expired_memo_answers_without_waiting_on_the_hub(env, monkeypatch) -> None:
    """The hub's scoped listing takes seconds; an open after the 30s memo expired used to wait on it.
    The expired list answers now, one refresh runs behind it, and the next read gets the new list."""
    import flow_sdk.instance_settings.llm_endpoint as settings
    from flow_sdk.builtin.llm_endpoint import LLMEndpoint
    from flow_sdk.instance_settings import get_instance_settings

    _login()
    settings._list_cache[get_instance_settings().instance_name] = (
        0.0,
        [LLMEndpoint(id="11111111-2222-4333-8444-555555555555", name="memo")],
    )
    release = asyncio.Event()
    reads: list[str] = []

    async def _slow_hub(method, entity, *args, action=None, **kwargs):
        reads.append(action or "list")
        await release.wait()
        return [] if action == "catalog" else {"data": [{"id": "22222222-3333-4444-8555-666666666666", "name": "fresh"}]}

    monkeypatch.setattr(HubProxy, "try_call", staticmethod(_slow_hub))

    first, second = await asyncio.gather(settings.fetch_hub_llm_endpoints(), settings.fetch_hub_llm_endpoints())
    assert [e.name for e in first] == [e.name for e in second] == ["memo"]
    await asyncio.sleep(0)
    assert sorted(reads) == ["catalog", "list"], "one refresh, both reads at once"
    release.set()
    await asyncio.gather(*settings._inflight.values())
    assert [e.name for e in await settings.fetch_hub_llm_endpoints()] == ["fresh"]

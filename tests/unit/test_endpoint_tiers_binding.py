"""An LLM endpoint declares the model each size runs; a funded spawn runs exactly that.

``binding_for_candidate`` -> ``api_auth._slug_for``: a size (``sm``/``md``/``lg``, a harness's own word
for one, or nothing -> endpoint default -> sm) reads ``endpoint.tiers`` (which may also
declare custom names beside the sizes); a size the endpoint does not declare is refused in words; anything else is a
named model and runs as named. Isolation copies tests/unit/test_api_auth_binding.py.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from tests.utils.harness_installed import harness_installed  # noqa: F401 — a fixture

pytestmark = pytest.mark.usefixtures("harness_installed")

TIERS = {"sm": "vendor/small-1", "md": "vendor/medium-2", "lg": "vendor/large-3"}


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    for name in ("FLOW_HOME", "FLOW_INSTANCE", "SOD_ENC_KEY", "FLOWPAD_SKIP_DOTENV"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FLOW_HOME", str(tmp_path))
    monkeypatch.setenv("FLOW_INSTANCE", "endpointtiers")
    monkeypatch.setenv("SOD_ENC_KEY", Fernet.generate_key().decode())
    from flow_sdk.instance_settings import reset_instance_settings

    reset_instance_settings()
    from tests.utils.hub_proxy_fake import FakeHub

    yield FakeHub().install_model_config_transport(monkeypatch)
    reset_instance_settings()


def _candidate(models: dict):
    """A hub endpoint declaring *models*, already chosen to fund the spawn."""
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import Candidate
    from flow_sdk.builtin.llm_endpoint import LLMEndpoint
    from flow_sdk.cli.auth.hub_login import set_api_key
    from flow_sdk.schema.data_spec.llm_source_spec import LLMSource, LLMSourceAuthority

    set_api_key("fp-hub-key")
    endpoint = LLMEndpoint.projection("hub", "tiers-ep", name="Tiers", provider="openrouter", tiers=dict(models))
    source = LLMSource(
        endpoint_typeid=str(endpoint.typeid),
        name=endpoint.name,
        rank=0,
        eligible=True,
        auto=True,
        authority=LLMSourceAuthority.CACHED,
    )
    return Candidate(endpoint, source)


async def _bind(hub, worker: str, tier: str | None, models: dict = TIERS, *, default=None):
    from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import binding_for_candidate

    candidate = _candidate(models)
    hub.on("GET", "llm_endpoint", action="model-config", answer={
        "endpoint_typeid": candidate.source.endpoint_typeid, "tiers": models,
        "default_model": default, "effective_default_model": models.get(default or "sm"),
    })
    return await binding_for_candidate(worker, candidate, tier=tier)


def _claude_env(auth) -> dict:
    """The env a claude spawn with no argv (the prompt surface) gets: the slug rides ``ANTHROPIC_MODEL``."""
    from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import CLAUDE_API_AUTH_SPEC, _prompt_env

    return _prompt_env(CLAUDE_API_AUTH_SPEC, auth)


async def test_no_tier_runs_the_endpoints_sm_slug(env) -> None:
    auth = await _bind(env, "claude", None)
    assert _claude_env(auth)["ANTHROPIC_MODEL"] == TIERS["sm"]
    assert auth.model_slug == TIERS["sm"]


@pytest.mark.parametrize("request_model", [None, "na"])
async def test_the_endpoint_default_overrides_the_instance_preference(env, request_model) -> None:
    from flow_sdk.preferences import PREF_LLM_DEFAULT_SIZE, write_instance_pref

    assert write_instance_pref(PREF_LLM_DEFAULT_SIZE, "sm")
    auth = await _bind(env, "claude", request_model, default="lg")
    assert _claude_env(auth)["ANTHROPIC_MODEL"] == TIERS["lg"]


async def test_a_size_reads_that_size(env) -> None:
    auth = await _bind(env, "claude", "lg")
    assert auth.model_slug == TIERS["lg"]


async def test_claudes_own_size_word_is_a_size(env) -> None:
    auth = await _bind(env, "claude", "haiku")
    assert auth.model_slug == TIERS["sm"]


async def test_a_size_the_endpoint_does_not_declare_is_refused_in_words(env) -> None:
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import WorkerSpawnError

    with pytest.raises(WorkerSpawnError, match="No text-generation model is configured for 'lg'"):
        await _bind(env, "claude", "lg", models={"sm": TIERS["sm"], "md": TIERS["md"]})


async def test_no_size_asked_and_none_declared_says_the_endpoint_declares_none(env) -> None:
    """Nobody asked for a size (the default one runs): the endpoint is what is missing, not a mismatch."""
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import WorkerSpawnError

    with pytest.raises(WorkerSpawnError, match="no available default text-generation model"):
        await _bind(env, "claude", None, models={"md": TIERS["md"]})


async def test_a_named_model_passes_through(env) -> None:
    auth = await _bind(env, "claude", "someone/their-model-9")
    assert auth.model_slug == "someone/their-model-9"


async def test_opencode_spells_the_slug_with_its_provider_prefix(env) -> None:
    auth = await _bind(env, "opencode", "md")
    assert auth.model_slug == f"openrouter/{TIERS['md']}"
    # Already prefixed: not doubled.
    auth = await _bind(env, "opencode", "md", models={"md": "openrouter/vendor/medium-2"})
    assert auth.model_slug == "openrouter/vendor/medium-2"


async def test_a_custom_name_the_endpoint_declares_runs_its_model(env) -> None:
    models = {**TIERS, "coding": "vendor/coder-7"}
    assert (await _bind(env, "claude", "coding", models=models)).model_slug == "vendor/coder-7"
    assert (await _bind(env, "claude", "sm", models=models)).model_slug == TIERS["sm"], "sizes are unaffected"


def test_row_tiers_prefer_the_chain_expansion() -> None:
    from flow_sdk.instance_settings.llm_endpoint import _row_tiers

    row = {"tiers": {"sm": "own/sm"}, "expand": {"tiers": {"sm": "chain/sm", "md": "chain/md", "lg": None}}}
    assert _row_tiers(row) == {"sm": "chain/sm", "md": "chain/md"}


def test_row_tiers_fall_back_to_the_rows_own_and_drop_empty() -> None:
    from flow_sdk.instance_settings.llm_endpoint import _row_tiers

    assert _row_tiers({"tiers": {"sm": "own/sm", "md": None, "lg": ""}}) == {"sm": "own/sm"}
    assert _row_tiers({"expand": {}, "tiers": {"lg": "own/lg"}}) == {"lg": "own/lg"}
    assert _row_tiers({}) == {}


def test_can_allocate_is_the_hubs_allocate_permission_not_update() -> None:
    """A holder may carve a sub-budget from their own allowance without being able to change it."""
    from flow_sdk.instance_settings.llm_endpoint import _allows

    holder = {"expand": {"allowed_actions": ["read", "invoke", "allocate", "history"]}}
    spender = {"expand": {"allowed_actions": ["read", "invoke"]}}
    assert (_allows(holder, "allocate"), _allows(holder, "update")) == (True, False)
    assert _allows(spender, "allocate") is False
    assert _allows({}, "allocate") is None  # no expansion: unknown, not "no"

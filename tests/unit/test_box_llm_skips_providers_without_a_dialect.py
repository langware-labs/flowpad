"""A prompt op is an API call: the box's LLM source for it must be a provider that has an API dialect.

A stored source of a provider with no dialect ranked first and was picked, then the call failed with
"unknown LLM provider". (That provider was Vertex until it got a dialect of its own.)
A hub endpoint that names no provider still has a dialect (``openrouter``), so it stays a valid source.
"""

from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from flow_sdk.builtin.llm_endpoint import PUBLIC_ENDPOINT_TOKEN, LLMEndpoint
from flow_sdk.core.compute_op import runner


def _rank(monkeypatch, *endpoints):
    from flow_sdk.builtin.agentic_process.cli_drivers import llm_source

    async def candidates(_worker):
        return [SimpleNamespace(endpoint=endpoint) for endpoint in endpoints]

    monkeypatch.setattr(llm_source, "list_llm_candidates", candidates)
    monkeypatch.setattr(llm_source, "pick_llm_candidate", lambda cs: cs[0] if cs else None)


@pytest.mark.asyncio
async def test_a_source_without_an_api_dialect_is_not_the_box_llm(monkeypatch):
    _rank(monkeypatch, LLMEndpoint(provider="bedrock"), LLMEndpoint(provider="openrouter"))
    chosen = await runner._box_llm()
    assert chosen is not None and chosen.provider == "openrouter"


@pytest.mark.asyncio
async def test_a_hub_endpoint_with_an_empty_provider_is_not_dropped(monkeypatch):
    hub_endpoint = LLMEndpoint(id="11111111-2222-4333-8444-555555555555", name="team budget")
    _rank(monkeypatch, hub_endpoint)
    assert await runner._box_llm() is hub_endpoint


def test_hub_stub_preserves_real_hub_endpoint_id():
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import _hub_stub

    real_id = "9f873177-17ba-4aa3-9c8d-96550dc1a538"
    typeid = f"llm_endpoint-{real_id}"
    stub = _hub_stub(typeid, name="team budget", provider="openrouter")
    assert stub.id == real_id
    assert str(stub.typeid) == typeid
    assert stub.invoke_path() == f"/api/v1/graph/llm_endpoint/{real_id}/invoke"

    # Non-TypeId synthetic keys still fall back to a deterministic projection.
    a = _hub_stub("llm_endpoint:synthetic", name="synthetic")
    b = _hub_stub("llm_endpoint:synthetic", name="synthetic")
    assert a.id == b.id


# flowpad:capsule tag
# version: 1
# data:
#   tags:
#     breadcrumb.test.hub_endpoint_call.rules: FAILING? read this tag's rules before
#       touching which endpoint a prompt op picks or which key signs a hub call
# flowpad:endcapsule tag
@pytest.mark.parametrize("signed_in_by", ["login", "cloud_api_key"])
def test_hub_invoke_url_uses_public_binding_origin(monkeypatch, tmp_path, signed_in_by):
    """A public binding may name another hub. The call goes there, and this box's own hub key does not:
    it signs only calls to the hub that issued it, under either of that hub's addresses."""
    from flow_sdk.cli.auth.hub_login import resolve_hub_api_key, set_api_key
    from flow_sdk.cli.auth.lm_api_keys import get_lm_api
    from flow_sdk.config import default_service_config
    from flow_sdk.instance_settings import llm_endpoint as bound_settings
    from flow_sdk.instance_settings import reset_instance_settings

    monkeypatch.setenv("FLOW_HOME", str(tmp_path))
    monkeypatch.setenv("FLOW_INSTANCE", "boxllm-public-origin")
    monkeypatch.setenv("SOD_ENC_KEY", Fernet.generate_key().decode())
    monkeypatch.delenv("FLOWPAD_HUB_WEB_URL", raising=False)
    monkeypatch.delenv("FLOWPAD_CLOUD_API_KEY", raising=False)
    if signed_in_by == "cloud_api_key":
        monkeypatch.setenv("FLOWPAD_CLOUD_API_KEY", "fp-own-hub-key")
    monkeypatch.setattr(default_service_config, "flowpad_hub_url", "https://own.hub.test")
    reset_instance_settings()
    try:
        real_id = "22222222-2222-4333-8444-555555555555"
        typeid = f"llm_endpoint-{real_id}"
        bound_settings.set_hub_llm_endpoint(
            typeid,
            f"/api/v1/graph/llm_endpoint/{real_id}/invoke",
            provider="vertex",
            name="public budget",
            public=True,
            hub_origin="http://127.0.0.1:19999",
        )
        ep = LLMEndpoint(id=real_id, kind="hub", provider="vertex", public=True)
        assert ep._hub_invoke_url() == f"http://127.0.0.1:19999/api/v1/graph/llm_endpoint/{real_id}/invoke"

        if signed_in_by == "login":
            set_api_key("fp-own-hub-key")
        assert resolve_hub_api_key() == "fp-own-hub-key", "the premise: this box is signed in to its own hub"
        assert ep.resolve_api_key() == PUBLIC_ENDPOINT_TOKEN
        assert get_lm_api("flowpad") is None, "the key probe and the model list ask the bound hub too"

        own = LLMEndpoint(id="44444444-2222-4333-8444-555555555555", kind="hub", provider="openrouter")
        assert own.resolve_api_key() == "fp-own-hub-key"
        monkeypatch.setenv("FLOWPAD_HUB_WEB_URL", "https://web.own.hub.test")
        assert own._hub_invoke_url().startswith("https://web.own.hub.test/")
        assert own.resolve_api_key() == "fp-own-hub-key"
        assert ep.resolve_api_key() == PUBLIC_ENDPOINT_TOKEN
    finally:
        bound_settings.clear_hub_llm_endpoint()
        bound_settings.reset_cache()
        reset_instance_settings()


@pytest.mark.asyncio
async def test_box_llm_skips_hub_candidate_without_resolvable_credential(monkeypatch):
    from flow_sdk.builtin.agentic_process.cli_drivers import llm_source
    from flow_sdk.builtin.agentic_process.cli_drivers.llm_source import Candidate, _hub_stub
    from flow_sdk.schema.data_spec.llm_source_spec import LLMSource

    real_id = "33333333-2222-4333-8444-555555555555"
    typeid = f"llm_endpoint-{real_id}"
    hub_ep = _hub_stub(typeid, name="team budget", provider="openrouter")
    fallback_ep = LLMEndpoint(provider="openrouter", api_key="sk-or-test")
    candidates_list = [
        Candidate(hub_ep, LLMSource(endpoint_typeid=typeid, name="team budget", eligible=True, auto=True)),
        Candidate(fallback_ep, LLMSource(endpoint_typeid=str(fallback_ep.typeid), name="openrouter", eligible=True, auto=True)),
    ]

    async def fake_candidates(_worker):
        return candidates_list

    monkeypatch.setattr(llm_source, "list_llm_candidates", fake_candidates)
    monkeypatch.setenv("FLOWPAD_HUB_URL", "https://hub.example")
    monkeypatch.setattr("flow_sdk.cli.auth.hub_login.resolve_hub_api_key", lambda: None)

    chosen = await runner._box_llm()
    assert chosen is fallback_ep

    # With only the unreadable private hub candidate, _box_llm() returns None.
    candidates_list.pop()
    assert await runner._box_llm() is None

    # Once a hub key resolves (or the hub endpoint is public), _box_llm() picks it with its real id.
    monkeypatch.setattr("flow_sdk.cli.auth.hub_login.resolve_hub_api_key", lambda: "fp-hub-token")
    chosen = await runner._box_llm()
    assert chosen is hub_ep
    assert chosen.id == real_id

    monkeypatch.setattr("flow_sdk.cli.auth.hub_login.resolve_hub_api_key", lambda: None)
    public_ep = _hub_stub(typeid, name="public budget", provider="openrouter", public=True)
    candidates_list[:] = [
        Candidate(public_ep, LLMSource(endpoint_typeid=typeid, name="public budget", eligible=True, auto=True)),
    ]
    chosen = await runner._box_llm()
    assert chosen is public_ep
    assert chosen.id == real_id


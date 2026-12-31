"""Size selection at the real resolver/CLI seams traced during the live RCA."""
import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import _slug_for, driver_api_auth_spec
from flow_sdk.builtin.agentic_process.cli_drivers.claude.cli import ClaudeAgentOptions
from flow_sdk.builtin.agentic_process.cli_drivers.codex.cli import CodexAgentOptions
from flow_sdk.builtin.agentic_process.cli_drivers.copilot.cli import CopilotAgentOptions
from flow_sdk.builtin.agentic_process.cli_drivers.deepagents.cli import DeepAgentsAgentOptions
from flow_sdk.builtin.agentic_process.cli_drivers.opencode.cli import OpenCodeAgentOptions
from flow_sdk.flowpad_types.vendors import vendor_for
from flow_sdk.schema.data_spec.llm_source_spec import LLMSource

OPTIONS = dict(claude=ClaudeAgentOptions, codex=CodexAgentOptions,
               copilot=CopilotAgentOptions, opencode=OpenCodeAgentOptions,
               deepagents=DeepAgentsAgentOptions)
SIZES = ("sm", "md", "lg")


def _model_flags(argv):
    return tuple(argv[i + 1] for i, flag in enumerate(argv[:-1]) if flag in ("--model", "-m"))


@pytest.mark.parametrize("worker", OPTIONS)
@pytest.mark.parametrize("model", [None, "na"])
def test_unconfigured_worker_leaves_model_and_reasoning_unset(worker, model):
    argv = OPTIONS[worker](session_id=str(mint_uuid()), model=model)._emit_flags()
    assert not _model_flags(argv)
    assert "--effort" not in argv and "--variant" not in argv
    assert not any(flag.startswith("model_reasoning_effort=") for flag in argv)


@pytest.mark.parametrize("worker", ["codex", "claude", "copilot", "opencode"])
@pytest.mark.parametrize(("request_model", "preference", "expected"), [
    (None, None, None),
    ("na", "md", None),
    (None, "md", "mapped-medium"),
    ("md", "na", "mapped-medium"),
    ("chosen", "md", "chosen"),
])
async def test_device_launch_policy(monkeypatch, worker, request_model, preference, expected):
    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.builtin.agentic_process.cli_drivers import api_auth, device_endpoints, llm_source
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import AgenticContext
    from flow_sdk.builtin.llm_endpoint import LLMEndpoint

    endpoint = LLMEndpoint.device_projection(worker)

    async def device(process):
        return llm_source.Candidate(endpoint, LLMSource(endpoint_typeid=str(endpoint.typeid)))

    async def tiers(worker_type):
        assert expected is not None, "delegation must bypass device mappings"
        return {"md": "mapped-medium"}

    monkeypatch.setattr(llm_source, "resolve_llm_endpoint", device)
    monkeypatch.setattr(device_endpoints, "device_tiers", tiers)
    monkeypatch.setattr(api_auth, "read_instance_pref", lambda key, default: preference or default)
    process = AgenticProcess(worker_type=vendor_for(worker).worker_type, cli_config={"model": request_model})
    cmd = OPTIONS[worker](model=request_model)
    await api_auth.apply_api_model_to_options(cmd, process, prepare_launch=True)
    binding = process.__dict__["_prepared_api_auth"]
    assert not binding.env and not binding.config_overrides and not binding.provider_options
    assert _model_flags(cmd._emit_flags()) == ((expected,) if expected else ())
    context = AgenticContext(model=request_model)
    process.__dict__["_spawn_api_auth"] = await api_auth.resolve_worker_api_auth(process, include_device=True)
    await api_auth.stamp_api_model(context, process)
    assert context.model == expected
    assert process.cli_config == {"model": request_model}


def test_native_sizes_emit_distinct_model_choices():
    choices = {}
    for size in SIZES:
        argv = ClaudeAgentOptions(model=size)._emit_flags()
        choices[size] = _model_flags(argv)
    assert all(choices.values()), f"Size request dropped: {choices}"
    assert len(set(choices.values())) == len(SIZES), choices


@pytest.mark.parametrize("worker", OPTIONS)
def test_distinct_endpoint_sizes_reach_worker_model_flags(worker):
    # Declared endpoint inputs, not a claim about the current budget's tier map.
    tiers = dict(zip(SIZES, ("anthropic/claude-haiku-5.5",
                            "anthropic/claude-sonnet-5.5", "anthropic/claude-opus-5.5")))
    source = LLMSource(endpoint_typeid=f"llm_endpoint-{mint_uuid()}")
    spec = driver_api_auth_spec(worker)
    choices = []
    for size in SIZES:
        selected = _slug_for(worker, spec, tiers, source, size)
        argv = OPTIONS[worker](model=selected, session_id=str(mint_uuid()))._emit_flags()
        emitted = _model_flags(argv)
        assert emitted == (spec.slug_prefix + tiers[size],)
        choices.extend(emitted)
    assert len(set(choices)) == len(SIZES)


@pytest.mark.parametrize("worker", ["codex", "copilot"])
async def test_configured_device_sizes_reach_native_flags(worker):
    """The sizes set on the device login's own endpoint row are what a device spawn runs."""
    from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import binding_for_candidate
    from flow_sdk.builtin.agentic_process.cli_drivers.device_endpoints import configure_device
    from flow_sdk.builtin.llm_endpoint import LLMEndpoint
    row = await LLMEndpoint.ensure_device(worker)
    original = dict(row.tiers)
    tiers = dict(zip(SIZES, ("small-model", "medium-model", "large-model")))
    endpoint = LLMEndpoint.device_projection(worker)
    assert endpoint.id == row.id, "the stored row and the picker's device source are one typeid"
    candidate = (endpoint, LLMSource(endpoint_typeid=str(endpoint.typeid)))
    try:
        await configure_device(worker, tiers)
        for tier in SIZES:
            auth = await binding_for_candidate(worker, candidate, tier=tier)
            argv = OPTIONS[worker](model=auth.model_slug)._emit_flags()
            assert _model_flags(argv) == (tiers[tier],)
    finally:
        await configure_device(worker, original)


@pytest.mark.parametrize("worker", ["codex", "copilot"])
async def test_unmapped_device_size_is_refused_before_spawn(worker):
    from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import binding_for_candidate
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import WorkerSpawnError
    from flow_sdk.builtin.agentic_process.cli_drivers.device_endpoints import configure_device
    from flow_sdk.builtin.llm_endpoint import LLMEndpoint
    row = await LLMEndpoint.ensure_device(worker)
    original = dict(row.tiers)
    endpoint = LLMEndpoint.device_projection(worker)
    candidate = (endpoint, LLMSource(endpoint_typeid=str(endpoint.typeid)))
    try:
        await configure_device(worker, {})
        with pytest.raises(WorkerSpawnError, match="has no device mapping"):
            await binding_for_candidate(worker, candidate, tier="sm")
        assert await binding_for_candidate(worker, candidate) is None
    finally:
        await configure_device(worker, original)


@pytest.mark.parametrize(("last_model", "expected"), [
    ("anthropic/claude-opus-5.5", ("opus",)),       # what a budget ran: the login refuses this name
    ("google/gemini-3-pro", ("default",)),          # no Claude size in it
    ("claude-opus-5-5", ()),                        # Anthropic's own name: the CLI restores it itself
])
async def test_a_session_back_on_the_login_does_not_resume_the_budgets_model(monkeypatch, tmp_path, last_model, expected):
    """2026-12-31: after a login came back, sessions a budget had run failed with "issue with the selected
    model (anthropic/claude-opus-5.5)": with no ``--model``, Claude restores the session's own last one."""
    import json

    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.builtin.agentic_process.cli_drivers import api_auth, llm_source
    from flow_sdk.builtin.agentic_process.cli_drivers.claude.driver import ClaudeDriver
    from flow_sdk.builtin.llm_endpoint import LLMEndpoint

    transcript = tmp_path / "session.jsonl"
    transcript.write_text(json.dumps({"type": "assistant", "message": {"model": last_model}}) + "\n")
    endpoint = LLMEndpoint.device_projection("claude")

    async def device(process):
        return llm_source.Candidate(endpoint, LLMSource(endpoint_typeid=str(endpoint.typeid)))

    monkeypatch.setattr(llm_source, "resolve_llm_endpoint", device)
    monkeypatch.setattr(ClaudeDriver, "transcript_path", lambda self, process: transcript)
    process = AgenticProcess(worker_type="claude_code", session_id=str(mint_uuid()), cli_config={})
    cmd = ClaudeAgentOptions()
    await api_auth.apply_api_model_to_options(cmd, process, prepare_launch=True)
    assert _model_flags(cmd._emit_flags()) == expected

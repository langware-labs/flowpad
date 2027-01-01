"""The long-test fixture supplies intent through the same fields as any caller."""

from dataclasses import replace

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.llm_endpoint import LLMEndpoint
from flow_sdk.flowpad_types.enums import WorkerType
from flow_sdk.schema.data_spec.llm_source_spec import LLMSourceKind
from tests.long_tests._llm_default import _openrouter_endpoint, claude_args, defaults_for, process_kwargs
from tests.long_tests.conftest import make_process, worker_defaults  # noqa: F401 — pytest fixtures


@pytest.mark.parametrize(("worker", "expected"), [
    (WorkerType.CLAUDE_CODE, {"model": "sm", "effort": "low"}),
    ("codex", {"effort": "low"}),
    ("copilot", {"effort": "low"}),
    ("opencode", {}),
    ("deepagents", {}),
])
def test_standalone_cli_never_receives_an_unmapped_tier(worker, expected):
    assert defaults_for(worker).cli_config() == expected


async def test_public_defaults_are_scoped_to_one_process():
    endpoint = f"llm_endpoint-{mint_uuid()}"
    policy = replace(defaults_for("claude"), endpoint=endpoint)
    override = {"effort": "high", "permission_mode": "plan"}
    fields = await policy.process_kwargs(cli_config=override)
    process = AgenticProcess(worker_type=WorkerType.CLAUDE_CODE, **fields)
    assert process.llm_endpoint_public and process.llm_endpoint_typeid == endpoint
    assert process.cli_config == {"model": "sm", **override}
    assert "model" not in override
    fields["llm_endpoint_tiers"].clear()
    fresh = await policy.process_kwargs(cli_config={"model": "md"})
    assert fresh["llm_endpoint_tiers"] and fresh["cli_config"] == {"model": "md", "effort": "low"}


async def test_explicit_endpoint_and_opt_out_bypass_inherited_provider():
    policy = replace(defaults_for("claude"), endpoint=f"llm_endpoint-{mint_uuid()}")
    overrides = {"llm_endpoint_typeid": f"llm_endpoint-{mint_uuid()}", "cli_config": {"model": None}}
    assert await policy.process_kwargs(**overrides) == {**overrides, "cli_config": {"model": None, "effort": "low"}}
    assert await policy.process_kwargs(use_test_defaults=False, **overrides) == overrides
    assert await policy.process_kwargs(use_test_defaults=False) == {}


def test_raw_claude_command_matches_portable_default():
    assert claude_args() == ["--model", "haiku", "--effort", "low"]


def test_overrides_are_per_key_and_leave_the_original_config_alone():
    policy = defaults_for("codex")
    assert policy.cli_config(tiers={"sm": ""}) == {"effort": "low"}
    assert policy.cli_config(tiers={"sm": "sm"}) == {"effort": "low"}
    assert policy.cli_config(tiers={"sm": "mapped"}, effort=None) == {"model": "sm", "effort": None}
    assert policy.cli_config(model="custom", effort="high") == {"model": "custom", "effort": "high"}
    assert defaults_for("codex", model="custom").cli_config() == {"model": "custom", "effort": "low"}
    assert policy.cli_config() == {"effort": "low"}


async def test_codex_uses_only_mapped_device_sizes(initialize_test_db):
    policy = defaults_for(WorkerType.CODEX)
    assert policy.provider == LLMSourceKind.DEVICE
    device = await LLMEndpoint.ensure_device("codex")
    original = dict(device.tiers or {})
    try:
        for tiers, config in [({}, {"effort": "low"}), ({"sm": "mapped"}, {"effort": "low", "model": "sm"})]:
            device.tiers = tiers
            await device.save(notify=False)
            fields = await process_kwargs("codex")
            assert fields["llm_endpoint_typeid"] == str(device.typeid)
            assert not fields.get("llm_endpoint_public")
            assert fields["cli_config"] == config
    finally:
        device.tiers = original
        await device.save(notify=False)


async def test_explicit_endpoint_controls_its_own_size_mapping():
    policy = replace(defaults_for("deepagents"), endpoint=f"llm_endpoint-{mint_uuid()}")
    endpoint = f"llm_endpoint-{mint_uuid()}"
    fields = await policy.process_kwargs(llm_endpoint_typeid=endpoint, llm_endpoint_tiers={"sm": "chosen"})
    assert fields == {
        "llm_endpoint_typeid": endpoint,
        "llm_endpoint_tiers": {"sm": "chosen"},
        "cli_config": {"model": "sm"},
    }
    assert await policy.process_kwargs(llm_endpoint_typeid=None) == {"llm_endpoint_typeid": None, "cli_config": {}}


async def test_missing_funding_skips_only_the_affected_worker():
    with pytest.raises(pytest.skip.Exception, match="no test endpoint"):
        await _openrouter_endpoint("opencode", "")
    with pytest.raises(ValueError, match="Unknown worker vendor"):
        defaults_for("no-such-worker")


@pytest.mark.parametrize("worker_id", ["claude", "codex", "copilot", "opencode", "deepagents"])
async def test_fixture_round_trip_and_native_opt_out(worker_id, make_process, worker_defaults, tmp_path):  # noqa: F811
    assert worker_defaults == defaults_for(worker_id)
    endpoint = f"llm_endpoint-{mint_uuid()}"
    settings = dict(workdir=str(tmp_path), visible=False, pty_mode=False)
    process = await make_process(
        **settings, llm_endpoint_typeid=endpoint, llm_endpoint_public=True, llm_endpoint_tiers={"sm": "test-model"}
    )
    try:
        saved = await AgenticProcess.get_by_id(process.id)
        assert saved.driver.name == worker_id
        assert saved.llm_endpoint_typeid == endpoint and saved.llm_endpoint_public
        assert saved.llm_endpoint_tiers == {"sm": "test-model"}
        assert saved.cli_config["model"] == "sm"
        assert saved.cli_config.get("effort") == worker_defaults.effort
    finally:
        await process.delete()
    native = await make_process(**settings, use_test_defaults=False)
    try:
        saved = await AgenticProcess.get_by_id(native.id)
        assert not saved.llm_endpoint_typeid and not saved.llm_endpoint_public and not saved.llm_endpoint_tiers
        assert "model" not in saved.cli_config and "effort" not in saved.cli_config
    finally:
        await native.delete()

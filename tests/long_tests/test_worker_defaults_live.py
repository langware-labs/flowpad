"""Real device launches. Verify the exact session's vendor record, never a model's self-report."""

import json
import tomllib
from pathlib import Path

import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process.cli_drivers.auth_probe import WorkerAuthStatus
from flow_sdk.builtin.llm_endpoint import LLMEndpoint
from flow_sdk.instance_settings import get_instance_settings, reset_instance_settings
from flow_sdk.transcript_analyzer.worker_status import WorkerStatus
from tests.long_tests._transcript_helpers import assert_prompt_ok, safe_exit
from tests.test_settings import test_service_config

pytestmark = pytest.mark.skipif(not test_service_config.deep_testing, reason="requires real CLI turns")


@pytest.fixture
async def device(worker_id, tmp_path, monkeypatch, _real_home_for_cli_subprocess_tests):
    """Native CLI login and transcript store, disposable Flowpad preferences and DB."""
    monkeypatch.setenv("FLOW_HOME", str(tmp_path / "flow-home"))
    monkeypatch.setenv("FLOW_INSTANCE", "test")
    if worker_id == "claude":
        monkeypatch.setenv("FLOWPAD_CLAUDE_HOME", str(Path.home() / ".claude"))
    reset_instance_settings()
    try:
        if (await AgenticProcess.is_logged_in(worker_id)).status != WorkerAuthStatus.LOGGED_IN:
            pytest.skip(f"{worker_id} device login unavailable")
        yield await LLMEndpoint.ensure_device(worker_id)
    finally:
        reset_instance_settings()


async def _turn(make_process, tmp_path, **settings):
    process = await make_process(
        workdir=str(tmp_path), visible=False, pty_mode=False, load_flowpad_assistant=False, **settings,
    )
    try:
        assert_prompt_ok(await process.prompt("Reply only with pong. Do not use tools."))
        await process.wait()
        saved = await AgenticProcess.get_by_id(process.id)
        assert saved.fetch_worker_status() == WorkerStatus.COMPLETE
        assert saved.session_id
        path = saved.driver.transcript_path(saved)
        assert path and saved.session_id in path.name
        with path.open(encoding="utf-8") as stream:
            return saved, [json.loads(line) for line in stream if line.strip()]
    finally:
        await safe_exit(process)


@pytest.mark.parametrize("worker_id", ["codex"], indirect=True)
@pytest.mark.parametrize("case", ["native", "explicit", "fixture", "mapped"])
async def test_codex_turn_context(make_process, device, tmp_path, case, worker_defaults):
    from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import default_size
    from flow_sdk.builtin.agentic_process.cli_drivers.device_endpoints import configure_device

    path = get_instance_settings().codex_config_path
    config = tomllib.loads(path.read_text()) if path.is_file() else {}
    model, effort = config.get("model"), config.get("model_reasoning_effort")
    if not model or (not effort and case in ("native", "mapped")):
        pytest.skip("native comparison requires a configured Codex model and effort")
    settings = {"use_test_defaults": case in ("fixture", "explicit")}
    if case == "explicit":
        # Use a level distinct from both the native and fixture choices.
        effort = next(level for level in ("medium", "high", "low") if level not in (effort, worker_defaults.effort))
        settings["cli_config"] = {"model": model, "effort": effort}
    elif case == "fixture":
        effort = worker_defaults.effort
    original = dict(device.tiers or {})
    try:
        await configure_device("codex", {default_size(): model} if case == "mapped" else {})
        saved, events = await _turn(make_process, tmp_path, **settings)
        assert saved.resolved_llm_endpoint_typeid == str(device.typeid)
        assert saved.cli_config.get("effort") == (effort if settings["use_test_defaults"] else None)
        if case == "mapped":
            assert saved.resolved_model_slug == model
        context = next(event["payload"] for event in events if event["type"] == "turn_context")
        assert (context["model"], context["effort"]) == (model, effort)
        assert any(e.get("payload", {}).get("type") == "task_complete" for e in events)
    finally:
        await configure_device("codex", original)


@pytest.mark.parametrize("worker_id", ["claude"], indirect=True)
@pytest.mark.parametrize("use_defaults", [False, True])
async def test_claude_answer_model(make_process, device, tmp_path, use_defaults, worker_defaults):
    saved, events = await _turn(
        make_process, tmp_path, llm_endpoint_typeid=str(device.typeid), use_test_defaults=use_defaults,
    )
    models = [e["message"]["model"] for e in events if e.get("type") == "assistant"]
    assert models and models[-1] != "<synthetic>"
    assert saved.resolved_llm_endpoint_typeid == str(device.typeid)
    if use_defaults:
        assert saved.cli_config["model"] == worker_defaults.model
        assert saved.cli_config["effort"] == worker_defaults.effort
        assert saved.cli_options.resolved_model in models[-1]
    else:
        assert not saved.cli_config.get("model")
        assert saved.resolved_model_slug == models[-1]

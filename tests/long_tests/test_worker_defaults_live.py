"""Real device launches. Verify the exact session's vendor record, never a model's self-report."""

import asyncio
import json
import os
import re
import tomllib
from contextlib import asynccontextmanager
from pathlib import Path

import psutil
import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process.cli_drivers.auth_probe import WorkerAuthStatus
from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import pump_composer_ready
from flow_sdk.builtin.agentic_process.cli_drivers.device_endpoints import configure_device
from flow_sdk.builtin.faas.compute_node import ComputeNode
from flow_sdk.builtin.llm_endpoint import LLMEndpoint
from flow_sdk.builtin.shell import Shell
from flow_sdk.instance_settings import get_instance_settings, reset_instance_settings
from flow_sdk.transcript_analyzer.worker_status import WorkerStatus
from tests.long_tests._pty_helpers import close_shell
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
    path = get_instance_settings().codex_config_path
    config = tomllib.loads(path.read_text()) if path.is_file() else {}
    model, effort = config.get("model"), config.get("model_reasoning_effort")
    if not model or (not effort and case in ("native", "mapped")):
        pytest.skip("native comparison requires a configured Codex model and effort")
    settings = {"use_test_defaults": case in ("fixture", "explicit"), "llm_endpoint_typeid": str(device.typeid)}
    if case == "explicit":
        # Use a level distinct from both the native and fixture choices.
        effort = next(level for level in ("medium", "high", "low") if level not in (effort, worker_defaults.effort))
        settings["cli_config"] = {"model": model, "effort": effort}
    elif case == "fixture":
        effort = worker_defaults.effort
    elif case == "mapped":
        settings["cli_config"] = {"model": "md"}
    original = dict(device.tiers or {})
    try:
        await configure_device("codex", {"md": model if case == "mapped" else "should-never-run"})
        saved, events = await _turn(make_process, tmp_path, **settings)
        assert saved.resolved_llm_endpoint_typeid == str(device.typeid)
        assert saved.cli_config.get("effort") == (effort if settings["use_test_defaults"] else None)
        if case == "mapped":
            assert saved.resolved_model_slug == model
        context = next(event["payload"] for event in events if event["type"] == "turn_context")
        assert (context["model"], context["effort"]) == (model, effort)
        assert await saved.get_current_model() == model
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
    assert await saved.get_current_model() == models[-1]
    assert saved.resolved_llm_endpoint_typeid == str(device.typeid)
    if use_defaults:
        assert saved.cli_config["model"] == worker_defaults.model
        assert saved.cli_config["effort"] == worker_defaults.effort
        assert saved.cli_options.resolved_model in models[-1]
    else:
        assert not saved.cli_config.get("model")
        assert saved.resolved_model_slug == models[-1]


@pytest.fixture
async def pty_profiles(worker_id, monkeypatch, tmp_path):
    """Opt in with two equivalent, disposable, signed-in profiles and a trusted workdir.

    The vendor can save /model itself. Never use a developer's own CLI profile here.
    """
    key = f"FLOWPAD_TEST_{worker_id.upper()}_PTY_ROOT"
    if not os.environ.get(key):
        pytest.skip(f"{key} with native/, flowpad/ and workdir/ is required")
    root = Path(os.environ[key]).resolve(strict=True)
    for name in ("native", "flowpad", "workdir"):
        assert (root / name).is_dir() and not (root / name).is_symlink()
    homes = ("CODEX_HOME",) if worker_id == "codex" else ("CLAUDE_CONFIG_DIR", "FLOWPAD_CLAUDE_HOME")
    for name in homes:
        monkeypatch.setenv(name, str(root / "flowpad"))
    monkeypatch.setenv("FLOW_HOME", str(tmp_path / "flow-home"))
    monkeypatch.setenv("FLOW_INSTANCE", "test")
    reset_instance_settings()
    device = await LLMEndpoint.ensure_device(worker_id)
    original = dict(device.tiers or {})
    try:
        assert (await AgenticProcess.is_logged_in(worker_id)).status == WorkerAuthStatus.LOGGED_IN
        await configure_device(worker_id, {"md": "should-never-run"})
        yield root, {key: str(root / "native") for key in homes}, str(device.typeid)
    finally:
        await configure_device(worker_id, original)
        reset_instance_settings()


async def _type_and_expect(shell, text, pattern):
    """Only match new output. A replayed picker or answer must not satisfy this step."""
    async with shell._output_feed() as feed:
        assert feed is not None

        async def read():
            return await feed.next() or None

        for keys in (text.encode(), b"\r"):  # as keys, not a paste: an arrow key is one of them
            await shell.wait_for_input_ready()
            await shell.write_raw(keys)
        assert await pump_composer_ready(re.compile(pattern, re.I), b"", read)


async def _picker(shell, worker, *, cancel):
    await _type_and_expect(shell, "/model", r"select\s*model")
    if cancel:
        await shell.write_raw(b"\x1b")
        return
    await _type_and_expect(shell, "\x1b[B", r"select\s*reasoning|model changed to|set model to")
    if worker == "codex":
        await shell.wait_for_input_ready()
        await shell.write_raw(b"\r")  # accept suggested reasoning level


def _answer(path, worker):
    events = [json.loads(line) for line in path.read_text().splitlines() if line]
    if worker == "codex":
        return next(e["payload"]["model"] for e in reversed(events) if e["type"] == "turn_context")
    return next(
        e["message"]["model"]
        for e in reversed(events)
        if e["type"] == "assistant" and e["message"]["model"] != "<synthetic>"
    )


@asynccontextmanager
async def _terminal_pair(process, native_env, native_path=None):
    """Start the worker directly, bypassing Flowpad's entire command builder for the control."""
    worker = process.driver.name
    args = [worker]
    if native_path:
        args.extend(["resume" if worker == "codex" else "--resume", native_path.stem[-36:]])
    direct = await Shell(workdir=process.workdir, compute_node_id=process.compute_node_id).save()
    try:
        await direct.start_pty(spawn_args=args, extra_env=native_env)
        assert_prompt_ok(await process.start_pty(visible=True))
        saved = await AgenticProcess.get_by_id(process.id)
        if native_path:
            assert saved.session_id == process.session_id
        terminal = await saved.shell()
        assert terminal.worker_pid
        argv = psutil.Process(terminal.worker_pid).cmdline()
        assert not {"-m", "--model"}.intersection(argv)
        pair = (direct, terminal)
        pattern = saved.driver.pty_composer_ready_pattern
        assert all(await asyncio.gather(*(s.wait_for_composer_ready(pattern) for s in pair)))
        yield saved, pair
    finally:
        await safe_exit(await AgenticProcess.get_by_id(process.id))
        await close_shell(direct)


async def _compare_turn(process, pair, records, native_path=None):
    # The joined answer never occurs in the prompt. Match this turn in both records.
    token = str(mint_uuid())[:8]
    prompt = f"Reply with only the concatenation of ping and {token}, no spaces. Do not use tools."
    reply = "ping" + token
    await asyncio.gather(*(_type_and_expect(s, prompt, reply) for s in pair))
    await process.wait()
    await process.adopt_discovered_session()
    saved = await AgenticProcess.get_by_id(process.id)
    path = saved.driver.transcript_path(saved)
    assert path and saved.session_id in path.name and reply in path.read_text()
    if native_path is None:
        (native_path,) = [p for p in records.rglob("*.jsonl") if reply in p.read_text()]
    assert reply in native_path.read_text()
    model = _answer(native_path, saved.driver.name)
    assert model == _answer(path, saved.driver.name) == await saved.get_current_model()
    assert not saved.restart_required and not saved.cli_config.get("model")
    return model, native_path


@pytest.mark.parametrize("worker_id", ["codex", "claude"], indirect=True)
@pytest.mark.parametrize("action", ["reattach", "resume", "fresh"])
async def test_native_pty_model_lifecycle(pty_profiles, bootstrapped_client, worker_id, make_process, action):
    """Two real turns per scenario. The vendor determines whether a switch persists."""
    root, native_env, endpoint = pty_profiles
    records = root / "native" / ("sessions" if worker_id == "codex" else "projects")
    node = await ComputeNode.get_one({"uname": "local"})

    async def new_session():
        return await make_process(
            workdir=str(root / "workdir"),
            compute_node_id=str(node.typeid),
            visible=True,
            pty_mode=True,
            use_test_defaults=False,
            load_flowpad_assistant=False,
            llm_endpoint_typeid=endpoint,
        )

    async with _terminal_pair(await new_session(), native_env) as (process, pair):
        cancel = action == "reattach"
        await asyncio.gather(*(_picker(s, worker_id, cancel=cancel) for s in pair))
        before, native_path = await _compare_turn(process, pair, records)
        if action == "reattach":
            await asyncio.gather(*(_picker(s, worker_id, cancel=False) for s in pair))
            assert_prompt_ok(await process.start_pty(visible=True))
            attached = await AgenticProcess.get_by_id(process.id)
            assert (await attached.shell()).worker_pid == pair[1].worker_pid
            after, _ = await _compare_turn(attached, pair, records, native_path)
            assert before != after
            return
        if action == "resume":
            assert_prompt_ok(await process._enter_cli_mode())

    if action == "fresh":
        process, native_path = await new_session(), None
    else:
        process = await AgenticProcess.get_by_id(process.id)
    async with _terminal_pair(process, native_env, native_path) as (process, pair):
        await _compare_turn(process, pair, records, native_path)

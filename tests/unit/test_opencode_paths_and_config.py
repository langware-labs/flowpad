"""OpenCode path resolution and the generated per-process config."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from flow_sdk.builtin.agentic_process.cli_drivers.opencode.config_gen import (
    build_config,
    opencode_config_path_for_process,
    write_process_config,
)
from flow_sdk.builtin.agentic_process.cli_drivers.opencode.session_history import (
    opencode_data_dir,
    opencode_db_path,
)
from flow_sdk.instance_settings import get_instance_settings


def test_test_instance_never_touches_the_developers_real_opencode_store(tmp_path, monkeypatch):
    """The store must never resolve to the developer's own one.

    OpenCode publishes no ``OPENCODE_DATA_DIR``; it follows the XDG base dirs,
    and ``tests/conftest.py`` sandboxes ``$HOME`` before any flow_sdk import —
    so the guard that matters is against the PRE-sandbox home, stashed as
    ``FLOWPAD_PRE_SANDBOX_HOME``. A regression here would have a test run read,
    and a driver write, the real ``~/.local/share/opencode``.

    The instance is PINNED rather than inherited. Which settings class answers
    depends on how the instance resolves, and that is ambient: a developer shell
    that exports ``FLOW_INSTANCE`` (this checkout exports ``oss``) gets
    ``BaseInstanceSettings``, whose store sits under the sandboxed ``$HOME`` and
    satisfies any home-relative assertion for free, while CI exports nothing,
    falls back to ``test``, and resolves a PID-keyed sandbox that is not under
    ``$HOME`` at all. Unpinned, this test passed on every laptop, failed only on
    CI, and never once exercised the test instance it is named for.
    """
    import os

    from flow_sdk.instance_settings import reset_instance_settings

    sandbox = tmp_path / "sandbox"
    monkeypatch.setenv("FLOW_INSTANCE", "test")
    monkeypatch.setenv("FLOWPAD_TEST_SANDBOX", str(sandbox))
    # Cleared so the sandbox is what answers. Honouring XDG is real behaviour and
    # has its own coverage below; letting an ambient value leak in here would put
    # us back to asserting against whatever the machine happens to export.
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    reset_instance_settings()
    try:
        data = opencode_data_dir()
        assert data == get_instance_settings().opencode_data_dir
        assert data == sandbox / ".local" / "share" / "opencode"

        pre_sandbox_home = os.environ.get("FLOWPAD_PRE_SANDBOX_HOME")
        if pre_sandbox_home:
            # A PREFIX test, not an equality one: a store merely nested under the
            # developer's real `.local` is just as much a leak as the exact path.
            real_local = Path(pre_sandbox_home) / ".local"
            assert not str(data).startswith(str(real_local)), f"opencode store is not sandboxed: {data}"
    finally:
        reset_instance_settings()


def test_the_data_dir_follows_xdg_when_the_environment_sets_it(tmp_path, monkeypatch):
    """Honouring ``$XDG_DATA_HOME`` is the design, not an accident.

    OpenCode resolves its own store that way, so flow_sdk has to agree or the
    driver reads a different database than the CLI writes.
    """
    from flow_sdk.instance_settings import reset_instance_settings

    monkeypatch.setenv("FLOW_INSTANCE", "test")
    monkeypatch.setenv("FLOWPAD_TEST_SANDBOX", str(tmp_path / "sandbox"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    reset_instance_settings()
    try:
        assert opencode_data_dir() == tmp_path / "xdg" / "opencode"
    finally:
        reset_instance_settings()


def test_db_path_sits_under_the_data_dir():
    assert opencode_db_path() == opencode_data_dir() / "opencode.db"


def test_config_carries_instructions_and_skills():
    config = build_config(
        instruction_files=["/assets/AGENTS.md"],
        skill_paths=["/assets/.opencode/skills"],
    )
    assert config["$schema"] == "https://opencode.ai/config.json"
    assert config["instructions"] == ["/assets/AGENTS.md"]
    assert config["skills"] == {"paths": ["/assets/.opencode/skills"]}


def test_config_omits_empty_sections():
    """opencode rejects unknown/invalid keys outright, so nothing empty is emitted."""
    config = build_config(instruction_files=["/assets/AGENTS.md"], skill_paths=[])
    assert "skills" not in config
    assert set(config) == {"$schema", "instructions"}


def test_config_never_contains_a_credential():
    """OpenRouter is a built-in provider resolved from the environment, so the
    generated config carries no provider block and no key — the file sits on
    disk in the shadow dir and must never be a secret at rest."""
    config = build_config(
        instruction_files=["/assets/AGENTS.md"], skill_paths=["/assets/.opencode/skills"]
    )
    blob = json.dumps(config)
    assert "provider" not in blob
    assert "apiKey" not in blob
    assert "sk-or-" not in blob


def test_write_process_config_returns_none_when_there_is_nothing_to_say():
    assert write_process_config("proc-empty", instruction_files=[], skill_paths=[]) is None


def test_write_process_config_round_trips(tmp_path, monkeypatch):
    process_id = "11111111-2222-4333-8444-555555555555"
    path = write_process_config(
        process_id,
        instruction_files=["/assets/AGENTS.md"],
        skill_paths=["/assets/.opencode/skills"],
    )
    assert path is not None
    assert path == opencode_config_path_for_process(process_id)
    written = json.loads(path.read_text(encoding="utf-8"))
    assert written["instructions"] == ["/assets/AGENTS.md"]


# ---------------------------------------------------------------------------
# OPENCODE_CONFIG must always name a FILE
#
# ``custom_instruction_dirs[0]`` carries two shapes: the driver's own
# ``headless_prompt`` passes the generated ``opencode.json``, while the shared
# headless prompt path (``AgenticProcess._instruction_context_kwargs``) passes
# the raw instruction-assets DIRECTORY. Pointed at a directory, opencode dies
# on its first read with ``BadResource: FileSystem.readFile``, exit 1, before
# any model call — which killed every chat turn started from the UI while a
# bare createProcess + prompt (no assets, so an empty field) still worked.
# ---------------------------------------------------------------------------


def _context(dirs):
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import AgenticContext

    return AgenticContext(workdir="/tmp", custom_instruction_dirs=dirs)


def test_config_path_passes_through_a_generated_config_file(tmp_path):
    from flow_sdk.builtin.agentic_process.cli_drivers.opencode.stream_worker import (
        _config_path_from_context,
    )

    generated = tmp_path / "opencode.json"
    generated.write_text("{}", encoding="utf-8")
    assert _config_path_from_context(_context([str(generated)]), "proc-1") == str(generated)


def test_config_path_generates_a_config_when_handed_the_assets_dir(tmp_path):
    """The shared prompt path's DIRECTORY must become a config file, not be
    forwarded verbatim into OPENCODE_CONFIG."""
    from flow_sdk.builtin.agentic_process.cli_drivers.opencode.stream_worker import (
        _config_path_from_context,
    )

    assets = tmp_path / "execution" / "assets"
    (assets / ".opencode" / "skills").mkdir(parents=True)
    (assets / "AGENTS.md").write_text("be helpful", encoding="utf-8")

    process_id = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    resolved = _config_path_from_context(_context([str(assets)]), process_id)

    assert resolved is not None
    resolved_path = Path(resolved)
    assert resolved_path.is_file(), "OPENCODE_CONFIG must name a file, never a directory"
    assert resolved_path != assets
    body = json.loads(resolved_path.read_text(encoding="utf-8"))
    assert body["instructions"] == [str(assets / "AGENTS.md")]
    assert body["skills"] == {"paths": [str(assets / ".opencode" / "skills")]}


def test_config_path_omits_a_missing_agents_md(tmp_path):
    """``instructions`` entries are read eagerly too, so a listed-but-absent
    AGENTS.md would reintroduce the same fatal read."""
    from flow_sdk.builtin.agentic_process.cli_drivers.opencode.stream_worker import (
        _config_path_from_context,
    )

    assets = tmp_path / "assets"
    assets.mkdir()
    # No AGENTS.md and no skills dir → nothing worth saying → no config at all.
    assert _config_path_from_context(_context([str(assets)]), "proc-2") is None


def test_config_path_is_none_without_a_process_id(tmp_path):
    from flow_sdk.builtin.agentic_process.cli_drivers.opencode.stream_worker import (
        _config_path_from_context,
    )

    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "AGENTS.md").write_text("x", encoding="utf-8")
    assert _config_path_from_context(_context([str(assets)]), None) is None


# ---------------------------------------------------------------------------
# The PTY hole: nothing on the interactive spawn path ever set ``config_path``,
# so ``_sync_config_env`` was a silent no-op and an interactive opencode session
# received neither the process's instructions nor its skills. The shared
# instruction-assets application is now a method ON the argv class
# (``AgentOptions.apply_instruction_assets``), which opencode overrides — so
# both transports go through the one generator.
# ---------------------------------------------------------------------------


def _assets(tmp_path, process_id):
    # The real dataclass, not a stand-in: it is plain data, and a duck-type here
    # would keep passing while the seam's actual contract drifted.
    from flow_sdk.builtin.agentic_process.agentic_process import SystemInstructionAssets
    from flow_sdk.builtin.agentic_process.cli_drivers.opencode.config_gen import SKILLS_SUBDIR

    assets = tmp_path / "assets"
    (assets / SKILLS_SUBDIR).mkdir(parents=True)
    (assets / "AGENTS.md").write_text("process instructions", encoding="utf-8")
    (assets / "CLAUDE.md").write_text("process instructions", encoding="utf-8")
    return SystemInstructionAssets(
        assets_dir=assets,
        instructions="process instructions",
        claude_file=assets / "CLAUDE.md",
        process_id=process_id,
    )


def test_instruction_assets_reach_an_interactive_spawn(tmp_path):
    from flow_sdk.builtin.agentic_process.cli_drivers.opencode.cli import OpenCodeAgentOptions

    process_id = "11111111-2222-4333-8444-666666666666"
    cmd = OpenCodeAgentOptions(workdir="/tmp/proj", json_stream=False)
    cmd.apply_instruction_assets(_assets(tmp_path, process_id))

    assert cmd.config_path == str(opencode_config_path_for_process(process_id))
    _argv, env = cmd.to_spawn_args()
    assert env["OPENCODE_CONFIG"] == cmd.config_path
    written = json.loads(Path(cmd.config_path).read_text(encoding="utf-8"))
    assert written["instructions"] == [str(tmp_path / "assets" / "AGENTS.md")]
    assert written["skills"]["paths"]


def test_instruction_assets_never_emit_a_directory_flag(tmp_path):
    """OpenCode has no ``--add-dir``; the base's directory channels must not fire."""
    from flow_sdk.builtin.agentic_process.cli_drivers.opencode.cli import OpenCodeAgentOptions

    cmd = OpenCodeAgentOptions(workdir="/tmp/proj", json_stream=False)
    cmd.apply_instruction_assets(_assets(tmp_path, "11111111-2222-4333-8444-777777777777"))
    argv, _env = cmd.to_spawn_args()
    assert "--add-dir" not in argv
    assert str(tmp_path / "assets") not in argv


def test_other_vendors_keep_the_directory_channel(tmp_path):
    """The seam moved; the default behaviour did not."""
    from flow_sdk.builtin.agentic_process.cli_drivers.claude.cli import ClaudeAgentOptions

    assets = _assets(tmp_path, "irrelevant")
    cmd = ClaudeAgentOptions(workdir="/tmp/proj")
    cmd.apply_instruction_assets(assets)
    assert str(assets.assets_dir) in list(cmd.add_dirs or [])
    assert cmd.system_prompt_file == str(assets.claude_file)


def test_a_provider_block_carries_the_hub_endpoint_and_never_a_credential():
    """The one reason a provider block exists in this generated file.

    opencode cannot be redirected with environment variables (its OpenRouter provider is built in
    and ignores ``OPENROUTER_BASE_URL``), so routing it through a hub ``LLMEndpoint`` has to happen
    here. Only the base URL moves -- the key still rides the spawn env, and must never land on disk.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.opencode.config_gen import build_config

    invoke = "https://hub.test/api/v1/graph/llm_endpoint/ep1/invoke"
    config = build_config(provider={"openrouter": {"options": {"baseURL": f"{invoke}/v1"}}})

    assert config["provider"]["openrouter"]["options"]["baseURL"] == f"{invoke}/v1"
    body = json.dumps(config)
    assert "apiKey" not in body and "api_key" not in body, "no credential may be written to this file"


def test_no_provider_block_when_nothing_redirects_it():
    """A process not spending a hub endpoint gets the file it always got."""
    from flow_sdk.builtin.agentic_process.cli_drivers.opencode.config_gen import build_config

    assert "provider" not in build_config()
    assert "provider" not in build_config(skill_paths=["/tmp/skills"])


def test_the_pty_config_writer_carries_the_hub_provider_too(tmp_path):
    """The interactive (PTY) path writes its own config -- and must redirect the same way.

    ``_regenerate_config`` is the writer behind ``apply_instruction_assets`` and the
    ``_sync_config_env`` fallback, i.e. every non-headless spawn. It was the one config writer
    that never saw the provider fragment, so an interactive session pointed at a hub
    ``LLMEndpoint`` silently wrote a config with no redirect and spent opencode's OWN key --
    the exact leak the endpoint exists to prevent. Headless turns were fine, which is what made
    it invisible.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.opencode.cli import OpenCodeAgentOptions

    invoke = "https://hub.test/api/v1/graph/llm_endpoint/ep1/invoke"
    options = OpenCodeAgentOptions(json_stream=False, workdir=str(tmp_path))
    options.provider_options = {"openrouter": {"options": {"baseURL": f"{invoke}/v1"}}}

    options._regenerate_config("proc-1", tmp_path)

    assert options.config_path, "the PTY path must generate a config to point OPENCODE_CONFIG at"
    written = json.loads(Path(options.config_path).read_text())
    assert written["provider"]["openrouter"]["options"]["baseURL"] == f"{invoke}/v1"
    assert "apiKey" not in json.dumps(written)


def test_the_pty_config_writer_is_unchanged_without_an_endpoint(tmp_path):
    """No endpoint, no provider block -- the file an ordinary interactive session always got.

    An MCP fragment is supplied only so that a config is generated at all: with nothing to
    configure ``config_for_assets_dir`` correctly writes no file and leaves ``config_path`` unset.
    """
    from flow_sdk.builtin.agentic_process.cli_drivers.opencode.cli import OpenCodeAgentOptions

    options = OpenCodeAgentOptions(json_stream=False, workdir=str(tmp_path))
    options.mcp_config_fragment = {"demo": {"type": "local", "command": ["true"]}}
    options._regenerate_config("proc-1", tmp_path)

    assert options.config_path, "an MCP fragment alone must still produce a config"
    assert "provider" not in json.loads(Path(options.config_path).read_text())


def test_a_redirected_provider_declares_the_bound_model():
    """A machine with no cached catalog refuses a model its catalog lacks ("Model not found")."""
    from flow_sdk.builtin.agentic_process.cli_drivers.opencode.config_gen import build_config

    redirect = {"openrouter": {"options": {"baseURL": "http://hub/invoke/v1"}}}
    config = build_config(provider=redirect, bound_model="openrouter/google/gemini-4-neon")
    assert config["provider"]["openrouter"]["models"] == {"google/gemini-4-neon": {}}
    assert "models" not in redirect["openrouter"], "the caller's provider options are not edited"


def test_bound_title_model_reaches_shared_stream_config_without_provider_redirect():
    from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import WorkerApiAuth, _apply_auth_to_options
    from flow_sdk.builtin.agentic_process.cli_drivers.opencode.stream_worker import _config_path_from_context

    context = _context([])
    model = "openrouter/openai/gpt-4o-mini"
    _apply_auth_to_options(context, WorkerApiAuth(model_slug=model, endpoint_typeid="llm_endpoint-test"))
    path = _config_path_from_context(context, "bound-title-stream")
    assert path is not None
    written = json.loads(Path(path).read_text())
    assert written["small_model"] == written["agent"]["title"]["model"] == model
    assert "provider" not in written
    assert "bound_model" not in context.to_persistable_dict()


def test_pty_final_binding_refreshes_config_generated_before_auth(tmp_path):
    from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import WorkerApiAuth, _apply_auth_to_options
    from flow_sdk.builtin.agentic_process.cli_drivers.opencode.cli import OpenCodeAgentOptions

    options = OpenCodeAgentOptions(json_stream=False, workdir=str(tmp_path))
    options.apply_instruction_assets(_assets(tmp_path, "bound-title-pty"))
    model = "openrouter/openai/gpt-4o-mini"
    _apply_auth_to_options(options, WorkerApiAuth(model_slug=model, endpoint_typeid="llm_endpoint-test"))
    _, env = options.to_spawn_args()
    written = json.loads(Path(env["OPENCODE_CONFIG"]).read_text())
    assert written["small_model"] == written["agent"]["title"]["model"] == model
    assert written["instructions"] == [str(tmp_path / "assets" / "AGENTS.md")]
    assert "bound_model" not in options.to_json()


def test_unbound_model_does_not_override_native_title_defaults():
    from flow_sdk.builtin.agentic_process.cli_drivers.opencode.stream_worker import _config_path_from_context

    context = _context([])
    context.model = "openrouter/openai/gpt-4o-mini"
    assert _config_path_from_context(context, "unbound-title") is None


@pytest.mark.asyncio
async def test_driver_config_uses_cached_final_binding(tmp_path):
    from flow_sdk.builtin.agentic_process import AgenticProcess
    from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import WorkerApiAuth
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import ProcessMcpRuntime
    from flow_sdk.builtin.agentic_process.cli_drivers.opencode.driver import OpenCodeDriver

    process = AgenticProcess(worker_type="opencode", workdir=str(tmp_path))
    model = "openrouter/openai/gpt-4o-mini"
    process.__dict__["_spawn_api_auth"] = WorkerApiAuth(model_slug=model, endpoint_typeid="llm_endpoint-test")
    path = await OpenCodeDriver()._write_config(process, None, ProcessMcpRuntime())
    written = json.loads(path.read_text())
    assert written["small_model"] == written["agent"]["title"]["model"] == model

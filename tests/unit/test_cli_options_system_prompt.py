"""Asset-backed system instructions reach each vendor through its native sink."""

import json

import pytest

from flow_sdk.builtin.agentic_process.cli_drivers.claude.cli import ClaudeAgentOptions, fresh_instructions_flags
from flow_sdk.builtin.agentic_process.cli_drivers.claude.stream_worker import ClaudeCLIStreamWorker
from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import AgenticContext
from flow_sdk.builtin.agentic_process.cli_drivers.codex.cli import CodexAgentOptions
from flow_sdk.builtin.agentic_process.cli_drivers.copilot.cli import CopilotAgentOptions

SUMMARY = "At creation time: the secret key is ABC123"
ASSETS_DIR = "/tmp/flowpad-assets"
CLAUDE_MD = f"{ASSETS_DIR}/CLAUDE.md"


def test_claude_receives_system_prompt_file_flag():
    cmd = ClaudeAgentOptions(model="sm")
    cmd.system_prompt_file = CLAUDE_MD

    argv, _env, stdin = cmd.to_spawn(instruction="what is the key?")

    assert "--append-system-prompt-file" in argv
    assert argv[argv.index("--append-system-prompt-file") + 1] == CLAUDE_MD
    assert "--append-system-prompt" not in argv
    assert SUMMARY not in argv
    assert stdin is None  # claude takes the prompt on argv, not stdin


def test_claude_settings_say_whose_worker_it_is():
    """A session moved to the background keeps its settings but runs with the environment of whichever session
    started Claude's supervisor: its ``flow`` commands acted as that session (2026-12-30)."""
    identity = {"FLOWPAD_WORKER": "1", "FLOWPAD_EXECUTION_SCOPE": "[]"}
    identity |= {"FLOWPAD_WORKER_OF": "p1", "FLOW_INSTANCE": "dev-1"}
    cmd = ClaudeAgentOptions(settings_json={"theme": "dark"}, env_vars={**identity, "FLOW_WHATSAPP_TOKEN": "secret"})

    argv, _env, _stdin = cmd.to_spawn(instruction="hi")

    assert json.loads(argv[argv.index("--settings") + 1]) == {"theme": "dark", "env": identity}


def test_codex_receives_developer_instructions_config():
    cmd = CodexAgentOptions()
    cmd.developer_instructions = SUMMARY

    argv, _env, stdin = cmd.to_spawn(instruction="what is the key?")

    assert "--append-system-prompt" not in argv  # codex has no such flag
    assert "-c" in argv
    assert any(arg.startswith("developer_instructions=") and SUMMARY in arg for arg in argv)
    assert stdin == "what is the key?"


def test_copilot_receives_custom_instruction_dir_env():
    cmd = CopilotAgentOptions(
        custom_instruction_dirs=[ASSETS_DIR],
        no_custom_instructions=True,
    )

    argv, env, stdin = cmd.to_spawn(instruction="what is the key?")

    assert "--append-system-prompt" not in argv
    assert "--no-custom-instructions" not in argv
    assert env["COPILOT_CUSTOM_INSTRUCTIONS_DIRS"] == ASSETS_DIR
    assert stdin == "what is the key?"


def test_no_addition_is_a_no_op():
    argv, _env, stdin = ClaudeAgentOptions().to_spawn(instruction="hi")
    assert "--append-system-prompt" not in argv
    assert "--append-system-prompt-file" not in argv
    assert stdin is None
    cx_argv, _e, cx_stdin = CodexAgentOptions().to_spawn(instruction="hi")
    assert not any(arg.startswith("developer_instructions=") for arg in cx_argv)
    assert cx_stdin == "hi"


def test_claude_settings_ride_the_settings_flag_launch_only():
    cmd = ClaudeAgentOptions(settings_json={"theme": "dark"})

    argv, _env, _stdin = cmd.to_spawn(instruction="what is the key?")

    assert json.loads(argv[argv.index("--settings") + 1]) == {"theme": "dark"}
    # Launch-only: to_json() is md5-hashed for restart detection, so a per-spawn
    # value must never enter it.
    assert "settings_json" not in cmd.to_json()


def test_language_has_no_vendor_side_channel():
    """The ``# Language`` directive is a system-prompt LAYER (``system_prompt.LayerKey.LANGUAGE``)
    — it rides the same file/flag as every other standing instruction. No stream worker
    may map a language onto its own channel (Claude ``--settings``, a Codex prepend)."""
    assert "language" not in AgenticContext.model_fields

    argv, _env, _stdin = ClaudeCLIStreamWorker._options_from_context(AgenticContext(workdir="/repo")).to_spawn(
        instruction="hi"
    )
    assert "--settings" not in argv


@pytest.mark.parametrize(
    ("version", "flags"), [("2.1.256", []), ("2.1.257", ["--system-prompt-snapshot", "off"]), ("broken", [])]
)
def test_an_agents_conversation_gets_its_instructions_fresh_where_the_cli_can(tmp_path, version, flags):
    """An upgraded agent's open conversations follow its new instructions; a CLI too old for the flag still starts."""
    claude = tmp_path / "claude"
    claude.write_text(f"#!/bin/sh\necho '{version} (Claude Code)'\n")
    claude.chmod(0o755)

    assert fresh_instructions_flags({"PATH": str(tmp_path)}) == flags

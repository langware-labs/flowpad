"""Tests for CodexAgentOptions — Codex CLI switch and spawn scenarios."""

import sys

import pytest

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 compatibility
    import tomli as tomllib

from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import factory
from flow_sdk.builtin.agentic_process.cli_drivers.codex import CodexAgentOptions
from flow_sdk.builtin.agentic_process.cli_drivers.codex.driver import CodexDriver


@pytest.fixture(autouse=True)
def force_posix(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")


@pytest.mark.parametrize("headless", [False, True])
@pytest.mark.parametrize("effort", [None, "high"])
def test_codex_only_forwards_requested_effort(headless, effort):
    opts = CodexAgentOptions.from_json({"json_stream": headless, "effort": effort})
    argv, _ = opts.to_spawn_args()
    actual = [x for x in argv if x.startswith("model_reasoning_effort=")]
    assert actual == ([] if effort is None else ['model_reasoning_effort="high"'])


@pytest.mark.parametrize("headless", [False, True])
@pytest.mark.parametrize("effort,expected", [(None, "low"), ("high", "high")])
def test_hub_effort_is_a_launch_only_fallback_on_resume(headless, effort, expected):
    from flow_sdk.builtin.agentic_process.cli_drivers.api_auth import _codex_hub_binding

    opts = CodexAgentOptions(json_stream=headless, session_id="previous", resume=True, effort=effort)
    opts.extra_config_overrides = list(_codex_hub_binding("https://hub.invalid").config_overrides)
    argv, _ = opts.to_spawn_args()
    assert [x for x in argv if x.startswith("model_reasoning_effort=")] == [f'model_reasoning_effort="{expected}"']
    assert argv[argv.index("resume") + 1] == "previous"
    assert 'model_provider="flowpad"' in argv
    assert opts.to_json().get("effort") == effort


def test_default_shell_string_uses_headless_json_exec():
    cmd = CodexAgentOptions(workdir="/repo")
    result = cmd.to_shell_string()

    assert result.startswith("cd /repo && codex exec")
    assert "--skip-git-repo-check" in result
    assert "--dangerously-bypass-approvals-and-sandbox" in result
    assert "--ephemeral" in result
    assert "--json" in result
    assert "model_reasoning_effort" not in result
    assert "-C /repo" in result


def test_permission_mode_default_omits_bypass_flag():
    cmd = CodexAgentOptions(permission_mode="default", workdir="/repo")
    result = cmd.to_shell_string()

    assert "--dangerously-bypass-approvals-and-sandbox" not in result


def test_model_add_dirs_resume_and_skills_in_shell_string():
    cmd = CodexAgentOptions(
        session_id="abc-123",
        resume=True,
        model="gpt-5.2",
        workdir="/repo with space",
        add_dirs=["/extra/a", "/extra b"],
        skill_names=["reviewer", "bug fixer"],
    )
    result = cmd.to_shell_string()

    assert "cd '/repo with space'" in result
    assert "-m gpt-5.2" in result
    assert "--add-dir /extra/a" in result
    assert "--add-dir '/extra b'" in result
    assert "resume abc-123" in result
    assert "# skill=reviewer" in result
    assert "# skill='bug fixer'" in result


def test_model_tier_persists_raw_and_emits_resolved_model():
    cmd = CodexAgentOptions(model="sm", workdir="/repo")

    assert cmd.model == "sm"
    assert cmd.to_json()["model"] == "sm"

    with pytest.raises(ValueError, match="has no mapping"):
        cmd.to_spawn_args()


def test_json_spawn_args_read_prompt_from_stdin():
    cmd = CodexAgentOptions(
        session_id="abc-123",
        resume=True,
        model="gpt-5.2",
        workdir="/repo",
        env_vars={"FOO": "bar"},
        add_dirs=["/extra"],
    )
    argv, env = cmd.to_spawn_args()

    assert argv == [
        "codex",
        "exec",
        "--skip-git-repo-check",
        "--dangerously-bypass-approvals-and-sandbox",
        "--ephemeral",
        "--json",
        "-C",
        "/repo",
        "-m",
        "gpt-5.2",
        "--add-dir",
        "/extra",
        "resume",
        "abc-123",
        "-",
    ]
    assert env == {"FOO": "bar"}


def test_interactive_fork_names_no_add_dirs():
    # codex 0.178.0 exits with "Cannot verify custom rules or additional directories
    # when forking a saved thread" when a fork launch carries --add-dir.
    cmd = CodexAgentOptions(workdir="/repo", add_dirs=["/extra"], json_stream=False, ephemeral=False)
    cmd.configure_fork("parent-session")
    argv, _ = cmd.to_spawn_args()

    assert "--add-dir" not in argv
    assert argv[-2:] == ["fork", "parent-session"]


@pytest.mark.parametrize("settings, folders", [
    ("", ['sandbox_workspace_write.writable_roots=["/extra"]']),
    # The setting replaces the user's own list, so it carries theirs too.
    ('[sandbox_workspace_write]\nwritable_roots = ["/theirs"]', ['sandbox_workspace_write.writable_roots=["/theirs","/extra"]']),
    ('default_permissions = ":workspace"', ["--add-dir", "/extra"]),  # a permission profile does not read the setting
])
def test_a_session_that_asks_gets_its_folders_with_no_flag_codex_exits_on(tmp_path, monkeypatch, settings, folders):
    from flow_sdk.builtin.agentic_process import AgenticProcess

    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "config.toml").write_text(settings)
    process = AgenticProcess(
        worker_type="codex", pty_mode=True, workdir=str(tmp_path), additional_dirs=["/extra"],
        load_flowpad_assistant=False, cli_config={"permission_mode": "default"},
    )
    argv, _ = CodexDriver().cli_options(process).to_spawn_args()

    assert [arg for arg in argv if arg == "--add-dir" or "/extra" in arg] == folders


def test_interactive_spawn_args_use_bare_codex():
    cmd = CodexAgentOptions(
        session_id="abc-123",
        resume=True,
        model="gpt-5.2",
        workdir="/repo",
        add_dirs=["/extra"],
        json_stream=False,
        ephemeral=False,
    )
    argv, env = cmd.to_spawn_args()

    assert argv == [
        "codex",
        "--dangerously-bypass-approvals-and-sandbox",
        "-c",
        "check_for_update_on_startup=false",
        "-c",
        'projects={"/repo"={trust_level="trusted"}}',
        "-C",
        "/repo",
        "-m",
        "gpt-5.2",
        "resume",  # no --add-dir: codex 0.178.0 refuses it on an interactive resume
        "abc-123",
    ]
    assert env == {}


def test_interactive_spawn_respects_non_bypass_permissions():
    cmd = CodexAgentOptions(
        permission_mode="default",
        json_stream=False,
        ephemeral=False,
    )
    argv, _ = cmd.to_spawn_args()

    assert argv == [
        "codex",
        "-c",
        "check_for_update_on_startup=false",
        # It may ask for permission: have it say so in the terminal.
        "-c",
        'tui.notifications=["approval-requested"]',
        "-c",
        'tui.notification_method="osc9"',
        "-c",
        'tui.notification_condition="always"',
    ]


@pytest.mark.parametrize(
    "workdir",
    [
        "/repo",
        '/repo.with.dots/space and "quotes"/back\\slash/emoji-🧪',
        "/repo/control-\x7f-name",
    ],
)
def test_interactive_trust_override_encodes_exact_workdir_as_toml_data(workdir):
    cmd = CodexAgentOptions(
        workdir=workdir,
        json_stream=False,
        ephemeral=False,
    )
    argv, _ = cmd.to_spawn_args()

    override = next(arg for arg in argv if arg.startswith("projects="))
    assert tomllib.loads(override) == {
        "projects": {workdir: {"trust_level": "trusted"}},
    }


def test_interactive_trust_override_uses_canonical_existing_workdir(tmp_path):
    real_workdir = tmp_path / "real.project"
    real_workdir.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(real_workdir, target_is_directory=True)

    argv, _ = CodexAgentOptions(
        workdir=str(alias),
        json_stream=False,
        ephemeral=False,
    ).to_spawn_args()

    override = next(arg for arg in argv if arg.startswith("projects="))
    assert tomllib.loads(override) == {
        "projects": {str(real_workdir.resolve()): {"trust_level": "trusted"}},
    }


def test_headless_bypass_does_not_add_interactive_trust_override():
    argv, _ = CodexAgentOptions(workdir="/repo").to_spawn_args()

    assert not any("trust_level" in arg for arg in argv)
    assert "check_for_update_on_startup=false" not in argv
    assert "--dangerously-bypass-hook-trust" not in argv


@pytest.mark.parametrize("json_stream", [False, True])
def test_process_hook_trust_and_structured_overrides_are_launch_only_argv(json_stream):
    cmd = CodexAgentOptions(json_stream=json_stream, bypass_hook_trust=True)
    cmd.extra_config_overrides = [
        ("features.hooks", True),
        (
            "hooks.UserPromptSubmit",
            [{"hooks": [{"type": "command", "command": "flow hooks report"}]}],
        ),
    ]

    argv, _ = cmd.to_spawn_args()

    assert argv.count("--dangerously-bypass-hook-trust") == 1
    overrides = [argv[index + 1] for index, value in enumerate(argv[:-1]) if value == "-c"]
    assert "features.hooks=true" in overrides
    hook_override = next(value for value in overrides if value.startswith("hooks.UserPromptSubmit="))
    assert tomllib.loads(hook_override) == {
        "hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": "flow hooks report"}]}]}
    }
    assert "bypass_hook_trust" not in cmd.to_json()
    assert "extra_config_overrides" not in cmd.to_json()


def test_interactive_non_bypass_does_not_add_trust_override():
    argv, _ = CodexAgentOptions(
        permission_mode="default",
        workdir="/repo",
        json_stream=False,
        ephemeral=False,
    ).to_spawn_args()

    assert not any("trust_level" in arg for arg in argv)
    assert "check_for_update_on_startup=false" in argv


def test_pty_shell_string_uses_bare_codex_not_codex_exec():
    """``to_shell_string()`` for ``json_stream=False`` (PTY/visible mode) must
    mirror ``to_spawn_args()`` — bare ``codex`` interactive TUI, NOT
    ``codex exec --json …``. Regression: previously ``_build_worker_args``
    always emitted the headless shape so ``cmd_line`` lied about the launch
    command on every PTY codex tab.
    """
    cmd = CodexAgentOptions(
        workdir="/repo",
        model="gpt-5.2",
        add_dirs=["/extra"],
        json_stream=False,
        ephemeral=False,
    )
    result = cmd.to_shell_string()

    # Bare codex, no `exec` subcommand — matches to_spawn_args().
    assert "codex --dangerously-bypass-approvals-and-sandbox" in result
    assert "codex exec" not in result
    # Headless-only flags must NOT leak into the PTY cmd_line.
    assert "--skip-git-repo-check" not in result
    assert "--ephemeral" not in result
    assert "--json" not in result
    assert "model_reasoning_effort" not in result
    assert "-c check_for_update_on_startup=false" in result
    # User-set settings still flow through.
    assert "-m gpt-5.2" in result
    assert "-C /repo" in result
    assert "--add-dir /extra" in result


def test_pty_shell_string_matches_spawn_argv_token_for_token():
    """Stronger invariant: ``to_shell_string`` must contain the same tokens
    (after shell-quoting) as ``to_spawn_args``. Catches future drift."""
    import shlex

    cmd = CodexAgentOptions(
        workdir="/path with space",
        model="gpt-5.2",
        json_stream=False,
        ephemeral=False,
    )
    argv, _ = cmd.to_spawn_args()
    expected_tail = " ".join(shlex.quote(a) for a in argv)
    assert cmd.to_shell_string().endswith(expected_tail)


def test_to_json_roundtrip():
    cmd = CodexAgentOptions(
        session_id="abc",
        resume=True,
        model="gpt-5.2",
        permission_mode="default",
        skill_names=["reviewer"],
        workdir="/repo",
        env_vars={"X": "1"},
        add_dirs=["/extra"],
        json_stream=False,
        ephemeral=False,
    )
    cmd.fork_session_id = "parent-session"
    cmd.system_prompt_file = "/tmp/system-prompt"
    cmd.developer_instructions = "launch derived"
    cmd.extra_config_overrides = [("provider.name", "runtime")]
    cmd.bypass_hook_trust = True
    data = cmd.to_json()
    loaded = CodexAgentOptions.from_json(data)

    assert data == {
        "workdir": "/repo",
        "env_vars": {"X": "1"},
        "worker_type": "codex",
        "session_id": "abc",
        "fork_session_id": "parent-session",
        "resume": True,
        "model": "gpt-5.2",
        "permission_mode": "default",
        "skill_names": ["reviewer"],
        "add_dirs": ["/extra"],
        "json_stream": False,
        "ephemeral": False,
    }
    assert loaded.to_json() == data


def test_launch_only_config_fields_emit_process_local_overrides():
    cmd = CodexAgentOptions(workdir="/repo")
    cmd.developer_instructions = "Review O'Brien's change"
    cmd.extra_config_overrides = [("model_provider", "openrouter")]

    argv, _env = cmd.to_spawn_args()

    assert "developer_instructions=\"Review O'Brien's change\"" in argv
    assert 'model_provider="openrouter"' in argv


def test_factory_returns_codex_cli_cmd():
    cmd = factory({"resume": True, "session_id": "x"}, worker_type="codex")

    assert isinstance(cmd, CodexAgentOptions)
    assert cmd.resume is True
    assert cmd.session_id == "x"


def test_from_json_defaults():
    cmd = CodexAgentOptions.from_json({})

    assert cmd.session_id is None
    assert cmd.resume is False
    assert cmd.model is None
    assert cmd.permission_mode == "bypassPermissions"
    assert cmd.skill_names == []
    assert cmd.workdir is None
    assert cmd.env_vars == {}
    assert cmd.add_dirs == []
    assert cmd.json_stream is True
    assert cmd.ephemeral is True


@pytest.mark.parametrize("json_stream", [True, False])
def test_worker_path_is_handed_to_codex_as_its_shell_path(json_stream, monkeypatch):
    from flow_sdk.builtin.agentic_process.cli_drivers.codex import cli as codex_cli

    monkeypatch.setattr(codex_cli, "worker_bin_folder", lambda worker_type: None)
    pinned = "/backend/.venv/bin:/usr/bin"
    flags = CodexAgentOptions(workdir="/repo", env_vars={"PATH": pinned}, json_stream=json_stream)._emit_flags()

    assert f'shell_environment_policy.set.PATH="{pinned}"' in flags
    assert "allow_login_shell=false" in flags


def test_shell_path_is_the_spawn_path_with_the_codex_folder_behind_the_pin(monkeypatch):
    from flow_sdk.builtin.agentic_process.cli_drivers import cli_worker_base_driver as base
    from flow_sdk.builtin.agentic_process.cli_drivers.codex import cli as codex_cli

    monkeypatch.setattr(codex_cli, "worker_bin_folder", lambda worker_type: "/nvm/bin")
    env_vars = {"PATH": "/backend/.venv/bin:/usr/bin"}
    flags = CodexAgentOptions(workdir="/repo", env_vars=env_vars)._emit_flags()

    spawn_path = base.insert_capability_path_dir("/nvm/bin", env_vars["PATH"])
    assert f'shell_environment_policy.set.PATH="{spawn_path}"' in flags


def test_no_worker_path_adds_no_shell_path_override():
    flags = CodexAgentOptions(workdir="/repo")._emit_flags()

    assert not any("shell_environment_policy" in f or "allow_login_shell" in f for f in flags)


@pytest.mark.parametrize("said, about", [
    (b"6l\x1b]9;Approval requested: touch a.txt; sleep 8\x07\x1b[?2026h", b"touch a.txt; sleep 8"),
    (b"\x1b]9;Codex wants to edit a.txt\x1b\\", b"Codex wants to edit a.txt"),
    (b"\x1b]9;Agent turn complete\x07", None),
])
def test_the_announcement_says_what_it_asks_about(said, about):
    found = CodexDriver.pty_permission_pattern.search(said)
    assert (found and found[1]) == about

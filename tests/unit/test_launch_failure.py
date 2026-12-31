import asyncio  # noqa: E401
import json
import logging
import os
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process import agentic_process as ap
from flow_sdk.builtin.agentic_process.cli_drivers import api_auth, headless_turn, llm_source
from flow_sdk.builtin.agentic_process.cli_drivers import cli_worker_base_driver as base
from flow_sdk.builtin.agentic_process.cli_drivers.claude import launch_screen as screen
from flow_sdk.builtin.agentic_process.cli_drivers.claude import trust
from flow_sdk.builtin.agentic_process.cli_drivers.claude.stream_worker import ClaudeCLIStreamWorker
from flow_sdk.builtin.agentic_process.cli_drivers.replay_envelope import final_end_frame, status_frame
from flow_sdk.builtin.agentic_process.launch_health import (
    BLOCKING_CODES,
    CODE_TABLE,
    LaunchError,
    LaunchErrorCode,
    code_for_refusal,
)
from flow_sdk.cli.auth import lm_api_keys
from flow_sdk.core.status import InstallState, LoginState
from flow_sdk.flowpad_types.enums.lm_provider_enums import LMApiProvider
from flow_sdk.fs_store.operations import claude_settings
from flow_sdk.responses.response import ApiSuccessResponse
from flow_sdk.schema.data_spec.llm_source_spec import LLMSource
from tests.utils.fake_cli import patch_build_spawn

ADD_DIR = " Adding a new directory:\n /x/assets\n This session hasn't worked here before. Is this a directory you created or one you trust?\n"
TRUST = " Accessing workspace:\n C:\\Users\\qa\\proj\n Is this a project you created or one you trust?\n ❯ No, exit\n   Yes, I trust this folder\n"
REFUSALS = {
    "not_installed": "not_installed",
    "no_key": "signed_out",
    "": "signed_out",
    "key_rejected": "key_rejected",
    "cli_crashed": "cli_crashed",
    "budget_not_ready": "budget_not_ready",
    "budget_used": "budget_used",
    "pinned_elsewhere": "pinned_source_unavailable",
}


def use_native_claude_home(monkeypatch, home: Path) -> NS:
    """Claude's own ``<home>/.claude``, no Claude-home override: a worker reads ``<home>/.claude.json``."""
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    for name in ("FLOWPAD_CLAUDE_HOME", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(name, raising=False)
    return NS(user_home=home, claude_home=home / ".claude", claude_settings_json_path=home / ".claude" / "settings.json")


def use_custom_claude_home(monkeypatch, claude_home: Path) -> NS:
    """``FLOWPAD_CLAUDE_HOME`` set: Flowpad pins ``CLAUDE_CONFIG_DIR`` and a worker reads ``<claude_home>/.claude.json``."""
    monkeypatch.setenv("FLOWPAD_CLAUDE_HOME", str(claude_home))
    return NS(user_home=Path.home(), claude_home=claude_home, claude_settings_json_path=claude_home / "settings.json")


src = lambda code: LLMSource(endpoint_typeid=f"llm_endpoint-{code}", reason="r", reason_code=code)  # noqa: E731


def test_contract_tables():
    assert len(CODE_TABLE) == 15 and CODE_TABLE["budget_not_ready"] == (
        "transient_error",
        "wait",
    )  # the contract's table
    assert CODE_TABLE["budget_used"] == ("config_error", "upgrade")  # a spent budget needs a person, never a relaunch
    # Claude's "Make auto mode your default permission mode?" waits on the person like its other launch prompts.
    assert CODE_TABLE["auto_mode_suggestions"] == ("config_error", "dismiss_auto_mode_suggestions")
    assert "auto_mode_suggestions" in BLOCKING_CODES
    for code, (health, fix) in CODE_TABLE.items():
        wire = LaunchError.of(LaunchErrorCode(code)).wire(
            "blocked", evidence="x" * 3000, facts={"folder": "/p", "provider": ""}
        )
        assert (wire["fix"], wire["health"], wire["facts"], len(wire["evidence"])) == (
            fix,
            health,
            {"folder": "/p"},
            2048,
        )
    assert {r: str(code_for_refusal(r)) for r in REFUSALS} == REFUSALS
    for sources, flag, code in (
        (["not_installed", "no_key"], False, "not_installed"),
        (["signed_out", "key_rejected"], False, "key_rejected"),
        (["signed_out"], True, "budget_not_ready"),
        (["signed_out", "budget_used"], False, "budget_used"),
    ):
        exc = llm_source.LLMSourceError("claude", [src(c) for c in sources])
        exc.budget_not_ready = flag
        wrapped = base.WorkerSpawnError("claude", "no source")
        wrapped.__cause__ = exc  # a spawn refused for funding is classified by its funding error
        assert str(LaunchError.classify(wrapped).code) == code


def test_a_budget_without_the_model_size_is_not_an_install():
    """The size refusals reuse WorkerSpawnError but say why: "Install" would not fix a budget's missing size."""
    spec, budget = NS(native_tiers={}, slug_prefix=""), NS(endpoint_typeid="llm_endpoint-x", name="")
    for tier in ("lg", None):  # a size asked for (mismatch) / the default size, undeclared
        with pytest.raises(base.WorkerSpawnError) as refused:
            api_auth._slug_for("claude", spec, {}, budget, tier)
        wire = LaunchError.classify(refused.value).wire()
        assert (wire["code"], wire["health"], wire["fix"]) == ("model_unavailable", "config_error", "ask_owner")
    assert LaunchError.classify(base.WorkerSpawnError("claude", "not installed")).code == "not_installed"


@pytest.mark.asyncio
async def test_missing_endpoint_credential_classifies_as_signed_out():
    """A funded endpoint with no stored credential is signed_out, never not_installed."""
    from flow_sdk.builtin.llm_endpoint import LLMEndpointKind

    endpoint = NS(
        kind=LLMEndpointKind.API_KEY,
        provider=LMApiProvider.OPENROUTER.value,
        resolve_api_key=lambda allow_environment=False: None,
    )
    source = NS(endpoint_typeid="llm_endpoint-x", name="OpenRouter")
    with pytest.raises(base.WorkerSpawnError) as refused:
        await api_auth.binding_for_candidate("codex", (endpoint, source))
    assert LaunchError.classify(refused.value).code == LaunchErrorCode.SIGNED_OUT


AUTO_MODE_SUGGESTIONS = (
    " Make auto mode your default permission mode?\n"
    " ❯ Yes, set auto mode as my default permission mode\n"
    "   No, keep bypass permissions\n"
)


def test_screens():
    for text, verdict in (
        (TRUST, "folder_not_trusted"),
        (ADD_DIR, "folder_not_trusted"),
        (" Choose the text style that looks best", "first_run_setup"),
        ("Claude Code running in Bypass Permissions mode", "bypass_warning"),
        (AUTO_MODE_SUGGESTIONS, "auto_mode_suggestions"),
        (AUTO_MODE_SUGGESTIONS + '│ ❯ Try "fix lint" │', "ready"),
        (TRUST + '│ ❯ Try "fix lint" │', "ready"),
        ("Welcome to Claude Code", None),
    ):
        assert screen.classify(text) == verdict


def test_prepare_claude_launch_pretrusts_workdir_and_honors_custom_claude_home(monkeypatch, tmp_path):
    import flow_sdk.config as config
    from flow_sdk.builtin.agentic_process.cli_drivers.claude.cli import ClaudeAgentOptions

    home, claude_home, data, assistant, workdir, extra = (
        tmp_path / n for n in ("home", "custom_claude", "data", "assistant", "workdir", "extra")
    )
    for d in (home, claude_home, workdir, extra):
        d.mkdir(parents=True)
    settings = NS(**vars(use_custom_claude_home(monkeypatch, claude_home)), instance_dir=data, records_root=data / "records")
    [monkeypatch.setattr(mod, "get_instance_settings", lambda: settings) for mod in (trust, claude_settings)]
    monkeypatch.setattr(config, "instance_temp_dir", lambda *parts: tmp_path.joinpath("temp", *parts))
    monkeypatch.setattr(config, "flowpad_assistant_project_root", lambda: assistant)

    opts = ClaudeAgentOptions(
        workdir=str(workdir),
        add_dirs=[str(assistant), str(extra)],
        permission_mode="bypassPermissions",
    )
    opts.prepare_launch(str(workdir))

    assert not (home / ".claude.json").exists()
    custom_json = claude_home / ".claude.json"
    assert custom_json.exists()
    written = json.loads(custom_json.read_text(encoding="utf-8"))
    # First-run setup, the bypass warning and the auto-mode suggestion stay the person's answers, on the launch card.
    assert "hasCompletedOnboarding" not in written
    assert "bypassPermissionsModeAccepted" not in written
    assert "hasSeenAutoDefaultNudge" not in written
    assert trust.claude_trusts(str(assistant)) is True  # Flowpad's own folder, trusted in the custom home
    assert not (claude_home / "settings.json").exists()
    # The workdir's trust is the person's step; an added folder that is not Flowpad's still gets Claude's prompt.
    assert trust.claude_trusts(str(workdir)) is False
    assert trust.claude_trusts(str(extra)) is False


async def test_accept_bypass_fix_writes_claudes_answers_into_a_custom_claude_home(monkeypatch, tmp_path):
    """The launch card's Allow: Claude Code 2.1+ reads the bypass answer from ``<claude_home>/settings.json``."""
    home, claude_home = tmp_path / "home", tmp_path / "custom_claude"
    for d in (home, claude_home):
        d.mkdir()
    settings = use_custom_claude_home(monkeypatch, claude_home)
    monkeypatch.setattr(claude_settings, "get_instance_settings", lambda: settings)

    await screen.apply_launch_fix("accept_bypass", None)

    written = json.loads((claude_home / ".claude.json").read_text(encoding="utf-8"))
    assert written["bypassPermissionsModeAccepted"] and "hasSeenAutoDefaultNudge" not in written  # its own question only
    assert json.loads((claude_home / "settings.json").read_text(encoding="utf-8"))["skipDangerousModePermissionPrompt"]
    assert not (home / ".claude.json").exists()


async def test_accept_bypass_fix_writes_through_symlinked_claude_files(monkeypatch, tmp_path):
    """A dotfiles setup: the answers land in the linked files, and both links stay links."""
    claude_home, dotfiles = tmp_path / "custom_claude", tmp_path / "dotfiles"
    for d in (claude_home, dotfiles):
        d.mkdir()
    for name in (".claude.json", "settings.json"):
        (dotfiles / name).write_text('{"kept": true}', encoding="utf-8")
        (claude_home / name).symlink_to(dotfiles / name)
    settings = use_custom_claude_home(monkeypatch, claude_home)
    monkeypatch.setattr(claude_settings, "get_instance_settings", lambda: settings)

    await screen.apply_launch_fix("accept_bypass", None)

    for name, answer in (
        (".claude.json", "bypassPermissionsModeAccepted"),
        ("settings.json", "skipDangerousModePermissionPrompt"),
    ):
        assert (claude_home / name).is_symlink()
        assert json.loads((dotfiles / name).read_text(encoding="utf-8")) == {"kept": True, answer: True}


async def test_dismiss_auto_mode_suggestions_fix_answers_no_for_the_person(monkeypatch, tmp_path):
    """The launch card's answer to "Make auto mode your default permission mode?": No, keep the current mode."""
    settings = use_native_claude_home(monkeypatch, tmp_path)
    monkeypatch.setattr(claude_settings, "get_instance_settings", lambda: settings)

    await screen.apply_launch_fix("dismiss_auto_mode_suggestions", None)

    assert json.loads((tmp_path / ".claude.json").read_text(encoding="utf-8")) == {"hasSeenAutoDefaultNudge": True}
    assert not settings.claude_settings_json_path.exists()


def test_mounted_dirs_trusted_before_launch(monkeypatch, tmp_path):
    import flow_sdk.config as config
    from flow_sdk.builtin.agentic_process.cli_drivers.claude.cli import ClaudeAgentOptions

    home, data, assistant, dep, other = (tmp_path / n for n in ("home", "data", "assistant", "dep", "other"))
    settings = NS(**vars(use_native_claude_home(monkeypatch, home)), instance_dir=data, records_root=data / "records")
    [monkeypatch.setattr(mod, "get_instance_settings", lambda: settings) for mod in (trust, claude_settings)]
    monkeypatch.setattr(config, "instance_temp_dir", lambda *parts: tmp_path.joinpath("temp", *parts))
    monkeypatch.setattr(config, "flowpad_assistant_project_root", lambda: assistant)
    home.mkdir()
    # A trusted folder above a dependency does not cover it: Claude still asks for a git repository inside it.
    (home / ".claude.json").write_text(
        json.dumps({"projects": {str(tmp_path.resolve()): {"hasTrustDialogAccepted": True}}})
    )
    sessions = data / "records" / "agentic_process"
    project = data / "workspace" / "my-project"  # the person's own project, inside the instance folder
    mounted = [assistant, sessions / "p1" / "execution" / "assets", dep, other, project]
    ClaudeAgentOptions(add_dirs=[str(p) for p in mounted]).prepare_launch(None, [str(dep)])
    trusted = {Path(k) for k in json.loads((home / ".claude.json").read_text())["projects"]}
    assert trusted == {p.resolve() for p in (tmp_path, sessions, assistant, dep)}  # product folders + the dependency
    assert screen.trust_prompt_folder(ADD_DIR) == "/x/assets"


def test_headless_turn_failure():
    retry401 = {"type": "system", "subtype": "api_retry", "error_status": 401, "error": "authentication_failed"}
    for events, returncode, code in (
        ([retry401], None, "key_rejected"),
        ([retry401, {"type": "result", "is_error": False, "result": "done"}], None, None),  # retried past it
        ([], 1, "cli_crashed"),
        ([{"type": "result", "is_error": True, "result": "Not logged in · Please run /login"}], 1, "signed_out"),
        ([{"type": "result", "is_error": True, "result": "API Error: 500"}], 1, None),
    ):
        (worker := ClaudeCLIStreamWorker())._proc = NS(returncode=returncode) if returncode else None
        [worker._observe_session_events(event) for event in events]
        assert (str(f[0].code) if (f := worker.turn_failure()) else None) == code


def test_funding_verdicts(monkeypatch):
    lm_api_keys.mark_key_rejected("openrouter", "401 User not found.", "****abcd")
    spec = NS(supported_providers=[LMApiProvider.OPENROUTER])
    assert llm_source._key_sources(spec, {}, {"openrouter"}, {})[0].source.reason_code == "key_rejected"
    lm_api_keys.mark_key_rejected("openrouter", None)
    assert llm_source._key_sources(spec, {}, {"openrouter"}, {})[0].source.eligible
    monkeypatch.setitem(llm_source.CLI_CRASHES, "claude", "Error: Cannot find module")
    assert (
        llm_source._device_source("claude", InstallState.INSTALLED, LoginState.SIGNED_IN).source.reason_code
        == "cli_crashed"
    )
    for top, pending, code in (
        ("signed_out", True, "budget_not_ready"),
        ("signed_out", False, "signed_out"),
        ("cli_crashed", True, "cli_crashed"),
    ):
        monkeypatch.setattr(llm_source, "_hub_budget_pending", lambda: pending)
        refused = NS(source=NS(reason_code=top, reason="why", rank=0, origin=None))
        assert llm_source._blocked([refused], "claude")[0] == code


def recorder(seen, value=None):
    async def call(*a, **k):
        seen.append(value)
        return ApiSuccessResponse(data={}) if isinstance(value, str) else value

    return call


async def test_headless_crash_latches_before_end_once():
    await (proc := AgenticProcess(id=str(uuid.uuid4()), status="running", pty_mode=False)).save()
    (worker := ClaudeCLIStreamWorker())._proc = NS(returncode=1)
    for frame, code in ((status_frame("exit-error", "x"), None), (final_end_frame(), "cli_crashed")):
        await base.latch_turn_failure(proc, worker, frame)
        assert ((await AgenticProcess.get_by_id(proc.id)).launch_failure or {}).get("code") == code


async def test_an_answered_turn_clears_a_stale_sign_in_card():
    await (proc := AgenticProcess(id=str(uuid.uuid4()), status="running", pty_mode=False)).save()
    proc.latch_launch_failure(LaunchError.of(LaunchErrorCode.SIGNED_OUT, "401"), phase="first_turn")
    worker = ClaudeCLIStreamWorker()
    worker._observe_session_events({"type": "result", "is_error": False, "result": "done"})
    await base.latch_turn_failure(proc, worker, final_end_frame())
    assert (await AgenticProcess.get_by_id(proc.id)).launch_failure is None


async def test_cli_killed_mid_turn_by_quitting_flowpad_is_not_a_crash(monkeypatch, tmp_path):
    """Quitting Flowpad from Activity Monitor (not a graceful stop) SIGTERMs the CLI mid-turn. Nothing crashed,
    so the chat must stay sendable: a latched FAILED outlives the restart and refuses every later message."""
    (cli := tmp_path / "claude.py").write_text(
        "import json, os, signal\n"
        "signal.signal(signal.SIGTERM, lambda *_: os._exit(143))\n"  # the code the real CLI left: 143
        "print(json.dumps({'type': 'system', 'subtype': 'init', 'session_id': 's'}), flush=True)\n"
        "os.kill(os.getpid(), signal.SIGTERM)\n"
        "signal.pause()\n"
    )
    patch_build_spawn(
        monkeypatch, ClaudeCLIStreamWorker, [sys.executable, str(cli)], env=dict(os.environ), stdin="hi\n"
    )
    await (proc := AgenticProcess(id=str(uuid.uuid4()), status="running", pty_mode=False)).save()
    turn_over = asyncio.Event()

    async def finished():
        turn_over.set()

    await headless_turn.run_headless_turn(
        NS(name="claude"),
        proc,
        ClaudeCLIStreamWorker(),
        prompt="hi",
        context=base.AgenticContext(workdir=str(tmp_path)),
        logger=logging.getLogger(__name__),
        on_turn_finally=finished,
    )
    await turn_over.wait()

    latched = await AgenticProcess.get_by_id(proc.id)
    assert (latched.launch_failure, latched.status != "failed") == (None, True)


async def test_blocking_prompt_then_exit_latches_without_respawn_and_trust_fix_relaunches(monkeypatch, tmp_path):
    from flow_sdk.app.actions.watch_registry import add_watch, remove_watch
    from flow_sdk.server.pty_recovery import run_pty_recovery

    seen = []
    monkeypatch.setattr(AgenticProcess, "start_pty", recorder(seen, "start"))
    monkeypatch.setattr(AgenticProcess, "exit", recorder(seen, "exit"))
    settings = use_native_claude_home(monkeypatch, tmp_path)
    [monkeypatch.setattr(mod, "get_instance_settings", lambda: settings) for mod in (trust, claude_settings)]
    await (
        proc := AgenticProcess(
            id=str(uuid.uuid4()), status="running", workdir=str(tmp_path), shell_id=str(uuid.uuid4())
        )
    ).save()
    await proc._apply_launch_screen("folder_not_trusted", TRUST, screen)
    got = await AgenticProcess.get_by_id(proc.id)
    assert (
        got.pending_user_input() == {"kind": "launch_blocked", "code": "folder_not_trusted"}
        and got.start_failure is None
    )
    (
        add_watch("c", f"agentic_process:{proc.id}"),
        await run_pty_recovery(),
        remove_watch("c", f"agentic_process:{proc.id}"),
    )
    assert seen == []  # never respawned onto the same prompt
    monkeypatch.setattr(
        ap, "get_current_request_info", lambda: NS(get_post_data=recorder([], {"fix": "trust_folder"}), action="x")
    )
    assert isinstance(await got.http_resolve_launch_failure(), ApiSuccessResponse) and seen == ["exit", "start"]
    assert json.loads((tmp_path / ".claude.json").read_text())["projects"] and trust.claude_trusts(str(tmp_path))
    coros = []
    monkeypatch.setattr(ap.asyncio, "run_coroutine_threadsafe", lambda coro, loop: coros.append(coro))
    monkeypatch.setattr(ap, "_release_after_armed_flush", lambda p: None)
    await got._apply_launch_screen("bypass_warning", "running in Bypass Permissions mode", screen)
    got._make_pty_exit_callback()(1)  # "No, exit"
    await coros[0]
    got = await AgenticProcess.get_by_id(proc.id)
    assert (got.status, got.launch_failure["code"], got.launch_blocked()) == (
        "error.bypass_warning",
        "bypass_warning",
        None,
    )


@pytest.mark.parametrize("kind, code", [("api_key", "key_rejected"), ("device", "signed_out")])
async def test_refused_credential_marks_only_a_stored_key(monkeypatch, kind, code):
    source = NS(detail="****", endpoint_typeid="paid", eligible=False)
    paid = llm_source.Candidate(NS(kind=kind, provider="x"), source)
    monkeypatch.setattr(llm_source, "list_llm_candidates", recorder([], [paid]))
    proc = AgenticProcess(id=str(uuid.uuid4()), status="running", resolved_llm_endpoint_typeid="paid")
    await proc.save()
    await base.latch_credential_failure(proc, LaunchError.of(LaunchErrorCode.KEY_REJECTED, "401"), "401")
    assert (proc.launch_failure["code"], "x" in lm_api_keys.KEY_REJECTIONS) == (code, kind == "api_key")
    lm_api_keys.mark_key_rejected("x", None)
    # The refused login is recorded on the shared row; later tests sign in on it.
    from flow_sdk.builtin.capability import Capability

    cap = await Capability.get_by_kind("harness.claude.cli")
    assert bool(cap.login_denied) == (kind == "device")
    cap.login_denied, cap.login_state = False, None
    await cap.save(notify=False)

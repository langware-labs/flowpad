"""A model read follows the native session without producing a launch or saving a choice."""

import json
import sqlite3
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from flow_sdk import instance_settings
from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.agentic_process import AgenticProcess
from flow_sdk.fs_store.record_paths import shadow_dir_for

pytestmark = pytest.mark.asyncio


@pytest.fixture
def homes(tmp_path, monkeypatch):
    settings = replace(
        instance_settings.get_instance_settings(),
        codex_config_path=tmp_path / "config.toml",
        codex_sessions_dir=tmp_path / "rollouts",
        claude_settings_json_path=tmp_path / "settings.json",
        claude_managed_settings_path=tmp_path / "managed-settings.json",
        copilot_session_state_dir=tmp_path / "copilot",
        opencode_data_dir=tmp_path,
    )
    monkeypatch.setattr(instance_settings, "get_instance_settings", lambda: settings)
    monkeypatch.delenv("ANTHROPIC_MODEL", raising=False)
    return settings


def _process(worker, cwd, **kwargs):
    return AgenticProcess(
        id=mint_uuid(), worker_type=worker, workdir=str(cwd), pty_mode=worker != "deepagents", **kwargs,
    )


async def test_codex_settings_and_trust_are_scoped_to_the_process(homes, tmp_path):
    root = tmp_path / "repo"
    (root / ".git").mkdir(parents=True)
    child = root / "nested"
    for directory, model in [(root, "root"), (child, "nested")]:
        (directory / ".codex").mkdir(parents=True)
        (directory / ".codex/config.toml").write_text(f'model = "{model}"')
    user = _process("codex", child, cli_config={"permission_mode": "default", "model": "na"})
    assert (await user.current_model_action()).data == {"model": None}
    homes.codex_config_path.write_text('model = "user"')
    assert await user.get_current_model() == "user"
    homes.codex_config_path.write_text(f'model = "user"\n[projects."{root.resolve()}"]\ntrust_level = "trusted"')
    assert await user.get_current_model() == "nested"
    other = _process("codex", tmp_path, cli_config={"model": "override"})
    assert await other.get_current_model() == "override"
    assert await user.get_current_model() == "nested"


async def test_codex_picker_switch_wins_without_saving_or_restarting(homes, tmp_path, monkeypatch):
    proc = _process("codex", tmp_path, session_id=mint_uuid(), cli_config={"model": "na"})
    proc._record_worker_started_at("2026-01-01T00:00:00Z")
    proc.resolved_model_slug = "launch"
    proc.last_started_snapshot = {"worker": {"model": "na"}}
    homes.codex_sessions_dir.mkdir()
    path = homes.codex_sessions_dir / f"rollout-a-{proc.session_id}.jsonl"
    path.write_text('{"type":"turn_context","timestamp":"2025-01-01T00:00:00Z","payload":{"model":"old"}}\n')
    monkeypatch.setattr(AgenticProcess, "save", AsyncMock())
    monkeypatch.setattr(AgenticProcess, "send", AsyncMock())
    assert await proc.get_current_model() == "launch"
    for model in ("first", "second"):
        with path.open("a") as stream:
            stream.write(json.dumps({"type": "turn_context", "payload": {"model": model}}) + "\n")
            stream.write('{"type":"event_msg","payload":{"model":"ignore"}}\n')
        assert (await proc.current_model_action()).data == {"model": model}
    assert proc.cli_config == {"model": "na"} and proc.resolved_model_slug == "launch"
    assert proc.last_started_snapshot == {"worker": {"model": "na"}} and not proc.restart_required
    proc.save.assert_not_awaited()
    proc.send.assert_not_awaited()


async def test_claude_environment_project_settings_and_latest_main_answer(homes, tmp_path, monkeypatch):
    proc = _process("claude_code", tmp_path)
    homes.claude_settings_json_path.write_text('{"model":"user"}')
    assert await proc.get_current_model() == "user"
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude/settings.local.json").write_text('{"model":"project"}')
    assert await proc.get_current_model() == "project"
    proc.cli_config = {"env_vars": {"ANTHROPIC_MODEL": "env"}}
    assert await proc.get_current_model() == "env"
    proc.session_id = mint_uuid()
    path = tmp_path / "session.jsonl"
    monkeypatch.setattr(proc.driver, "transcript_path", lambda _: path)
    proc.resolved_model_slug = "first"
    path.write_text(
        '{"type":"assistant","message":{"model":"second"}}\n'
        '{"type":"assistant","isSidechain":true,"message":{"model":"child"}}\n'
        '{"type":"assistant","message":{"model":"<synthetic>"}}\n'
        '{"partial":'
    )
    assert await proc.get_current_model() == "second"


async def test_copilot_model_change_precedes_next_turn(homes, tmp_path):
    proc = _process("copilot", tmp_path, session_id=mint_uuid())
    path = homes.copilot_session_state_dir / proc.session_id / "events.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text(
        '{"type":"assistant.message","data":{"model":"first"}}\n'
        '{"type":"session.model_change","data":{"newModel":"second"}}\n'
    )
    assert await proc.get_current_model() == "second"


async def test_opencode_reads_only_this_sessions_message_without_creating_projection(homes, tmp_path):
    proc = _process("opencode", tmp_path, session_id="ses_main")
    db = sqlite3.connect(homes.opencode_data_dir / "opencode.db")
    db.execute("CREATE TABLE message (session_id TEXT, time_created INTEGER, data TEXT)")
    for i, session in enumerate(("ses_main", "ses_other")):
        data = {"role": "assistant", "modelID": f"model{i}", "providerID": "provider"}
        db.execute("INSERT INTO message VALUES (?,?,?)", (session, i, json.dumps(data)))
    db.commit()
    db.close()
    assert await proc.get_current_model() == "provider/model0"
    assert not shadow_dir_for("agentic_process", proc.id).exists()


async def test_deepagents_fallback_scoped_to_exact_session(tmp_path):
    proc = _process("deepagents", tmp_path, session_id=mint_uuid())
    proc.resolved_model_slug = "launch"
    directory = shadow_dir_for("agentic_process", proc.id)
    assert await proc.get_current_model() == "launch"
    assert not directory.exists()
    directory.mkdir(parents=True)
    path = directory / "deepagents_transcript.jsonl"
    path.write_text(
        json.dumps({"type": "init", "session_id": proc.session_id, "model": "fallback"}) + "\n"
        '{"type":"init","session_id":"other","model":"ignore"}\n'
    )
    assert await proc.get_current_model() == "fallback"

"""The tests' Claude launch seed puts back only what it changed in the developer's Claude config."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from flow_sdk.fs_store.operations import claude_settings
from flow_sdk.fs_store.operations.claude_settings import claude_project_key
from tests.utils import claude_launch_seed
from tests.utils.claude_launch_seed import ClaudeLaunchSeed


@pytest.fixture
def claude_home(monkeypatch, tmp_path: Path) -> Path:
    home = tmp_path / "claude-home"
    home.mkdir()
    monkeypatch.setenv("FLOWPAD_CLAUDE_HOME", str(home))  # Flowpad pins CLAUDE_CONFIG_DIR: Claude reads home/.claude.json
    settings = SimpleNamespace(claude_home=home, claude_settings_json_path=home / "settings.json")
    for module in (claude_settings, claude_launch_seed):
        monkeypatch.setattr(module, "get_instance_settings", lambda: settings)
    return home


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data), encoding="utf-8")


def test_restore_puts_back_only_the_seeded_keys(claude_home: Path, tmp_path: Path):
    known, fresh = tmp_path / "known", tmp_path / "fresh"
    known_key, fresh_key = claude_project_key(str(known)), claude_project_key(str(fresh))
    write(claude_home / ".claude.json", {"theme": "light", "projects": {known_key: {"hasTrustDialogAccepted": False, "history": [1]}}})
    write(claude_home / "settings.json", {"model": "opus"})

    seed = ClaudeLaunchSeed()
    seed.seed(trust_folders=[str(known), str(fresh)], onboarding=True, bypass=True, dismiss_auto_mode_suggestions=True)
    seeded = read(claude_home / ".claude.json")
    assert seeded["projects"][known_key]["hasTrustDialogAccepted"] is seeded["projects"][fresh_key]["hasTrustDialogAccepted"] is True
    assert seeded["hasCompletedOnboarding"] is seeded["bypassPermissionsModeAccepted"] is seeded["hasSeenAutoDefaultNudge"] is True
    assert read(claude_home / "settings.json")["skipDangerousModePermissionPrompt"] is True

    # Claude and the developer's other sessions keep writing these files while the tests run.
    during = read(claude_home / ".claude.json")
    during["numStartups"] = 7
    during["projects"][known_key]["lastCost"] = 1.5
    write(claude_home / ".claude.json", during)
    write(claude_home / "settings.json", {**read(claude_home / "settings.json"), "effortLevel": "high"})

    seed.restore()

    assert read(claude_home / ".claude.json") == {
        "theme": "light",
        "numStartups": 7,
        "projects": {known_key: {"hasTrustDialogAccepted": False, "history": [1], "lastCost": 1.5}},
    }
    assert read(claude_home / "settings.json") == {"model": "opus", "effortLevel": "high"}


def test_files_the_seed_created_are_removed_and_nested_seeds_unwind(claude_home: Path, tmp_path: Path):
    seed = ClaudeLaunchSeed()
    seed.seed(trust_folders=[str(tmp_path)], onboarding=True, bypass=True)
    seed.seed(trust_folders=[str(tmp_path)])  # a launch in an already-seeded folder

    seed.restore()

    assert not (claude_home / ".claude.json").exists()
    assert not (claude_home / "settings.json").exists()


def test_the_command_line_seeds_and_restores_through_a_state_file(claude_home: Path, tmp_path: Path):
    write(claude_home / ".claude.json", {"hasCompletedOnboarding": False})
    state = tmp_path / "state.json"

    claude_launch_seed.main(["seed", "--state", str(state), "--trust", str(tmp_path), "--onboarding"])
    claude_launch_seed.main(["seed", "--state", str(state), "--bypass", "--dismiss-auto-mode-suggestions"])
    assert read(claude_home / ".claude.json")["hasCompletedOnboarding"] is True

    claude_launch_seed.main(["restore", "--state", str(state)])

    assert read(claude_home / ".claude.json") == {"hasCompletedOnboarding": False}
    assert not (claude_home / "settings.json").exists()
    assert not state.exists()

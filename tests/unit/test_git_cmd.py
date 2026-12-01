"""`flow git status` / `setup`: what they say when plain git cannot carry the live sign-in."""

import json

import pytest
from typer.testing import CliRunner

from flow_sdk.cli.commands import git_cmd
from flow_sdk.utils import flowpad_git as fg

SESSION_TOKEN = {"username": "flowpad", "password": "eyJh.eyJz.sig"}  # a password sign-in: Bearer only


@pytest.fixture
def installed(monkeypatch):
    monkeypatch.setattr(fg, "hub_git_origin", lambda: "https://hub.example.test")
    monkeypatch.setattr(fg, "configure_flowpad_git", lambda: True)
    monkeypatch.setattr(fg, "is_flowpad_git_configured", lambda: True)
    monkeypatch.setattr(fg, "get_flowpad_credentials", lambda: SESSION_TOKEN)


def _run(command):
    result = CliRunner().invoke(git_cmd.git_app, [command])
    return result.exit_code, json.loads(result.stdout.strip().splitlines()[-1]) if result.stdout.strip() else {}, result.output


def test_a_session_sign_in_on_a_git_too_old_to_carry_it_is_not_reported_as_working(installed, monkeypatch):
    """The helper answers such a git nothing, so plain git fails — while status said signed in and
    setup exited 0."""
    monkeypatch.setattr(fg, "_git_version", lambda: (2, 39), raising=False)

    _, status, _ = _run("status")
    assert "2.46" in (status.get("blocker") or "")

    code, _, output = _run("setup")
    assert code == 1 and "GIT_TOO_OLD" in output


def test_the_same_sign_in_on_a_current_git_is_fine(installed, monkeypatch):
    monkeypatch.setattr(fg, "_git_version", lambda: (2, 47), raising=False)

    code, state, _ = _run("setup")
    assert code == 0 and "blocker" not in state

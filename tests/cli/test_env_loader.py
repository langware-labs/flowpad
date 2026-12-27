#!/usr/bin/env python3
"""
Tests for environment variable loading.
"""

import os
import pytest
from pathlib import Path
from flow_sdk.cli.env_loader import cli_init


def test_env_loader(tmp_path, monkeypatch):
    """
    Test that cli_init loads environment variables from .env.local
    """
    # Create a temp .env.local so the test is self-contained
    env_file = tmp_path / ".env.local"
    env_file.write_text("FOO=BAR\n")

    monkeypatch.delenv("FOO", raising=False)
    monkeypatch.delenv("FLOWPAD_SKIP_DOTENV", raising=False)

    # Verify FOO is not set before loading
    assert os.environ.get('FOO') is None, "FOO should not be set before cli_init"

    # Patch find_dotenv to return our isolated temp file (find_dotenv searches
    # from the calling module's directory, not cwd, so chdir alone won't work)
    monkeypatch.setattr("flow_sdk.cli.env_loader.find_dotenv", lambda *a, **kw: str(env_file))

    # Call cli_init to load .env.local
    cli_init()

    # Verify FOO is now set to BAR
    assert os.environ.get('FOO') == 'BAR', f"Expected FOO=BAR, got FOO={os.environ.get('FOO')}"

    print(f"✅ Environment variable loaded: FOO={os.environ.get('FOO')}")


def test_a_process_handed_its_environment_reads_no_dotenv(tmp_path, monkeypatch):
    """A hub's local node runs the checkout's ``flow``: the checkout's .env.local must not fill in what
    its launcher left out (it handed the node the developer's cloud login and channel tokens)."""
    env_file = tmp_path / ".env.local"
    env_file.write_text("FOO=BAR\n")
    monkeypatch.delenv("FOO", raising=False)
    monkeypatch.setenv("FLOWPAD_SKIP_DOTENV", "true")
    monkeypatch.setattr("flow_sdk.cli.env_loader.find_dotenv", lambda *a, **kw: str(env_file))

    cli_init()

    assert os.environ.get("FOO") is None


def test_a_name_from_the_clis_own_dotenv_is_not_the_callers(tmp_path, monkeypatch, capsys):
    """The home folder's .env.local held the real app's key under the name of a project's test key: the command got
    the real one, and the vault was never asked. A deploy's --value would have stored it."""
    import typer

    from flow_sdk.cli.commands import agent_cmd, secrets_cmd

    env_file = tmp_path / ".env.local"
    env_file.write_text("SHARED_NAME=home\nONLY_HOME=home\n")
    for name in ("SHARED_NAME", "ONLY_HOME", "FLOWPAD_SKIP_DOTENV"):
        monkeypatch.setenv(name, "")   # set first, so what cli_init loads is taken back after the test
        monkeypatch.delenv(name)
    monkeypatch.setenv("GIVEN", "caller")
    monkeypatch.setattr("flow_sdk.cli.env_loader.find_dotenv", lambda *a, **kw: str(env_file))
    monkeypatch.setattr("flow_sdk.cli.env_loader._from_dotenv", {})
    cli_init()
    asked, ran = [], {}
    monkeypatch.setattr(secrets_cmd, "discover_port", lambda **_: None)
    monkeypatch.setattr(secrets_cmd, "_project_id", lambda *_: "p")
    monkeypatch.setattr(secrets_cmd, "_call", lambda _verb, payload, **_: asked.extend(payload["names"]) or {
        "values": {"SHARED_NAME": "vault"}, "conflicts": [{"name": "GIVEN", "vault": "team", "credential": "acme"}],
    })
    monkeypatch.setattr(secrets_cmd.os, "execvpe", lambda _file, _args, env: ran.update(env))

    secrets_cmd.run_cmd("SHARED_NAME,GIVEN", ["true"])

    assert asked == ["SHARED_NAME"]
    said = capsys.readouterr().err
    assert said.startswith("warning: GIVEN has one value in this environment and another in vault team") and "caller" not in said
    assert (ran["SHARED_NAME"], ran["GIVEN"], "ONLY_HOME" in ran) == ("vault", "caller", False)
    assert agent_cmd._values_from_env(["CRED.GIVEN"]) == {"CRED": {"GIVEN": "caller"}}
    with pytest.raises(typer.Exit):
        agent_cmd._values_from_env(["CRED.SHARED_NAME"])

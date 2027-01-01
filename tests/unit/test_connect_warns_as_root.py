"""`flow connect` run as root warns: Claude Code refuses to run agents as root, and a deploy's files would be root's."""

import logging

import typer
from typer.testing import CliRunner

from flow_sdk.cli.commands import connect_cmd


def _run_as(monkeypatch, euid: int) -> str:
    from flow_sdk.cloud_client.client import ApiConfig
    from flow_sdk.core.compute import access_keys

    # connect's basicConfig(force=True) would leave the root logger writing to CliRunner's stream, closed after it
    monkeypatch.setattr(logging, "basicConfig", lambda **_: None)
    monkeypatch.setattr(connect_cmd.os, "geteuid", lambda: euid, raising=False)
    monkeypatch.setattr(ApiConfig, "from_env", classmethod(lambda cls: type("C", (), {"api_base_url": "https://hub"})))
    monkeypatch.setattr(access_keys, "this_machine_locked", lambda: False)
    monkeypatch.setattr(connect_cmd, "_machine_id", lambda: "m" * 16)

    def _stop(*args, **kwargs):  # the hub is not reached: stop right after the banner
        raise typer.Exit(0)

    monkeypatch.setattr(connect_cmd, "_current_hub_api_key", _stop)
    app = typer.Typer()
    app.command()(connect_cmd.connect)
    return CliRunner().invoke(app, []).output


def test_root_is_warned(monkeypatch):
    assert connect_cmd.ROOT_WARNING in _run_as(monkeypatch, 0)


def test_a_user_is_not_warned(monkeypatch):
    assert connect_cmd.ROOT_WARNING not in _run_as(monkeypatch, 1000)

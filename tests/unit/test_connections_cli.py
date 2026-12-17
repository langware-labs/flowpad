"""The connections CLI is a presenter over the shared connection core."""

from __future__ import annotations

import json

from typer.testing import CliRunner

from flow_sdk.cli.commands import connections_cmd
from flow_sdk.cli.flow_cli import app
from flow_sdk.schema.data_spec.connection_spec import (
    BrowserAuthorization,
    ConnectionCancelled,
    ConnectionConnectError,
    ConnectionResult,
    ConnectionSpec,
    ConnectionStage,
    ConnectionTestResult,
)


def _spec(provider: str, connected: bool = False) -> ConnectionSpec:
    return ConnectionSpec(
        provider=provider,
        display_name=provider.title(),
        credential_ref=f"{provider}_credentials",
        connected=connected,
    )


def test_connections_list_json_preserves_core_order(monkeypatch):
    async def rows(project_id: str = ""):
        return [_spec("slack"), _spec("google", True)]

    monkeypatch.setattr(connections_cmd, "list_connections", rows)
    result = CliRunner().invoke(app, ["connections", "list", "--json"])

    assert result.exit_code == 0
    assert [row["provider"] for row in json.loads(result.stdout)["connections"]] == ["slack", "google"]


def test_connections_connect_writes_one_success_json(monkeypatch):
    async def connect(_provider, _presenter, **_kw):
        return ConnectionResult(spec=_spec("slack", True), test=ConnectionTestResult(ok=True, identity="me"))

    monkeypatch.setattr(connections_cmd, "connect_provider", connect)
    result = CliRunner().invoke(app, ["connections", "connect", "slack", "--json"])

    assert result.exit_code == 0
    assert json.loads(result.stdout) == {
        "ok": True, "provider": "slack", "group": "", "connected": True, "identity": "me", "account_key": "",
    }


def test_connections_list_renders_typed_service_failure(monkeypatch):
    async def rows(project_id: str = ""):
        raise ConnectionConnectError("", ConnectionStage.SERVICE, "service_start_failed", "could not start")

    monkeypatch.setattr(connections_cmd, "list_connections", rows)
    result = CliRunner().invoke(app, ["connections", "list", "--json"])

    assert result.exit_code == connections_cmd.EXIT_SERVICE
    assert result.stdout == ""
    assert json.loads(result.stderr) == {
        "ok": False,
        "provider": "",
        "stage": "service",
        "code": "service_start_failed",
        "detail": "could not start",
    }


def test_connections_connect_maps_cancellation(monkeypatch):
    async def connect(_provider, _presenter, **_kw):
        raise ConnectionCancelled("slack", "browser closed")

    monkeypatch.setattr(connections_cmd, "connect_provider", connect)
    result = CliRunner().invoke(app, ["connections", "connect", "slack", "--json"])

    assert result.exit_code == connections_cmd.EXIT_CANCELLED
    assert json.loads(result.stderr)["code"] == "cancelled"


def test_connections_connect_maps_invalid_provider(monkeypatch):
    async def connect(_provider, _presenter, **_kw):
        raise ConnectionConnectError("nope", ConnectionStage.CATALOG, "unknown_provider")

    monkeypatch.setattr(connections_cmd, "connect_provider", connect)
    result = CliRunner().invoke(app, ["connections", "connect", "nope"])

    assert result.exit_code == connections_cmd.EXIT_INVALID_PROVIDER
    assert "catalog/unknown_provider" in result.stderr


def test_connections_connect_maps_authorization_failure(monkeypatch):
    async def connect(_provider, _presenter, **_kw):
        raise ConnectionConnectError("slack", ConnectionStage.VERIFICATION, "verification_failed")

    monkeypatch.setattr(connections_cmd, "connect_provider", connect)
    result = CliRunner().invoke(app, ["connections", "connect", "slack"])

    assert result.exit_code == connections_cmd.EXIT_AUTH


def test_connections_connect_falls_back_to_stderr_when_browser_opener_fails(monkeypatch):
    async def connect(_provider, presenter, **_kw):
        await presenter.present(BrowserAuthorization(oauth_request_id="opaque", provider="slack", url="https://auth.example/connect"))
        return ConnectionResult(spec=_spec("slack", True), test=ConnectionTestResult(ok=True))

    monkeypatch.setattr(connections_cmd, "connect_provider", connect)
    monkeypatch.setattr(
        connections_cmd,
        "open_authorization_in_system_browser",
        lambda _authorization: False,
    )
    result = CliRunner().invoke(app, ["connections", "connect", "slack"])

    assert result.exit_code == 0
    assert "https://auth.example/connect" in result.stderr
    assert "opaque" not in result.stderr
    assert json.loads(result.stdout)["ok"] is True


def test_connections_connect_falls_back_when_browser_opener_raises(monkeypatch):
    from flow_sdk.core.connections import presentation

    async def connect(_provider, presenter, **_kw):
        await presenter.present(BrowserAuthorization(oauth_request_id="opaque", provider="slack", url="https://auth.example/connect"))
        return ConnectionResult(spec=_spec("slack", True), test=ConnectionTestResult(ok=True))

    monkeypatch.setattr(connections_cmd, "connect_provider", connect)

    def fail_to_open(_url):
        raise RuntimeError("no opener")

    monkeypatch.setattr(presentation.webbrowser, "open", fail_to_open)
    result = CliRunner().invoke(app, ["connections", "connect", "slack"])

    assert result.exit_code == 0
    assert "https://auth.example/connect" in result.stderr


def test_connections_connect_maps_ctrl_c(monkeypatch):
    async def connect(_provider, _presenter, **_kw):
        raise KeyboardInterrupt

    monkeypatch.setattr(connections_cmd, "connect_provider", connect)
    result = CliRunner().invoke(app, ["connections", "connect", "slack"])

    assert result.exit_code == connections_cmd.EXIT_INTERRUPTED


def test_connections_test_checks_scopes_against_what_the_provider_granted(monkeypatch):
    """A grant that added an optional scope (full Drive on top of drive.readonly) covers it:
    the check reads what Google granted, not only what the connection asks for by default."""
    from flow_sdk.core import connections as core

    readonly, full = "https://www.googleapis.com/auth/drive.readonly", "https://www.googleapis.com/auth/drive"
    row = _spec("google", True).model_copy(update={"scopes": (readonly,), "granted_scopes": (readonly, full)})

    async def rows(project_id: str = "", **_kw):
        return [row]

    async def passes(provider, group="", account=""):
        return ConnectionTestResult(ok=True, identity="me@example.com")

    monkeypatch.setattr(connections_cmd, "list_connections", rows)
    monkeypatch.setattr(core, "test", passes)
    granted = CliRunner().invoke(app, ["connections", "test", "google", "--json", "--scope", full])
    assert json.loads(granted.stdout)["missing_scopes"] == [] and granted.exit_code == 0

    row = row.model_copy(update={"granted_scopes": (readonly,)})
    missing = CliRunner().invoke(app, ["connections", "test", "google", "--json", "--scope", full])
    assert json.loads(missing.stdout)["missing_scopes"] == [full]

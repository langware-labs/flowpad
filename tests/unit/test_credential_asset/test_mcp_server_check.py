"""An MCP server's Test button and ``flow mcp check`` reach the server with the key its ``${VAR}`` names.

A real MCP server that takes one key, an ``mcp`` asset that names the variable, and a saved credential.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastmcp import FastMCP
from fastmcp.server.auth.providers.jwt import StaticTokenVerifier
from fastmcp.utilities.tests import run_server_async

from flow_sdk.builtin.credential_service import save_credential, set_credential_values
from flow_sdk.builtin.mcp import Mcp
from flow_sdk.fs_store.resolve import index_one, resolve_asset

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval

KEY = "crm-secret-0123456789abcdef"


@pytest.fixture
async def crm():
    """The server's address. It answers 401 to anything but ``KEY``."""
    server = FastMCP("crm", auth=StaticTokenVerifier(tokens={KEY: {"client_id": "me", "scopes": []}}))
    server.tool(lambda: "Ada", name="contacts")
    async with run_server_async(server) as url:
        yield url


async def _server(project, home, url: str, scope: str = "project") -> Mcp:
    """The asset as its folder holds it, indexed."""
    root = Path(project.fs_storage_mount_path) if scope == "project" else home
    folder = root / "agentic-assets" / "mcp" / "crm"
    folder.mkdir(parents=True)
    body = {"name": "crm", "transport": "http", "url": url, "headers": {"Authorization": "Bearer ${CRM_KEY}"}}
    (folder / "mcp.json").write_text(json.dumps(body))
    where = {"scope": scope, "project_id": str(project.id) if scope == "project" else None}
    resolved = await resolve_asset(folder, write=True, type_name="mcp")
    await index_one(resolved, notify=False, **where)
    return await Mcp.get_one({"id": resolved.id})


async def _credential(project, scope: str = "project", value: str = "") -> None:
    manifest = {"name": "crm", "vars": {"CRM_KEY": {"required": "MUST"}}, "setup": "From the CRM's settings."}
    saved = await save_credential(manifest=manifest, scope=scope, project_id=str(project.id) if scope == "project" else None)
    if value:
        await set_credential_values(str(saved.typeid), {"CRM_KEY": value})


@pytest.mark.parametrize("scope", ["project", "user"])
async def test_the_test_button_sends_the_saved_key(project, home, crm, scope):
    await _credential(project, scope, KEY)
    answer = (await (await _server(project, home, crm, scope)).test_action()).data
    assert answer["ok"], answer["detail"]
    assert answer["tools"] == ["contacts"] and answer["credential"] == "crm"


async def test_flow_mcp_check_gives_the_same_answer(project, home, crm):
    await _credential(project, value=KEY)
    row = await _server(project, home, crm)
    assert (await project.mcp_check_action(name=row.name)).data == (await row.test_action()).data


@pytest.mark.parametrize("declared, says", [(True, "credential 'crm' has no value for CRM_KEY"), (False, "no value for CRM_KEY")])
async def test_a_missing_key_is_named(project, home, crm, declared, says):
    if declared:
        await _credential(project)
    answer = (await (await _server(project, home, crm)).test_action()).data
    assert not answer["ok"] and says in answer["detail"]


async def test_a_refused_key_is_not_shown(project, home, crm):
    await _credential(project, value="wrong-secret-0123456789")
    row = await _server(project, home, crm + "?key=${CRM_KEY}")
    answer = (await row.test_action()).data
    assert not answer["ok"] and "401" in answer["detail"] and "wrong-secret-0123456789" not in answer["detail"]

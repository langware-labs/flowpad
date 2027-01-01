"""MCP ↔ credential: the field, derivation, env injection (no values on disk), needs_credential."""
from __future__ import annotations

import http.server
import json
import logging
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from flow_sdk.builtin import mcp_credentials as mc
from flow_sdk.builtin.agentic_process.cli_drivers.mcp_projection import (
    mcp_snapshot,
    to_codex_overrides,
    to_mcp_config_json,
    to_opencode_mcp,
)
from flow_sdk.builtin.mcp import probe_mcp
from flow_sdk.schema.data_spec.mcp_spec import McpSpec, derive_credential, var_refs

SECRET = "sk-test-value-never-on-disk"


def _project(tmp_path: Path) -> Path:
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": {
        "langware-crm": {
            "type": "http",
            "url": "${TWENTY_URL}/mcp",
            "headers": {"Authorization": "Bearer ${TWENTY_API_KEY}"},
        },
        "ga4": {"command": "node", "args": ["ga4/dist/index.js"]},
        "mixed": {"type": "http", "url": "${TWENTY_URL}/x", "headers": {"X": "${GITHUB_TOKEN}"}},
    }}))
    return tmp_path


#: What ``credential_resolver.declared_vars`` answers: user- or project-scope credentials, by var.
_CREDS = {"twenty": ("TWENTY_URL", "TWENTY_API_KEY"), "github": ("GITHUB_TOKEN",)}
DECLARED = {
    var: SimpleNamespace(env_var=var, spec=SimpleNamespace(name=name)) for name, names in _CREDS.items() for var in names
}


# ── the field ────────────────────────────────────────────────────────────────


def test_mcp_spec_credential_field_defaults_empty_and_round_trips():
    assert McpSpec(name="a").credential == ""
    spec = McpSpec(name="a", transport="http", url="https://x", credential="twenty", headers={"A": "${K}"})
    assert McpSpec.model_validate_json(spec.model_dump_json()) == spec


def test_from_record_carries_credential():
    rec = SimpleNamespace(name="crm", command="", url="${TWENTY_URL}/mcp", transport="http", credential="twenty")
    assert McpSpec.from_record(rec).credential == "twenty"


def test_snapshot_unchanged_for_specs_without_credential():
    """Adding the fields must not move every live process's restart hash."""
    snap = mcp_snapshot([McpSpec(name="a", command="node")])
    assert "credential" not in snap["mcp"][0] and "headers" not in snap["mcp"][0]
    assert mcp_snapshot([McpSpec(name="a", command="node", credential="c")])["mcp"][0]["credential"] == "c"


# ── derivation ───────────────────────────────────────────────────────────────


def test_var_refs_and_derive():
    assert var_refs("${A}/x", "Bearer ${B:-none}", "plain") == {"A", "B"}
    creds = {"twenty": ["TWENTY_URL", "TWENTY_API_KEY"], "github": ["GITHUB_TOKEN"]}
    assert derive_credential({"TWENTY_URL", "TWENTY_API_KEY"}, creds) == "twenty"
    assert derive_credential({"TWENTY_URL", "GITHUB_TOKEN"}, creds) == ""  # spans two
    assert derive_credential(set(), creds) == ""
    assert derive_credential({"K"}, {"a": ["K"], "b": ["K"]}) == ""  # ambiguous


def test_from_body_is_the_one_parser():
    spec = McpSpec.from_body("crm", {"type": "http", "url": "${U}/mcp", "headers": {"A": "Bearer ${K}"}})
    assert spec.transport == "http" and spec.headers == {"A": "Bearer ${K}"} and spec.referenced_vars == {"U", "K"}
    assert McpSpec.from_body("x", {"command": "node", "args": [1]}).args == ["1"]
    assert McpSpec.from_body("x", {}) is None and McpSpec.from_body("x", "nope") is None
    rec = SimpleNamespace(name="crm", command="", url="${U}/mcp", transport="", headers={"A": "${K}"})
    assert McpSpec.from_record(rec) == McpSpec.from_body("crm", {"url": "${U}/mcp", "headers": {"A": "${K}"}})


@pytest.mark.asyncio
async def test_project_servers_derive_credential_from_declared(tmp_path):
    root = _project(tmp_path)
    project = SimpleNamespace(id="proj", fs_storage_mount_path=str(root))
    entries, _ = await mc.linked_servers(project, declared=DECLARED)
    by_name = {e.spec.name: e.spec for e in entries}
    assert by_name["langware-crm"].credential == "twenty"
    assert by_name["ga4"].credential == ""
    assert by_name["mixed"].credential == ""


# ── projection + env injection ───────────────────────────────────────────────


def test_projection_keeps_references_not_values():
    spec = McpSpec(name="crm", transport="http", url="${TWENTY_URL}/mcp",
                   headers={"Authorization": "Bearer ${TWENTY_API_KEY}"}, credential="twenty")
    rendered = to_mcp_config_json([spec]) + json.dumps(to_opencode_mcp([spec]))
    assert "${TWENTY_API_KEY}" in rendered and SECRET not in rendered


def test_codex_reads_headers_from_env_by_name():
    spec = McpSpec(name="crm", transport="http", url="https://h/mcp",
                   headers={"Authorization": "Bearer ${K}", "X-Ws": "${W}", "X-Plain": "v"})
    pairs = dict(to_codex_overrides([spec]))
    assert pairs["mcp_servers.crm.bearer_token_env_var"] == "K"
    assert pairs["mcp_servers.crm.env_http_headers"] == {"X-Ws": "W"}
    assert pairs["mcp_servers.crm.http_headers"] == {"X-Plain": "v"}


def _patch_resolver(monkeypatch, values: dict[str, str], vault: dict[str, str] | None = None):
    from flow_sdk.builtin import credential_resolver as cr
    from flow_sdk.secrets import active

    async def declared_vars(project):
        return DECLARED

    async def resolve_attached_secrets(project, *, process=None, placement=None, declared=None):
        return {k: SecretStr(v) for k, v in values.items() if declared is None or k in declared}

    async def attached_env_vars_for(project):
        return None

    async def read_referenced(project, names):
        return {k: SecretStr(v) for k, v in (vault or {}).items() if k in names}

    monkeypatch.setattr(cr, "declared_vars", declared_vars)
    monkeypatch.setattr(cr, "resolve_attached_secrets", resolve_attached_secrets)
    monkeypatch.setattr(cr, "attached_env_vars_for", attached_env_vars_for)
    monkeypatch.setattr(active, "read_referenced", read_referenced)


def _snapshot_files(root: Path) -> dict[str, str]:
    return {str(p): p.read_text() for p in root.rglob("*") if p.is_file()}


@pytest.mark.asyncio
async def test_apply_env_injects_and_writes_no_values(tmp_path, monkeypatch):
    root = _project(tmp_path)
    _patch_resolver(monkeypatch, {"TWENTY_URL": "https://crm.example", "TWENTY_API_KEY": SECRET})
    before = _snapshot_files(root)
    process = SimpleNamespace(id="p1", resolved_mcp_servers=lambda: ())
    project = SimpleNamespace(id="proj", fs_storage_mount_path=str(root))
    env = {"TWENTY_API_KEY": "stale-old-key", "PATH": "/bin"}

    states = await mc.apply_credential_env(env, project, process=process)

    assert env["TWENTY_API_KEY"] == SECRET  # the credential wins over a stale inherited value
    assert env["TWENTY_URL"] == "https://crm.example"
    assert "GITHUB_TOKEN" not in env  # no value for it anywhere
    assert states["langware-crm"] == mc.STATE_OK
    after = _snapshot_files(root)
    assert after == before
    assert not any(SECRET in text for text in after.values())


@pytest.mark.asyncio
async def test_unresolvable_var_is_needs_credential(tmp_path, monkeypatch):
    root = _project(tmp_path)
    _patch_resolver(monkeypatch, {"TWENTY_URL": "https://crm.example"})  # no key
    process = SimpleNamespace(id="p1", resolved_mcp_servers=lambda: ())
    project = SimpleNamespace(id="proj", fs_storage_mount_path=str(root))
    env: dict[str, str] = {}

    states = await mc.apply_credential_env(env, project, process=process)

    assert states["langware-crm"] == mc.STATE_NEEDS_CREDENTIAL
    assert states["ga4"] == mc.STATE_OK
    assert states["mixed"] == mc.STATE_UNLINKED
    assert "TWENTY_API_KEY" not in env


def test_expand_refs_is_in_memory_only():
    spec = McpSpec(name="crm", transport="http", url="${U}/mcp", headers={"A": "Bearer ${K}"}, credential="c")
    out = mc.expand_refs(spec, {"U": "https://h", "K": SECRET})
    assert out.url == "https://h/mcp" and out.headers["A"] == f"Bearer {SECRET}"
    assert spec.headers["A"] == "Bearer ${K}"  # the original is untouched


@pytest.mark.asyncio
async def test_vault_value_wins_over_stored_copy(tmp_path, monkeypatch):
    root = _project(tmp_path)
    _patch_resolver(monkeypatch, {"TWENTY_URL": "https://crm.example", "TWENTY_API_KEY": "stale-stored"},
                    vault={"TWENTY_API_KEY": SECRET})
    project = SimpleNamespace(id="x", fs_storage_mount_path=str(root))
    entries, declared = await mc.linked_servers(project)
    env, states = await mc.resolve_mcp_env(project, [e.spec for e in entries], declared)
    assert env["TWENTY_API_KEY"] == SECRET and env["TWENTY_URL"] == "https://crm.example"
    assert states["langware-crm"] == mc.STATE_OK


@pytest.mark.asyncio
async def test_listing_reads_no_vault_value_and_reports_sealed(tmp_path, monkeypatch):
    from flow_sdk.secrets import active

    root = _project(tmp_path)
    _patch_resolver(monkeypatch, {})

    async def never(project, names):  # a listing must not read a vault value
        raise AssertionError("listing read a vault value")

    async def sealed(project, names):
        return set(), set(names)

    monkeypatch.setattr(active, "read_referenced", never)
    monkeypatch.setattr(active, "referenced_vault_access", sealed)
    project = SimpleNamespace(id="x", fs_storage_mount_path=str(root))
    entries, declared = await mc.linked_servers(project)
    _env, states = await mc.resolve_mcp_env(project, [e.spec for e in entries], declared, read_vault=False)
    assert states["langware-crm"] == mc.STATE_VAULT_SEALED


@pytest.mark.asyncio
async def test_a_failed_check_writes_no_key_to_the_log(caplog):
    """The server's address holds the key, and both httpx's request line and the error quote the address."""
    from flow_sdk import service_log  # noqa: F401 (sets the log levels)

    class Refuse(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.send_error(401)

        def log_message(self, *args):
            pass

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Refuse) as server, caplog.at_level(logging.INFO):
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}/mcp?apiKey={SECRET}"
        result = await probe_mcp(McpSpec(name="search", transport="http", url=url))
        server.shutdown()
    assert result["ok"] is False and "mcp probe failed for search" in caplog.text
    assert SECRET not in caplog.text

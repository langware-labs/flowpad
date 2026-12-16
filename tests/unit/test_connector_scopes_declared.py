"""Every scope a shipped data source asks a connector for is one that connector may grant.

A source names its connector (a ``connection`` dependency, or a credential's connection sign-in method) and
the scopes it needs (``permissions.*.oauth_scopes``, the connection's ``scopes``, the method's ``scopes``). A connect asks for the
connector's own scopes plus what the source needs, bounded by the connector's ``optional_scopes``
(``wanted_scopes._scopes_of``): a need outside both is silently never asked for, and the source then
reads as missing permissions forever. Scopes are written in several places; this keeps them agreeing.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from flow_sdk.core.oauth.provider_registry import get_local_provider, local_provider_name

ASSETS = Path(__file__).resolve().parents[2] / "flow_sdk" / "system_projects" / "flowpad_assistant" / "agentic-assets"


def _needs() -> list[tuple[str, str, str]]:
    """``(where, connector, scope)`` for every scope a shipped driver or sign-in way asks a connector for."""
    out: list[tuple[str, str, str]] = []
    for path in sorted(ASSETS.glob("data_driver/*/data_driver.json")):
        manifest = json.loads(path.read_text())
        for dep in (manifest.get("dependencies") or {}).values():
            if not (connector := (dep.get("connection") or {}).get("provider")):
                continue
            conn = dep["connection"]
            for scope in [*conn.get("scopes", []), *conn.get("write_scopes", []), *conn.get("row_scopes", [])]:
                out.append((path.parent.name, connector, scope))
            for name, perm in (manifest.get("permissions") or {}).items():
                for scope in perm.get("oauth_scopes") or []:
                    out.append((f"{path.parent.name} {name}", connector, scope))
    for path in sorted(ASSETS.rglob("credential/*/credential.json")):
        for method, spec in (json.loads(path.read_text()).get("signin_methods") or {}).items():
            conn = spec.get("connection") or {}
            for scope in conn.get("scopes") or []:
                out.append((f"{path.parent.name} {method}", conn.get("provider", ""), scope))
    return out


def test_every_scope_a_source_needs_is_one_its_connector_may_grant():
    checked, outside = 0, []
    for where, connector, scope in _needs():
        local = get_local_provider(local_provider_name(connector))
        if local is None or not (local.scopes or local.optional_scopes):
            continue  # a hub-only connector: the hub's own manifest bounds it
        checked += 1
        if scope not in {*local.scopes, *local.optional_scopes}:
            outside.append(f"{where}: {scope} (connector {local.name})")
    assert checked, "no shipped source declares a scope of a local connector — the scan found nothing"
    assert not outside, "scopes no connect will ever ask for:\n" + "\n".join(outside)

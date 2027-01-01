"""An MCP server's credential, resolved into a process's ENV — never into a file.

A server names a credential (``McpSpec.credential``), or — for a third-party
``.mcp.json`` we do not own — it is DERIVED: the one declared credential (user or
project scope, ``credential_resolver.declared_vars``) whose variables cover every
``${VAR}`` the server references. At spawn, the referenced variables that are
declared are resolved — vault first, so a stale stored or inherited copy cannot
win — and ASSIGNED into the spawn env. The CLI then expands ``${VAR}`` itself. A
config file is never rewritten with a value: ``${VAR}`` stays a reference on disk.

A variable that cannot be read leaves its server ``needs_credential`` — reported,
never papered over with an empty header.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Optional

from flow_sdk.schema.data_spec.mcp_spec import VAR_REF, McpSpec, derive_credential

if TYPE_CHECKING:  # pragma: no cover
    from flow_sdk.builtin.credential_resolver import DeclaredVar
    from flow_sdk.builtin.project import Project

logger = logging.getLogger(__name__)

#: Server states, as ``flow mcp list`` and Project Home show them.
STATE_OK = "ok"
STATE_NEEDS_CREDENTIAL = "needs_credential"
#: References ``${VAR}``s that no single declared credential covers.
STATE_UNLINKED = "unlinked"
#: Its credential lives in a vault that is sealed on this computer.
STATE_VAULT_SEALED = "vault_sealed"
#: A ``flow mcp check`` name the project does not define.
STATE_UNKNOWN = "unknown"


@dataclass(frozen=True)
class McpServerEntry:
    """One server a project defines, and where."""

    spec: McpSpec
    source: str  # ".mcp.json" | "asset"
    source_file: str


def project_root_of(project: Optional["Project"]) -> Optional[Path]:
    path = getattr(project, "fs_storage_mount_path", None) if project is not None else None
    return Path(path) if path else None


def project_mcp_servers(project_root: Path | str) -> list[McpServerEntry]:
    """The servers a project defines, as written: its ``.mcp.json`` and its ``agentic-assets/mcp/*`` assets.
    Sync file I/O — call it off the event loop (``asyncio.to_thread``)."""
    root = Path(project_root)
    out: list[McpServerEntry] = []
    mcp_json = root / ".mcp.json"
    if mcp_json.is_file():
        try:
            servers = (json.loads(mcp_json.read_text(encoding="utf-8")) or {}).get("mcpServers") or {}
        except (OSError, ValueError, AttributeError):
            servers = {}
        for name, body in servers.items():
            if (spec := McpSpec.from_body(name, body)) is not None:
                out.append(McpServerEntry(spec, ".mcp.json", str(mcp_json)))
    assets = root / "agentic-assets" / "mcp"
    if assets.is_dir():
        from flow_sdk.assets.types.mcp import read_mcp_assets  # noqa: PLC0415

        for folder in sorted(p for p in assets.iterdir() if (p / "mcp.json").is_file()):
            try:
                (spec,) = read_mcp_assets([folder])
            except Exception as exc:  # noqa: BLE001 — one broken asset must not hide the rest
                logger.debug("[mcp] unreadable asset %s: %s", folder, exc)
                continue
            out.append(McpServerEntry(spec, "asset", str(folder / "mcp.json")))
    return out


def credential_vars(declared: Mapping[str, "DeclaredVar"]) -> dict[str, set[str]]:
    """``{credential name: its declared vars}`` — names only."""
    out: dict[str, set[str]] = {}
    for var in declared.values():
        out.setdefault(str(var.spec.name), set()).add(var.env_var)
    return out


def link(spec: McpSpec, credentials: Mapping[str, Iterable[str]]) -> McpSpec:
    """``spec`` with its credential derived when it names none."""
    if spec.credential:
        return spec
    name = derive_credential(spec.referenced_vars, credentials)
    return spec.model_copy(update={"credential": name}) if name else spec


def server_state(spec: McpSpec, env: Mapping[str, str]) -> str:
    """ok / needs_credential / unlinked, given the resolved credential env."""
    refs = spec.referenced_vars
    if not refs:
        return STATE_OK
    if not spec.credential:
        return STATE_UNLINKED
    return STATE_OK if all(env.get(v) for v in refs) else STATE_NEEDS_CREDENTIAL


async def linked_servers(
    project: Optional["Project"], *, declared: Optional[Mapping[str, "DeclaredVar"]] = None
) -> tuple[list[McpServerEntry], Mapping[str, "DeclaredVar"]]:
    """The project's servers, each linked to its credential, and the declared vars they were linked against."""
    import asyncio  # noqa: PLC0415

    from flow_sdk.builtin.credential_resolver import declared_vars  # noqa: PLC0415

    root = project_root_of(project)
    entries = await asyncio.to_thread(project_mcp_servers, root) if root is not None else []
    if declared is None:
        declared = await declared_vars(project) if entries else {}
    credentials = credential_vars(declared)
    return [replace(e, spec=link(e.spec, credentials)) for e in entries], declared


async def resolve_mcp_env(
    project: Optional["Project"],
    specs: Iterable[McpSpec],
    declared: Mapping[str, "DeclaredVar"],
    *,
    stored: Optional[Mapping[str, str]] = None,
    process: Any = None,
    read_vault: bool = True,
) -> tuple[dict[str, str], dict[str, str]]:
    """``(env, states)``: the declared variables that linked ``specs`` reference, resolved, and each server's state.
    Vault first (the credential's ``secret_ref`` / the deployment's choice), then the stores — ``stored`` when the
    caller already resolved them. Only variables this node lets the project see are resolved.

    ``read_vault=False`` (a listing): no vault value is read; an open vault counts its vars as present (a marker,
    never handed to a process), a sealed one makes the server ``vault_sealed``."""
    from flow_sdk.builtin.credential_resolver import attached_env_vars_for, resolve_attached_secrets  # noqa: PLC0415
    from flow_sdk.secrets.active import read_referenced, referenced_vault_access  # noqa: PLC0415

    specs = list(specs)
    needed = {v for s in specs if s.credential for v in s.referenced_vars if v in declared}
    env: dict[str, str] = {}
    sealed: set[str] = set()
    if needed:
        try:
            only = await attached_env_vars_for(project)
            if only is not None:
                needed &= set(only)
            if read_vault:
                env = {k: v.get_secret_value() for k, v in (await read_referenced(project, sorted(needed))).items()}
            if stored is None:
                rest = {k: declared[k] for k in needed if k not in env}
                found = await resolve_attached_secrets(project, process=process, declared=rest) if rest else {}
                stored = {k: v.get_secret_value() for k, v in found.items()}
            env |= {k: v for k, v in stored.items() if k in needed and k not in env}
            env = {k: v for k, v in env.items() if v}
            if not read_vault:
                available, sealed = await referenced_vault_access(project, sorted(needed - env.keys()))
                env |= dict.fromkeys(available, "<in vault>")
        except Exception as exc:  # noqa: BLE001 — a store that fails leaves servers needs_credential
            logger.warning("[mcp] could not resolve MCP credentials: %s", type(exc).__name__)
    states = {}
    for spec in specs:
        state = server_state(spec, env)
        if state == STATE_NEEDS_CREDENTIAL and spec.referenced_vars & sealed:
            state = STATE_VAULT_SEALED
        states[spec.name] = state
    return env, states


def expand_refs(spec: McpSpec, env: Mapping[str, str]) -> McpSpec:
    """An IN-MEMORY copy of ``spec`` with ``${VAR}``s filled from ``env`` — for a probe only.
    Never written anywhere; the launch path keeps the references."""

    def sub(text: str) -> str:
        return VAR_REF.sub(lambda m: env.get(m.group(1), m.group(0)), text)

    return spec.model_copy(
        update={
            "url": sub(spec.url),
            "command": sub(spec.command),
            "args": [sub(a) for a in spec.args],
            "env": {k: sub(v) for k, v in spec.env.items()},
            "headers": {k: sub(v) for k, v in spec.headers.items()},
        }
    )


async def check_server(project: Optional["Project"], spec: McpSpec) -> dict[str, Any]:
    """Start or dial ``spec`` with the env a spawn in ``project`` would get, and list its tools. The one check
    behind an asset's Test button and ``flow mcp check``. The values fill an in-memory copy for the probe only,
    and none is in the answer: ``{name, credential, state, ok, tools, detail}``."""
    from flow_sdk.builtin.credential_resolver import declared_vars  # noqa: PLC0415
    from flow_sdk.builtin.mcp import probe_mcp  # noqa: PLC0415
    from flow_sdk.core.entity.entity_env.env_utils import mask_confidential_value  # noqa: PLC0415

    declared = await declared_vars(project)
    spec = link(spec, credential_vars(declared))  # the answer names the credential the spawn would use
    env = dict(os.environ)
    states = await apply_credential_env(env, project, specs=[spec], declared=declared)
    state = states.get(spec.name) or server_state(spec, env)
    base = {"name": spec.name, "credential": spec.credential, "state": state}
    missing = ", ".join(sorted(v for v in spec.referenced_vars if not env.get(v)))
    if state == STATE_NEEDS_CREDENTIAL:
        detail = f"credential {spec.credential!r} has no value for {missing}"
        return {**base, "ok": False, "tools": [], "detail": detail}
    result = await probe_mcp(expand_refs(spec, env))
    detail = str(result.get("detail") or "")
    for var in spec.referenced_vars:  # an error that echoes a header must not print the key
        if (value := env.get(var)) and len(value) >= 4:
            detail = detail.replace(value, mask_confidential_value(value))
    if missing and not result["ok"]:
        detail = f"no value for {missing}: {detail}"
    return {**base, **result, "detail": detail}


async def apply_credential_env(
    env: dict[str, str],
    project: Optional["Project"],
    *,
    process: Any = None,
    specs: Optional[Iterable[McpSpec]] = None,
    declared: Optional[Mapping[str, "DeclaredVar"]] = None,
) -> dict[str, str]:
    """THE spawn-env builder for credentials (a worker's spawn, and ``flow mcp check``'s probe): every declared
    value this node lets ``project`` see is SET-DEFAULTED into ``env`` (an explicitly-set var wins), then the
    variables the MCP servers' ``${VAR}``s name are ASSIGNED, vault first (their credential is the authority, so a
    stale inherited copy cannot win). ``specs``: those servers (linked here, as a spawn links its own); default
    ``process``'s and the project's. ``declared``: the project's declared vars, when the caller already read them.
    Returns each server's state. No value is ever logged or written to a file."""
    from flow_sdk.builtin.credential_resolver import declared_vars, resolve_attached_secrets  # noqa: PLC0415

    if declared is None:
        declared = await declared_vars(project)
    found = await resolve_attached_secrets(project, process=process, declared=declared)
    stored = {name: value.get_secret_value() for name, value in found.items()}
    for name, value in stored.items():
        env.setdefault(name, value)
    if not declared:
        return {}
    try:
        if specs is None:
            specs = await _process_servers(process, project, declared)
        else:
            specs = [link(spec, credential_vars(declared)) for spec in specs]
        mcp_env, states = await resolve_mcp_env(project, specs, declared, stored=stored, process=process)
    except Exception:  # noqa: BLE001 — a credential lookup must never take down a spawn
        logger.warning("[mcp] process %s: MCP credential env failed", getattr(process, "id", "?"), exc_info=True)
        return {}
    env.update(mcp_env)
    if missing := sorted(name for name, state in states.items() if state == STATE_NEEDS_CREDENTIAL):
        logger.warning("[mcp] process %s: needs_credential for %s", getattr(process, "id", "?"), ", ".join(missing))
    return states


async def _process_servers(
    process: Any, project: Optional["Project"], declared: Mapping[str, "DeclaredVar"]
) -> list[McpSpec]:
    """``process``'s MCP servers (``resolved_mcp_servers``) plus the project's own (which the CLI reads itself
    from its cwd), each linked to its credential."""
    credentials = credential_vars(declared)
    specs: list[McpSpec] = []
    try:
        specs = [link(s, credentials) for s in process.resolved_mcp_servers()] if process is not None else []
    except Exception:  # noqa: BLE001
        logger.debug("[mcp] resolved_mcp_servers failed", exc_info=True)
    known = {s.name for s in specs}
    entries, _ = await linked_servers(project, declared=declared)
    return specs + [e.spec for e in entries if e.spec.name not in known]

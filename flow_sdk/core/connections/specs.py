"""Projection of the canonical local+Hub OAuth table into SDK DTOs."""

from __future__ import annotations

from typing import Iterable, Optional, Protocol, TypeVar
from urllib.parse import quote

from flow_sdk.core.connections.orchestrator import oauth_path
from flow_sdk.core.entity.entity_env.env_types import EnvStatusEnum
from flow_sdk.schema.data_spec.connection_spec import (
    ConnectionConnectError,
    ConnectionKind,
    ConnectionSpec,
    ConnectionStage,
    ConnectionState,
    ConnectionTestResult,
    ConnectionTokenResult,
    ConnectionTokenStatus,
)


async def _connection_user():
    from flow_sdk.request_context.methods import get_current_request_user_fresh  # noqa: PLC0415

    user = await get_current_request_user_fresh()
    if user is not None:
        return user
    from flow_sdk.builtin.user import User  # noqa: PLC0415

    return await User.get_local()


def _display_name(row) -> str:
    explicit = str(getattr(row, "oauth_display_name", "") or "").strip()
    if explicit:
        return explicit
    description = str(row.description or "")
    prefix = "OAuth integration for "
    if description.startswith(prefix) and description[len(prefix) :].strip():
        return description[len(prefix) :].strip()
    return str(row.name).replace("_", " ").replace("-", " ").title()


def _oauth_state(row) -> ConnectionState:
    """A grant's three readings, from the one env row that knows them."""
    if row.needs_reauth:
        return ConnectionState.NEEDS_REAUTH
    if row.var_status == EnvStatusEnum.AVAILABLE:
        return ConnectionState.CONNECTED
    return ConnectionState.DISCONNECTED


async def _list_connection_specs_local() -> list[ConnectionSpec]:
    """Return exactly the providers visible in the canonical Connections table."""
    from flow_sdk.core.oauth import get_oauth_providers_as_env_table  # noqa: PLC0415

    user = await _connection_user()
    table = await get_oauth_providers_as_env_table(user)
    rows = [row for row in table.values if row.name and row.ref_name]
    import asyncio  # noqa: PLC0415

    granted = dict(zip((r.name for r in rows), await asyncio.gather(*(_granted_scopes(r, user) for r in rows))))
    groups = await asyncio.gather(*(_group_rows(row, user) for row in rows))
    # One row per provider, scope group and account: a group's row once for each account signed in to it.
    per_group = [
        (row, base)
        for row, extra in zip(rows, groups)
        for base in (_provider_row(row, granted[row.name]), *extra)
    ]
    expanded = await asyncio.gather(*(_account_rows(row, user, base) for row, base in per_group))
    return [spec for specs in expanded for spec in specs]


async def _account_rows(row, user, base: ConnectionSpec) -> list[ConnectionSpec]:
    """``base`` (a scope group's row) once per account the hub lists for the group, each saying whose it is;
    ``base`` itself when it lists none. A further account has a token of its own: held when this machine has
    its copy, from its sign-in."""
    listed = [a for a in (getattr(row, "oauth_accounts", None) or []) if str(a.get("group") or "") == base.group]
    if not listed:
        return [base]
    from flow_sdk.core.oauth.hub_oauth import ACCOUNT_MARK  # noqa: PLC0415
    from flow_sdk.core.oauth.provider_registry import granted_scopes, group_credentials  # noqa: PLC0415
    from flow_sdk.request_context.methods import stored_user_credentials  # noqa: PLC0415

    out = []
    for account in listed:
        key = str(account.get("account_key") or "")
        update: dict = {"identity": str(account.get("identity") or ""), "account_key": key}
        if ACCOUNT_MARK in str(account.get("credentials_name") or ""):
            name = await group_credentials(row.name, base.group, key)
            try:
                held = bool(name) and user is not None and bool(await stored_user_credentials(user, name, user.id))
            except Exception:  # noqa: BLE001 — not held here
                held = False
            update |= {
                "state": ConnectionState.CONNECTED if held else ConnectionState.DISCONNECTED,
                "connected": held,
                "credential_ref": name or "",
                "granted_scopes": await granted_scopes(row.name, user, name=name) if held else (),
            }
        if account.get("needs_reauth"):
            update |= {"state": ConnectionState.NEEDS_REAUTH, "connected": False}
        out.append(base.model_copy(update=update))
    return out


def _default_group(row) -> str:
    entries = list(getattr(row, "oauth_groups", None) or [])
    first = next((e for e in entries if e.get("default", e.get("credentials_name") == row.ref_name)), None)
    return str(first["name"]) if first else ""


def _provider_row(row, granted: tuple[str, ...]) -> ConnectionSpec:
    return ConnectionSpec(
            provider=row.name,
            group=_default_group(row),
            display_name=_display_name(row),
            kind=ConnectionKind.OAUTH,
            state=_oauth_state(row),
            credential_ref=row.ref_name or "",
            connected=_oauth_state(row) is ConnectionState.CONNECTED,
            identity="",
            scopes=tuple(row.oauth_scopes or ()),
            granted_scopes=granted,
            icon=row.icon or "",
        )


async def _group_rows(row, user) -> list[ConnectionSpec]:
    """One row per non-default scope group the hub lists (Gmail, Calendar beside Drive), each its own token.
    Held: this machine has the group's copy, from its sign-in."""
    default = _default_group(row)
    entries = [e for e in (getattr(row, "oauth_groups", None) or []) if e.get("name") != default]
    if not entries or user is None:
        return []
    from flow_sdk.core.oauth.hub_mirror import mirrors_another_name  # noqa: PLC0415
    from flow_sdk.core.oauth.provider_registry import granted_scopes, group_credentials  # noqa: PLC0415
    from flow_sdk.request_context.methods import stored_user_credentials  # noqa: PLC0415

    out = []
    for entry in entries:
        group = str(entry["name"])
        name = await group_credentials(row.name, group)
        try:
            stored = await stored_user_credentials(user, name, user.id) if name else None
        except Exception:  # noqa: BLE001 — not held here
            stored = None
        # A copy of a token the hub renamed can never be refreshed: held, but it needs a new sign-in.
        renamed = mirrors_another_name(stored, str(entry.get("credentials_name") or ""))
        held = bool(stored) and not renamed
        state = ConnectionState.NEEDS_REAUTH if renamed else (
            ConnectionState.CONNECTED if held else ConnectionState.DISCONNECTED
        )
        title = str(entry.get("title") or group.title())
        out.append(ConnectionSpec(
            provider=row.name, group=group, display_name=f"{_display_name(row)} — {title}",
            kind=ConnectionKind.OAUTH,
            state=state, connected=held,
            credential_ref=name or "", scopes=tuple(entry.get("scopes") or ()),
            granted_scopes=await granted_scopes(row.name, user, name=name) if held else (), icon=row.icon or "",
        ))
    return out


async def _granted_scopes(row, user) -> tuple[str, ...]:
    """What the provider granted the token this row holds, as stored with the local copy (a local grant's
    token response, or the hub's record kept on a mirrored copy). Empty when unknown or not held."""
    if row.var_status != EnvStatusEnum.AVAILABLE:
        return ()
    from flow_sdk.core.oauth.provider_registry import granted_scopes  # noqa: PLC0415

    return await granted_scopes(row.name, user)


async def _fetch_rows(client, path: str, key: str, what: str) -> list[ConnectionSpec]:
    """GET *path* through a leased local service and project ``data[key]``."""
    response = await client.request("GET", path)
    if not response.success or not isinstance(response.data, dict):
        raise ConnectionConnectError(
            "",
            ConnectionStage.CATALOG,
            response.error_code or "catalog_unavailable",
            response.message or f"Connection {what} is unavailable",
        )
    values = response.data.get(key)
    if not isinstance(values, list):
        raise ConnectionConnectError(
            "", ConnectionStage.CATALOG, "invalid_response", f"Connection {what} returned invalid values"
        )
    return [ConnectionSpec.from_wire(value) for value in values if isinstance(value, dict)]


async def _list_connection_specs_with_client(client) -> list[ConnectionSpec]:
    return await _fetch_rows(client, "/api/v1/graph/oauth/_/catalogue", "values", "catalogue")


async def _list_connections_with_client(
    client, project_id: str = "", *, include_unconnected: bool = False
) -> list[ConnectionSpec]:
    params = [f"project_id={quote(project_id, safe='')}"] if project_id else []
    if include_unconnected:
        params.append("include_unconnected=true")
    query = f"?{'&'.join(params)}" if params else ""
    return await _fetch_rows(
        client, f"/api/v1/graph/compute_node/@local/connections{query}", "connections", "list"
    )


async def _leased(fetch):
    """Run *fetch(client)* against the selected local service, typing its failure."""
    from flow_sdk.core.connections.service import FlowServiceError, flow_service  # noqa: PLC0415

    try:
        async with flow_service() as lease:
            return await fetch(lease.client)
    except FlowServiceError as exc:
        raise ConnectionConnectError("", ConnectionStage.SERVICE, exc.code, exc.detail) from exc


async def list_connections(project_id: str = "", *, include_unconnected: bool = False) -> list[ConnectionSpec]:
    """Every connection this box HAS — all four kinds, consolidated by the backend.

    Distinct from :func:`list_connection_specs`, and the distinction is the same
    one the screen makes between its table and its Add dialog: this is what you
    have, that is the catalogue of what you could connect. A provider you have
    never authorized is in the catalogue and not in this list, which is exactly
    why ``connect`` cannot be built on it.

    ``include_unconnected`` asks the backend to keep those providers too, in the
    screen's order, each row carrying its own ``connected`` — the SDK's list.
    """
    return await _leased(
        lambda client: _list_connections_with_client(client, project_id, include_unconnected=include_unconnected)
    )


async def list_connection_specs() -> list[ConnectionSpec]:
    """Read the canonical OAuth CATALOGUE — every provider, connected or not.

    The connect/test state machines run off this: you authorize a provider you do
    NOT yet hold, so a held-only list could never serve them. For "what does this
    box have", use :func:`list_connections`.
    """
    return await _leased(_list_connection_specs_with_client)


class _ConnectionRow(Protocol):
    """The fields shared by the catalogue spec and the public SDK row."""

    @property
    def provider(self) -> str: ...

    @property
    def group(self) -> str: ...

    @property
    def account_key(self) -> str: ...

    @property
    def identity(self) -> Optional[str]: ...


_Row = TypeVar("_Row", bound=_ConnectionRow)


def _matching_rows(rows: Iterable[_Row], provider: str, group: str, account: str) -> list[_Row]:
    """Resolve the default group before narrowing it to an account by key or address."""
    wanted = (provider or "").strip().lower()
    selected_group = group or None
    who = account.strip().lower()
    if account and not who:
        return []
    matches = []
    for row in rows:
        if row.provider.strip().lower() != wanted:
            continue
        if selected_group is None:
            selected_group = row.group
        if row.group != selected_group:
            continue
        if not who or who in (row.account_key.lower(), (row.identity or "").lower()):
            matches.append(row)
    return matches


def match_provider(rows: Iterable[_Row], provider: str, group: str = "", account: str = "") -> Optional[_Row]:
    """The named account, or the first account of the selected group."""
    matches = _matching_rows(rows, provider, group, account)
    return matches[0] if matches else None


def coverage(
    rows: Iterable[ConnectionSpec],
    provider: str,
    scopes: Iterable[str],
    group: str = "",
    account: str = "",
    *,
    tested: ConnectionTestResult | None = None,
) -> tuple[str, list[str]]:
    """THE answer to "is this connection connected, and does it cover these scopes": ``(state, missing)``,
    state one of ``connected`` / ``partial`` / ``needs_reauth`` / ``missing``. Scopes are checked against what
    the provider granted, else (a grant recorded before grants were kept) what the connect asked."""
    matches = _matching_rows(rows, provider, group, account)
    row = matches[0] if matches else None
    # A fresh list can be reordered. Only a single anonymous grant has no identity to check.
    if tested and row and (len(matches) > 1 or row.account_key or row.identity):
        row = next((r for r in matches if tested.matches_account(r)), None)
    if row is not None and row.state is ConnectionState.NEEDS_REAUTH:
        return "needs_reauth", []
    if row is None or not row.connected:
        return "missing", []
    missing = [s for s in dict.fromkeys(scopes) if s not in row.held_scopes]
    return ("partial", missing) if missing else ("connected", [])


async def connection_coverage(provider: str, scopes: Iterable[str] = (), group: str = "") -> tuple[str, list[str]]:
    """:func:`coverage` against this machine's connection list; no answer reads as ``missing``."""
    try:
        rows = await _list_connection_specs_local()
    except Exception:  # noqa: BLE001 — no answer about grants reads as not connected, never an error page
        rows = []
    return coverage(rows, provider, list(scopes), group)


async def resolve_connection_spec(provider: str) -> Optional[ConnectionSpec]:
    return match_provider(await list_connection_specs(), provider)


async def token_for_spec(spec: _ConnectionRow) -> ConnectionTokenResult:
    """Resolve a fresh token state through the selected local service."""
    from flow_sdk.core.connections.service import FlowServiceError, flow_service  # noqa: PLC0415

    try:
        async with flow_service() as lease:
            path = oauth_path(spec.provider, "token", spec.group, spec.account_key)
            response = await lease.client.request("GET", path)
            if not response.success or not isinstance(response.data, dict):
                raise ConnectionConnectError(
                    spec.provider,
                    ConnectionStage.SECRETS,
                    response.error_code or "token_lookup_failed",
                    response.message,
                )
            try:
                status = ConnectionTokenStatus(str(response.data.get("status") or ""))
            except ValueError as exc:
                raise ConnectionConnectError(
                    spec.provider,
                    ConnectionStage.SECRETS,
                    "invalid_response",
                    "Token lookup returned an invalid status",
                ) from exc
            value = response.data.get("token")
            return ConnectionTokenResult(status=status, token=str(value) if value else None)
    except FlowServiceError as exc:
        raise ConnectionConnectError(spec.provider, ConnectionStage.SERVICE, exc.code, exc.detail) from exc

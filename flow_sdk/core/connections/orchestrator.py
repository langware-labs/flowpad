"""One staged connection state machine shared by Python and CLI surfaces."""

from __future__ import annotations

import asyncio
from typing import Protocol
from urllib.parse import quote, urlencode

from filelock import FileLock, Timeout

from flow_sdk.schema.data_spec.connection_spec import (
    FLOWPAD_ACCOUNT_PROVIDER,
    Authorization,
    BrowserAuthorization,
    ConnectionCancelled,
    ConnectionConnectError,
    ConnectionResult,
    ConnectionStage,
    ConnectionTestResult,
    DeviceAuthorization,
)


class AuthorizationPresenter(Protocol):
    async def present(self, authorization: Authorization) -> None: ...


def _error(
    provider: str,
    stage: ConnectionStage,
    code: str,
    detail: str | None = None,
) -> ConnectionConnectError:
    return ConnectionConnectError(provider, stage, code, detail)


def _normalize_provider(provider: str) -> str:
    from flow_sdk.instances.errors import NameInvalid
    from flow_sdk.instances.paths import validate_name

    normalized = (provider or "").strip().lower()
    try:
        return validate_name(normalized)
    except NameInvalid as exc:
        raise _error(provider or "", ConnectionStage.CATALOG, "invalid_provider", str(exc)) from exc


def _test_result(data) -> ConnectionTestResult:
    if not isinstance(data, dict) or data.get("ok") not in (True, False, None):
        raise ValueError("invalid connection test response")
    return ConnectionTestResult(
        ok=data.get("ok"),
        identity=data.get("identity"),
        account_key=data.get("account_key"),
        detail=data.get("detail"),
        code=data.get("code"),
    )


def _which(group: str = "", account: str = "") -> str:
    """The query naming a scope group and an account, or ``""``."""
    named = {k: v for k, v in (("group", group), ("account", account)) if v}
    return f"?{urlencode(named, quote_via=quote, safe='')}" if named else ""


async def _test_with_client(provider: str, client, group: str = "", account: str = "") -> ConnectionTestResult:
    query = _which(group, account)
    response = await client.request("GET", f"/api/v1/graph/oauth/{quote(provider, safe='')}/test{query}")
    if not response.success:
        raise _error(
            provider,
            ConnectionStage.VERIFICATION,
            response.error_code or "test_failed",
            response.message,
        )
    try:
        return _test_result(response.data)
    except ValueError as exc:
        raise _error(provider, ConnectionStage.VERIFICATION, "invalid_response", str(exc)) from exc


async def _account_row(client, provider: str):
    """This instance's hub-account row, read from the consolidated list.

    The account is not in the OAuth catalogue — it is its own kind — so the
    connect/test state machines cannot find it there.
    """
    from flow_sdk.core.connections.specs import _list_connections_with_client  # noqa: PLC0415

    rows = await _list_connections_with_client(client)
    row = next((item for item in rows if item.provider.lower() == FLOWPAD_ACCOUNT_PROVIDER), None)
    if row is None:
        raise _error(provider, ConnectionStage.CATALOG, "unknown_provider")
    return row


def _account_test(row) -> ConnectionTestResult:
    """The account's verdict is the hub login itself; there is no token to probe."""
    return ConnectionTestResult(
        ok=bool(row.connected),
        identity=row.identity or None,
        detail=row.detail or None,
        code=None if row.connected else "cloud_login_required",
    )


async def _connect_account(provider: str, client, presenter: AuthorizationPresenter, *, reauthorize: bool):
    """Sign this instance in to its hub — the account row's whole connect."""
    row = await _account_row(client, provider)
    if row.connected and not reauthorize:
        return ConnectionResult(spec=row, test=_account_test(row))
    await _ensure_cloud_login(provider, client, presenter)
    refreshed = await _account_row(client, provider)
    if not refreshed.connected:
        raise _error(
            provider,
            ConnectionStage.CLOUD,
            "cloud_login_failed",
            refreshed.detail or "Cloud login finished but this instance is not signed in",
        )
    return ConnectionResult(spec=refreshed, test=_account_test(refreshed))


async def test(provider: str, group: str = "", account: str = "") -> ConnectionTestResult:
    from flow_sdk.core.connections.service import FlowServiceError, flow_service
    from flow_sdk.core.connections.specs import _list_connection_specs_with_client, match_provider

    try:
        async with flow_service() as lease:
            wanted = provider.strip().lower()
            if wanted == FLOWPAD_ACCOUNT_PROVIDER:
                return _account_test(await _account_row(lease.client, provider))
            specs = await _list_connection_specs_with_client(lease.client)
            spec = match_provider(specs, provider, group, account)
            if spec is None:
                code = "unknown_account" if account else "unknown_scope_group" if group else "unknown_provider"
                raise _error(provider, ConnectionStage.CATALOG, code)
            named = spec.account_key or account
            result = await _test_with_client(spec.provider, lease.client, group, named)
            if result.ok and named and not result.matches_account(spec):
                raise _error(
                    provider,
                    ConnectionStage.VERIFICATION,
                    "account_mismatch",
                    "The provider did not confirm the selected account.",
                )
            return result
    except FlowServiceError as exc:
        raise _error(provider, ConnectionStage.SERVICE, exc.code, exc.detail) from exc


async def disconnect(provider: str, group: str = "", account: str = "") -> None:
    """Remove ``provider``'s connection (its scope ``group``'s only, and one ``account``'s only — by its key or
    its address), on this machine and at the hub."""
    from flow_sdk.core.connections.service import FlowServiceError, flow_service

    query = _which(group, account)
    try:
        async with flow_service() as lease:
            path = f"/api/v1/graph/oauth/{quote(_normalize_provider(provider), safe='')}/disconnect{query}"
            response = await lease.client.request("POST", path, json={})
    except FlowServiceError as exc:
        raise _error(provider, ConnectionStage.SERVICE, exc.code, exc.detail) from exc
    if not response.success:
        raise _error(provider, ConnectionStage.AUTHORIZATION, response.error_code or "disconnect_failed", response.message)


async def _ensure_secrets(provider: str, client) -> None:
    status = await client.request("GET", "/api/v1/graph/secrets/is-enabled")
    if not status.success or not isinstance(status.data, dict):
        raise _error(
            provider,
            ConnectionStage.SECRETS,
            status.error_code or "secrets_status_failed",
            status.message,
        )
    if status.data.get("enabled") is True:
        return
    enabled = await client.request("POST", "/api/v1/graph/secrets/enable", json={})
    if not enabled.success or not isinstance(enabled.data, dict) or enabled.data.get("enabled") is not True:
        raise _error(
            provider,
            ConnectionStage.SECRETS,
            enabled.error_code or "secrets_enable_failed",
            enabled.message,
        )
    rechecked = await client.request("GET", "/api/v1/graph/secrets/is-enabled")
    if not rechecked.success or not isinstance(rechecked.data, dict) or rechecked.data.get("enabled") is not True:
        raise _error(provider, ConnectionStage.SECRETS, "secrets_not_enabled")


def _authorization(provider: str, data) -> Authorization:
    if not isinstance(data, dict):
        raise _error(provider, ConnectionStage.AUTHORIZATION, "invalid_response")
    request_id = str(data.get("oauth_request_id") or data.get("state") or "").strip()
    if not request_id:
        raise _error(provider, ConnectionStage.AUTHORIZATION, "missing_request_id")
    verification_uri = str(data.get("verification_uri") or "").strip()
    user_code = str(data.get("user_code") or "").strip()
    if verification_uri and user_code:
        return DeviceAuthorization(oauth_request_id=request_id, provider=provider,
                                  verification_uri=verification_uri, user_code=user_code)
    url = str(data.get("auth_url") or data.get("url") or "").strip()
    if url:
        return BrowserAuthorization(oauth_request_id=request_id, provider=provider, url=url)
    raise _error(provider, ConnectionStage.AUTHORIZATION, "invalid_response")


async def _cancel_exact(client, authorization: Authorization) -> None:
    provider = quote(authorization.provider, safe="")
    request_id = quote(authorization.oauth_request_id, safe="")
    try:
        await client.request("POST", f"/api/v1/graph/oauth/{provider}/cancel?state={request_id}", json={})
    except Exception:  # noqa: BLE001 — cancellation remains native and exact
        pass


async def _wait_exact(client, authorization: Authorization) -> None:
    provider = quote(authorization.provider, safe="")
    request_id = quote(authorization.oauth_request_id, safe="")
    while True:
        response = await client.request("GET", f"/api/v1/graph/oauth/{provider}/wait-callback?state={request_id}")
        if not response.success:
            code = response.error_code or "authorization_failed"
            if code in {"cancelled", "access_denied", "authorization_denied"}:
                raise ConnectionCancelled(authorization.provider, response.message)
            raise _error(
                authorization.provider,
                ConnectionStage.CALLBACK,
                code,
                response.message,
            )
        data = response.data if isinstance(response.data, dict) else {}
        status = str(data.get("status") or "success").lower()
        if status in {"pending", "polling"}:
            continue
        if status == "success":
            return
        if status in {"cancelled", "denied"}:
            raise ConnectionCancelled(
                authorization.provider,
                str(data.get("detail") or response.message or status),
            )
        raise _error(
            authorization.provider,
            ConnectionStage.CALLBACK,
            str(data.get("code") or "authorization_failed"),
            str(data.get("detail") or response.message or status),
        )


async def _cancel_cloud_exact(client, oauth_request_id: str) -> None:
    try:
        await client.request(
            "POST",
            f"/api/v1/cloud/login/cancel?oauth_request_id={quote(oauth_request_id, safe='')}",
            json={},
        )
    except Exception:  # noqa: BLE001
        pass


async def _ensure_cloud_login(provider: str, client, presenter: AuthorizationPresenter) -> None:
    started = await client.request("POST", "/api/v1/cloud/login/correlated", json={})
    if not started.success or not isinstance(started.data, dict):
        raise _error(
            provider,
            ConnectionStage.CLOUD,
            started.error_code or "cloud_login_failed",
            started.message,
        )
    if str(started.data.get("status") or "").lower() == "success":
        return
    request_id = str(started.data.get("oauth_request_id") or "").strip()
    url = str(started.data.get("url") or "").strip()
    if not request_id or not url:
        raise _error(provider, ConnectionStage.CLOUD, "invalid_response")
    authorization = BrowserAuthorization(oauth_request_id=request_id, provider="flowpad_cloud", url=url)
    try:
        if started.data.get("present") is not False:
            await presenter.present(authorization)
        while True:
            try:
                result = await client.request(
                    "GET",
                    f"/api/v1/cloud/login/wait?oauth_request_id={quote(request_id, safe='')}",
                )
            except Exception as exc:  # noqa: BLE001
                from flow_sdk.core.connections.service import FlowServiceError  # noqa: PLC0415

                if isinstance(exc, FlowServiceError):
                    raise
                raise _error(
                    provider,
                    ConnectionStage.CLOUD,
                    "cloud_wait_transport",
                    str(exc) or type(exc).__name__,
                ) from exc
            if not result.success or not isinstance(result.data, dict):
                raise _error(
                    provider,
                    ConnectionStage.CLOUD,
                    result.error_code or "cloud_login_failed",
                    result.message,
                )
            status = str(result.data.get("status") or "error").lower()
            if status == "pending":
                continue
            if status == "success":
                return
            if status == "cancelled":
                raise ConnectionCancelled(provider, "Cloud login was cancelled")
            raise _error(
                provider,
                ConnectionStage.CLOUD,
                str(result.data.get("code") or "cloud_login_failed"),
                result.data.get("detail"),
            )
    except asyncio.CancelledError:
        await asyncio.shield(_cancel_cloud_exact(client, request_id))
        raise
    except BaseException:
        await _cancel_cloud_exact(client, request_id)
        raise


def _acquire_provider_lock(provider: str) -> FileLock:
    from flow_sdk.instance_settings import get_instance_settings
    from flow_sdk.instances.paths import connection_provider_lock_path

    provider = _normalize_provider(provider)
    settings = get_instance_settings()
    settings.instance_dir.mkdir(parents=True, exist_ok=True)
    lock = FileLock(
        str(connection_provider_lock_path(settings.instance_name, provider)),
        timeout=0,
    )
    try:
        lock.acquire()
    except Timeout as exc:
        raise _error(provider, ConnectionStage.AUTHORIZATION, "connection_busy") from exc
    return lock


async def connect(
    provider: str,
    presenter: AuthorizationPresenter,
    *,
    reauthorize: bool = False,
    scopes: "tuple[str, ...] | list[str]" = (),
    group: str = "",
    account: str = "",
    add_account: bool = False,
) -> ConnectionResult:
    """Connect ``provider`` (its scope ``group``: Google's ``gmail``; none — its default group). ``reauthorize``
    runs the provider's consent even over a held grant (the Connections row's Reconnect) — how a grant missing
    a scope is replaced. ``scopes`` are asked for on top of the provider's own set (within what it may add);
    when the held grant lacks one, the consent runs to add it. ``account`` names which signed-in account to
    reconnect (its key or its address); ``add_account`` signs in with another one, beside those connected."""
    from flow_sdk.core.connections.service import FlowServiceError, flow_service
    from flow_sdk.core.connections.specs import _list_connection_specs_with_client, match_provider

    provider = _normalize_provider(provider)
    provider_lock = _acquire_provider_lock(provider)
    try:
        try:
            async with flow_service() as lease:
                client = lease.client
                if provider == FLOWPAD_ACCOUNT_PROVIDER:
                    return await _connect_account(provider, client, presenter, reauthorize=reauthorize)
                specs = await _list_connection_specs_with_client(client)
                spec = match_provider(specs, provider, group, account)
                if spec is None and account:
                    detail = f"{provider} has no connected account {account!r}"
                    raise _error(provider, ConnectionStage.CATALOG, "unknown_account", detail)
                if spec is None and group:
                    detail = f"{provider} has no group {group!r}"
                    raise _error(provider, ConnectionStage.CATALOG, "unknown_scope_group", detail)
                if spec is None:
                    raise _error(provider, ConnectionStage.CATALOG, "unknown_provider")
                account = spec.account_key if account else ""
                known = {s.account_key for s in specs if (s.provider, s.group) == (spec.provider, spec.group)}

                await _ensure_secrets(spec.provider, client)
                initial = await _test_with_client(spec.provider, client, group, account)
                # A passing probe is not a held connection: for a hub provider the
                # test is delegated to the hub, so it passes on the owner's hub
                # grant before this machine has adopted anything. Returning here
                # reported "connected" while nothing landed in local SOD — the row
                # stayed disconnected and `require()` failed right after. Only a
                # row the catalogue already calls connected may skip `/auth`, which
                # is where a valid hub grant is adopted without a browser.
                wanted_scopes = [s for s in dict.fromkeys(scopes) if s]
                reauthorize = reauthorize or not set(spec.held_scopes).issuperset(wanted_scopes)
                if initial.ok is True and spec.connected and not reauthorize and not add_account:
                    return ConnectionResult(spec=spec, test=initial)
                if initial.ok is None and not add_account:
                    raise _error(
                        spec.provider,
                        ConnectionStage.VERIFICATION,
                        initial.code or "verification_unreachable",
                        initial.detail,
                    )

                # Query parameters, the way the Connections screen's Reconnect sends them.
                params = {"reauthorize": "true"} if reauthorize else {}
                if group:
                    params["group"] = group
                if account:
                    params["account"] = account
                if add_account:
                    params["add_account"] = "true"
                if wanted_scopes:
                    params["scopes"] = " ".join(wanted_scopes)
                query = urlencode(params, quote_via=quote, safe="")
                auth_path = f"/api/v1/graph/oauth/{quote(spec.provider, safe='')}/auth" + (f"?{query}" if query else "")
                auth_response = await client.request("POST", auth_path, json={})
                if not auth_response.success and auth_response.error_code == "cloud_login_required":
                    await _ensure_cloud_login(spec.provider, client, presenter)
                    auth_response = await client.request("POST", auth_path, json={})
                if not auth_response.success:
                    stage = (
                        ConnectionStage.CLOUD
                        if auth_response.error_code in {"cloud_login_required", "hub_unavailable"}
                        else ConnectionStage.AUTHORIZATION
                    )
                    raise _error(
                        spec.provider,
                        stage,
                        auth_response.error_code or "authorization_failed",
                        auth_response.message,
                    )
                auth_data = auth_response.data if isinstance(auth_response.data, dict) else {}
                # `/auth` completes synchronously when it adopted an existing,
                # provider-verified hub grant: there is no URL to present and
                # nothing to wait for.
                if str(auth_data.get("status") or "").lower() != "success":
                    authorization = _authorization(spec.provider, auth_response.data)
                    try:
                        await presenter.present(authorization)
                        await _wait_exact(client, authorization)
                    except asyncio.CancelledError:
                        await asyncio.shield(_cancel_exact(client, authorization))
                        raise
                    except ConnectionCancelled:
                        await _cancel_exact(client, authorization)
                        raise
                    except BaseException:
                        await _cancel_exact(client, authorization)
                        raise

                refreshed_specs = await _list_connection_specs_with_client(client)
                # An added account is the row the list did not have before; else the one that was asked.
                added = next(
                    (
                        s for s in refreshed_specs
                        if (s.provider, s.group) == (spec.provider, spec.group) and s.account_key not in known
                    ),
                    None,
                ) if add_account else None
                refreshed = added or match_provider(refreshed_specs, provider, group, account)
                if refreshed is None:
                    raise _error(spec.provider, ConnectionStage.CATALOG, "provider_disappeared")
                named = refreshed.account_key if (account or added) else ""
                final = await _test_with_client(refreshed.provider, client, group, named)
                if final.ok is not True:
                    raise _error(
                        refreshed.provider,
                        ConnectionStage.VERIFICATION,
                        final.code or ("verification_unreachable" if final.ok is None else "verification_failed"),
                        final.detail,
                    )
                if not refreshed.connected:
                    # The provider accepts the token, yet this machine still holds
                    # none — the exact false success this state machine exists to
                    # prevent. Say so instead of returning "connected".
                    raise _error(
                        refreshed.provider,
                        ConnectionStage.SECRETS,
                        "credential_not_held",
                        "Authorization finished but no credential is held on this instance",
                    )
                return ConnectionResult(spec=refreshed, test=final)
        except FlowServiceError as exc:
            raise _error(provider, ConnectionStage.SERVICE, exc.code, exc.detail) from exc
    finally:
        if provider_lock.is_locked:
            provider_lock.release()

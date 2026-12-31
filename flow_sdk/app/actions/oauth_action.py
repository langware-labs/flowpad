"""OAuth action handler for flow-cli.

Ported from FlowPad: flowpad/hub/app/actions/oauth/oauth_action.py
Desktop mode: registers the @action.all("oauth") action path for API
compatibility. Dispatches to desktop OAuth sub-actions.

Routes:
  GET/POST /api/v1/graph/oauth/{provider}/{sub_action}
"""

import logging
from typing import TYPE_CHECKING, Optional

from flow_sdk.api.oauth_api import OAuthAction, OauthClientRequestInfo, OAuthProvider
from flow_sdk.app.actions.desktop_oauth import (
    _desktop_oauth_sessions,
    cancel_desktop_oauth_flow,
    delete_anthropic_token_for_current_user,
    get_anthropic_token_for_current_user,
    get_desktop_oauth_auth_url,
    wait_for_desktop_oauth_callback,
)
from flow_sdk.app.actions.oauth_attachment import attach_action, detach_action, disconnect_action
from flow_sdk.core import action
from flow_sdk.core.oauth import resolve_user_credentials_name, unresolved_provider_reason
from flow_sdk.core.oauth.hub_oauth import (
    hub_app_credentials_name_for,
    hub_credential_value,
    hub_credentials_name_for,
    hub_start_auth,
    redirect_unreachable_reason,
)
from flow_sdk.core.oauth.provider_registry import OAuthFlowKind, get_local_provider, group_credentials, prefers_hub_flow
from flow_sdk.core.project_status import changes_status
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse

if TYPE_CHECKING:  # pragma: no cover
    from flow_sdk.core.oauth.flows import AuthFlowResult

logger = logging.getLogger(__name__)

#: The hub's marker for a sign-in asked for scopes its provider does not offer (``data.scopes`` names them).
SCOPES_NOT_OFFERED = "scopes_not_offered"


def _response_data(response: ApiResponse) -> dict:
    data = response.data
    if hasattr(data, "model_dump"):
        data = data.model_dump()
    return dict(data) if isinstance(data, dict) else {}


def _normalize_auth_response(provider: str, response: ApiResponse) -> ApiResponse:
    """Add the correlated auth contract while preserving legacy fields."""
    if not isinstance(response, ApiSuccessResponse):
        return response
    data = _response_data(response)
    request_id = data.get("oauth_request_id") or data.get("state")
    if not request_id:
        return ApiFailResponse(
            message="Authorization response did not include oauth_request_id",
            data={"error_code": "missing_request_id"},
        )
    data.update(
        {
            "oauth_request_id": str(request_id),
            "provider": str(data.get("provider") or provider),
        }
    )
    return ApiSuccessResponse(data=data, message=response.message)


def _normalize_wait_response(provider: str, oauth_request_id: str, response: ApiResponse) -> ApiResponse:
    """One terminal/pending shape for Hub, loopback, and device grants."""
    data = _response_data(response)
    if isinstance(response, ApiSuccessResponse):
        status = str(data.get("status") or "success").lower()
        data.update({"oauth_request_id": oauth_request_id, "provider": provider, "status": status})
        return ApiSuccessResponse(data=data, message=response.message)

    message = response.message or "Authorization failed"
    lowered = message.lower()
    existing_code = str(data.get("error_code") or data.get("code") or "").strip()
    if "cancel" in lowered or "denied" in lowered:
        code, status = "cancelled", "cancelled"
    elif "expired" in lowered:
        code, status = "expired", "error"
    elif "timeout" in lowered:
        code, status = "timeout", "error"
    else:
        code, status = "authorization_failed", "error"
    code = existing_code or code
    return ApiFailResponse(
        message=message,
        data={
            **data,
            "oauth_request_id": oauth_request_id,
            "provider": provider,
            "status": status,
            "error_code": code,
        },
    )


def _parse_oauth_info(request_info):
    """Parse OAuth provider and action from request sub_path.

    sub_path format: {provider}/{action}
    e.g., "anthropic/auth", "github/status", "anthropic/callback"
    """
    sub_path = request_info.sub_path
    if not sub_path:
        return None, None

    parts = sub_path.strip("/").split("/")
    if len(parts) < 2:
        return parts[0] if parts else None, None

    provider = parts[0]
    oauth_action = parts[1]
    return provider, oauth_action


def _attachment_response(result) -> ApiResponse:
    """One shape for every attach/detach/disconnect outcome, carrying the error
    code so the client can branch on it rather than on prose."""
    if not result.success:
        return ApiFailResponse(message=result.message, data={"error": result.error})
    return ApiSuccessResponse(
        message=result.message,
        data={"remaining_attachment_count": result.remaining_attachment_count},
    )


@action.all(action_name="oauth")
async def oauth_main() -> ApiResponse:
    """Main OAuth action dispatcher.

    Ported from FlowPad: flowpad/hub/app/actions/oauth/oauth_action.py
    Desktop mode handles:
    - auth: Generate authorization URL (desktop PKCE flow)
    - callback: Handle OAuth callback
    - wait-callback: Long-poll for desktop OAuth callback
    - attach: Attach OAuth credentials to entity
    - detach: Detach OAuth credentials from entity
    - status: Check OAuth connection status
    - disconnect: Remove OAuth credentials entirely
    """
    try:
        request_info = get_current_request_info()
        if not request_info:
            return ApiFailResponse(message="No request context available")

        provider, oauth_action_str = _parse_oauth_info(request_info)

        if not provider:
            return ApiFailResponse(message="OAuth provider name is required in sub_path")
        if not oauth_action_str:
            return ApiFailResponse(message="OAuth action is required in sub_path")

        logger.info(f"OAuth action: provider={provider}, action={oauth_action_str}")

        if oauth_action_str == OAuthAction.Catalogue:
            from flow_sdk.core.connections.specs import _list_connection_specs_local  # noqa: PLC0415

            specs = await _list_connection_specs_local()
            return ApiSuccessResponse(data={"values": [spec.model_dump(mode="json") for spec in specs]})

        asked = request_info.request_parameters or {}
        group = str(asked.get("group") or "")
        account = str(asked.get("account") or "")

        if oauth_action_str == OAuthAction.Token:
            from flow_sdk.core.webapp import page_key  # noqa: PLC0415

            if not page_key.machine_only(request_info.request):
                return ApiFailResponse(message="A page cannot read a connection's token.", status_code=403)
            from flow_sdk.core.connections.specs import _list_connection_specs_local, match_provider  # noqa: PLC0415
            from flow_sdk.core.oauth.provider_registry import token_for  # noqa: PLC0415
            from flow_sdk.sources.errors import SourceUnavailable  # noqa: PLC0415

            spec = match_provider(await _list_connection_specs_local(), provider, group, account)
            if spec is None:
                if group or account:
                    return ApiSuccessResponse(data={"status": "unavailable", "token": None})
                return ApiFailResponse(message=unresolved_provider_reason(provider))
            try:
                token = await token_for(spec.provider, group=spec.group, account=spec.account_key)
            except SourceUnavailable:  # the hub could not be asked: held or not, there is no token to hand out
                token = None
            status = "available" if token else ("unavailable" if spec.connected else "not_connected")
            return ApiSuccessResponse(data={"status": status, "token": token})

        # Status check - always works, returns desktop status
        if oauth_action_str == OAuthAction.Status:
            return await _handle_status(provider)

        # Auth - generate authorization URL
        if oauth_action_str == OAuthAction.Auth:
            return _normalize_auth_response(provider, await _handle_auth(provider, request_info))

        # Callback - handle OAuth callback
        if oauth_action_str == OAuthAction.Callback:
            return await _handle_callback(provider, request_info)

        # Wait-callback - long-poll for desktop OAuth callback
        if oauth_action_str == OAuthAction.WaitCallback:
            state = request_info.request_parameters.get("state") if request_info.request_parameters else None
            if not state:
                return ApiFailResponse(message="State parameter required for wait-callback")
            return _normalize_wait_response(provider, state, await _handle_wait_callback(provider, state))

        # Test — prove the stored token still works, by calling the provider.
        if oauth_action_str == OAuthAction.Test:
            return await _handle_test(provider, group, account)

        # Cancel — explicit teardown for device-flow sessions (used by UI Cancel button).
        if oauth_action_str == OAuthAction.Cancel:
            state = request_info.request_parameters.get("state") if request_info.request_parameters else None
            if not state:
                return ApiFailResponse(message="State parameter required for cancel")
            cancelled = await cancel_desktop_oauth_flow(state)
            if not cancelled:
                try:
                    from flow_sdk.core.oauth.hub_oauth import hub_cancel_auth  # noqa: PLC0415

                    result = await hub_cancel_auth(provider, state)
                    status = str(result.get("status") or "not_found")
                    if status == "success":
                        # The hub finished before the cancel landed: store the local copy
                        # the way the landing does. A reported success with nothing stored
                        # here would read as connected and be empty.
                        completed, _delivered = await complete_hub_flow(provider, state)
                        if completed is not None:
                            status = completed.status.value
                    elif status == "cancelled":
                        from flow_sdk.core.oauth import flows  # noqa: PLC0415

                        # Nothing to store; close the flow so its initiator hears the end.
                        await flows.finish_flow(
                            state,
                            flows.AuthFlowResult(
                                status=flows.AuthFlowStatus.CANCELLED, provider=provider, code="cancelled_by_client"
                            ),
                        )
                    return ApiSuccessResponse(
                        data={
                            **result,
                            "oauth_request_id": state,
                            "provider": provider,
                            "status": status,
                            "cancelled": status == "cancelled",
                        }
                    )
                except Exception as exc:  # noqa: BLE001
                    from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415

                    code = exc.code if isinstance(exc, HubError) else "cancel_failed"
                    status_code = exc.status_code if isinstance(exc, HubError) else 500
                    return ApiFailResponse(
                        message=str(getattr(exc, "reason", exc)),
                        data={
                            "error_code": code or "cancel_failed",
                            "oauth_request_id": state,
                            "provider": provider,
                        },
                        status_code=status_code or 503,
                    )
            return ApiSuccessResponse(
                data={
                    "oauth_request_id": state,
                    "provider": provider,
                    "status": "cancelled" if cancelled else "not_found",
                    "cancelled": cancelled,
                }
            )

        # Attach — grants the target entity use of the user's credential and
        # mints the reference row on the target. Two-sided; see oauth_attachment.
        if oauth_action_str == OAuthAction.Attach:
            shared_var = (
                request_info.request_parameters.get("shared_entity_var_name")
                if request_info.request_parameters
                else None
            )
            result = await attach_action(provider, shared_var)
            return _attachment_response(result)

        # Detach — cleans both sides and reports the REAL remaining count. The
        # stub always said 0, which made the client chain into disconnect and
        # destroy the user's token on every project detach.
        if oauth_action_str == OAuthAction.Detach:
            return _attachment_response(await detach_action(provider))

        # Disconnect
        if oauth_action_str == OAuthAction.Disconnect:
            if not group and not account:
                if provider == OAuthProvider.FLOWPAD_CLOUD:
                    return await _handle_flowpad_cloud_disconnect()
                if provider == "github":
                    return await _handle_github_disconnect()
                if provider == "anthropic":
                    return await delete_anthropic_token_for_current_user()
            return _attachment_response(await disconnect_action(provider, group, account))

        return ApiFailResponse(message=f"OAuth action not supported: {oauth_action_str}")

    except Exception as e:
        logger.exception(f"OAuth error: {e}")
        return ApiFailResponse(message=f"OAuth error: {str(e)}")


def _status_data(provider: str, token: object, *, error: str | None = None) -> dict:
    """The status payload, built once.

    Held is held: every field is a function of whether a token resolved, so the
    four hand-written copies this replaces could — and did — drift from each
    other. ``error`` is the one axis that is not derivable.
    """
    held = bool(token)
    return {
        "status": "error" if error else ("available" if held else "missing"),
        "has_token": held,
        "is_attached": held,
        "auth_method": provider if held else "none",
        **({"error": error} if error else {}),
    }


async def _handle_status(provider: str) -> ApiResponse:
    """Check OAuth connection status for a provider.

    Desktop mode reads Flowpad-owned SOD entries. It never inspects Claude Code's
    credential store.

    Every provider resolves through ``token_for``'s precedence chain (request
    user → local user → hub). This used to answer an unconditional "missing" for
    anything that was not anthropic or github, so a genuinely connected Slack,
    Google Drive or Atlassian still reported no token while the Connections row
    said "Connected" purely because an env-var row existed. A status that never
    asks whether the secret is there cannot tell "connected" from
    "connected-looking".

    Anthropic is the one provider that keeps its own resolver: its credential is
    desktop-local by construction, so it reads with ``hub=False`` and must not
    pay a hub round trip to learn what it already knows.

    COST: for a provider whose token is not held locally this now costs up to two
    hub round trips (``hub_holds_credential``'s table read, then the value read),
    where the old constant cost none. That is fine for the one-provider,
    on-demand caller this has (``ui/src/lib/github-oauth-status.ts``), and is NOT
    fine in a loop over the provider list — derive a table from the memoised
    catalogue (``core/connections/specs.py::_oauth_state``) before doing that.
    """
    try:
        from flow_sdk.core.oauth.provider_registry import token_for  # noqa: PLC0415

        if provider == "anthropic":
            token = await get_anthropic_token_for_current_user()
        else:
            token = await token_for(provider)
        return ApiSuccessResponse(message="Connection status checked", data=_status_data(provider, token))
    except Exception as e:
        # Unexpected error path (above branches handle their own errors). Surface
        # status="error" so the UI can distinguish from a genuine "no credential".
        logger.warning(f"OAuth status check error for {provider}: {e}")
        return ApiSuccessResponse(
            message="Connection status checked",
            data=_status_data(provider, None, error=str(e)),
        )


async def _handle_flowpad_cloud_disconnect() -> ApiResponse:
    """Handle flowpad_cloud disconnect: clear local credentials + hub-derived
    local data, and return the cloud logout URL."""
    from flow_sdk.cli.auth.cloud_login import clear_user_data
    from flow_sdk.cli.auth.cloud_urls import get_logout_url
    from flow_sdk.instance_settings import get_instance_settings

    await clear_user_data()

    port = get_instance_settings().port
    post_logout_url = f"http://127.0.0.1:{port}/api/v1/cloud/logout_callback"
    cloud_logout_url = get_logout_url(post_logout_url)
    return ApiSuccessResponse(data={"remaining_attachment_count": 0, "browser_url": cloud_logout_url})


async def _handle_auth(provider: str, request_info) -> ApiResponse:
    """Generate OAuth authorization URL.

    Desktop mode: generates desktop OAuth auth URL with PKCE and localhost callback.
    For flowpad_cloud: returns the cloud login URL with a fresh oauth_request_id.
    """
    if provider == OAuthProvider.FLOWPAD_CLOUD:
        return await _get_flowpad_cloud_oauth_auth()

    # Extract user_id from request context
    user_id = ""
    if request_info and hasattr(request_info, "target_entity_id") and request_info.target_entity_id:
        user_id = request_info.target_entity_id
    elif request_info and hasattr(request_info, "user") and request_info.user:
        user_id = request_info.user.id if hasattr(request_info.user, "id") else str(request_info.user)

    local = get_local_provider(provider)
    params = getattr(request_info, "request_parameters", None) or {}
    # What THIS use point needs beyond its group's own scopes — named by the caller (``scopes``), or
    # read off the source it connects for (``source``: a Drive source that writes back). Never what
    # anything else on the machine needs: one use's need must not change another's consent.
    from flow_sdk.core.setup.wanted_scopes import use_point  # noqa: PLC0415

    source_group, source_scopes = await use_point(provider, str(params.get("source") or ""))
    extra = list(dict.fromkeys([*str(params.get("scopes") or "").split(), *source_scopes]))

    # A real authorization-code grant wins. The only local flow that is NOT one
    # is GitHub's device grant — it makes the user retype a code and is bounded
    # by what a device-flow app is registered for — so when the hub can run the
    # code flow for a provider, that is the flow we use. Anthropic's loopback IS
    # a code grant (code + PKCE, redirected to a port on this machine), so it
    # stays local and never needs the hub.
    hub_refusal: str | None = None
    if prefers_hub_flow(provider):
        from flow_sdk.api.api_types.identifier import mint_uuid  # noqa: PLC0415
        from flow_sdk.api.api_types.messages import OAuthMessageStatus  # noqa: PLC0415
        from flow_sdk.core.oauth.hub_oauth import hub_test_provider  # noqa: PLC0415

        # Connecting this machine can reuse the owner's existing valid grant.
        # Only an actual provider probe permits adoption; a catalogue row alone
        # must never bypass reauthorization for a revoked credential. An explicit
        # reauthorize (the row's Reconnect) always runs the provider's consent.
        reauthorize = str(params.get("reauthorize", "")).lower() in {"1", "true", "yes"}
        from flow_sdk.core.oauth.hub_oauth import resolve_group  # noqa: PLC0415

        asked_group = str(params.get("group") or "") or source_group
        # ``account``: reconnect that one of the person's accounts. ``add_account``: sign in with another one,
        # beside those connected — always the provider's consent, which asks which account.
        add_account = str(params.get("add_account", "")).lower() in {"1", "true", "yes"}
        scope_group = await resolve_group(provider, asked_group, str(params.get("account") or ""))
        if scope_group.refusal:
            return ApiFailResponse(message=scope_group.refusal, data={"error_code": "unknown_scope_group"})
        group = scope_group.sent
        # Wanting more than the group's own scopes runs the consent that adds them — unless the held sign-in
        # is recorded as already carrying every one of them, here or (signed in from another computer) at the hub.
        if extra and not (reauthorize or add_account):
            from flow_sdk.core.connections.specs import _connection_user  # noqa: PLC0415
            from flow_sdk.core.oauth.hub_oauth import hub_granted_scopes  # noqa: PLC0415
            from flow_sdk.core.oauth.provider_registry import granted_scopes  # noqa: PLC0415

            held = await granted_scopes(provider, await _connection_user(), name=scope_group.local_name)
            if set(extra) <= set(held) or set(extra) <= set(
                await hub_granted_scopes(provider, group, scope_group.account)
            ):
                extra = []
        verification = (
            None
            if reauthorize or extra or add_account
            else await hub_test_provider(provider, group, scope_group.account)
        )
        if verification and verification.get("ok") is True:
            await _adopt_hub_credential(
                provider, scope_group.local_name, scope_group.hub_name, group, scope_group.account, scope_group.further
            )
            # No broadcast: this response IS the delivery to the one caller that asked.
            request_id = mint_uuid()
            return ApiSuccessResponse(
                data={
                    "provider": provider,
                    "oauth_request_id": request_id,
                    "group": scope_group.name,
                    "account_key": scope_group.account or None,
                    "status": OAuthMessageStatus.SUCCESS.value,
                }
            )
        from flow_sdk.cli.auth.cloud_urls import desktop_oauth_complete_url  # noqa: PLC0415

        expected_account = "" if add_account else scope_group.account
        try:
            hub_payload = await hub_start_auth(
                provider,
                return_to=desktop_oauth_complete_url(provider),
                scopes=extra,
                group=group,
                add_account=add_account,
                account=expected_account,
            )
        except Exception as exc:  # noqa: BLE001
            from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415

            if not isinstance(exc, HubError):
                raise
            code = "cloud_login_required" if exc.status_code == 401 else (exc.code or "hub_unavailable")
            refused = list(exc.data.get("scopes") or []) if isinstance(exc.data, dict) else []
            if code == SCOPES_NOT_OFFERED and refused:
                # The hub's sign-in cannot serve this use point: signing in again would ask for the same thing.
                return ApiFailResponse(
                    message=f"The {provider} sign-in cannot give {', '.join(refused)}. Use another way to connect.",
                    data={"error_code": code, "scopes": refused, "hub_status": exc.status_code},
                    status_code=exc.status_code,
                )
            return ApiFailResponse(
                message=exc.reason,
                data={"error_code": code, "hub_status": exc.status_code},
                status_code=exc.status_code or 503,
            )
        if hub_payload:
            # Preflight the callback host BEFORE handing the browser a doomed
            # consent screen. Signing in successfully and then landing nowhere is
            # indistinguishable from "nothing happened" to the person clicking —
            # which is exactly how a stale tunnel URL hid for as long as it did.
            hub_refusal = await redirect_unreachable_reason(str(hub_payload.get("auth_url") or ""))
            if not hub_refusal:
                logger.info("OAuth: %s runs the authorization-code flow on the hub", provider)
                from flow_sdk.core.oauth.flows import AuthFlowKind, start_flow  # noqa: PLC0415

                # Keyed by the hub's own request id: the hub's return, its push and
                # the poll all name the flow by it.
                start_flow(
                    AuthFlowKind.HUB_CODE,
                    provider,
                    flow_id=str(hub_payload.get("oauth_request_id") or ""),
                    initiator_connection_id=getattr(request_info, "initiator_connection_id", "") or "",
                    group=group,
                    account=expected_account,
                )
                # Name the grant, so the client knows where it completes.
                # ``CODE`` already means exactly this one — "authorization code,
                # redirect handled by the hub" — while ``LOOPBACK`` is the same
                # grant redirected to a port on THIS machine. The two finish in
                # completely different places and only the loopback one posts its
                # result back here, so a payload that says neither is a payload
                # the client has to guess about: it guessed loopback, waited for
                # a local callback that could never arrive, and left the token
                # sitting on the hub with the connection reading MISSING. A
                # ``code`` flow tells the client to drive ``wait-callback``,
                # which polls the hub and adopts the token into local SOD.
                from flow_sdk.cli.auth.cloud_urls import wrap_url_auth_gate_if_desktop  # noqa: PLC0415

                # Through /auth/gate: the provider returns the browser to this host,
                # which refuses it without the gate cookie.
                auth_url = wrap_url_auth_gate_if_desktop(str(hub_payload.get("auth_url") or ""))
                return ApiSuccessResponse(
                    data={
                        **hub_payload,
                        "auth_url": auth_url,
                        "kind": OAuthFlowKind.CODE.value,
                        "group": scope_group.name,
                    }
                )

        # The hub cannot carry this flow — unreachable, or its callback host is
        # not serving. Either way it is "hub unavailable": a provider with a
        # local grant falls through to it below (a device code beats no
        # connection), and one without gets the reason rather than the desktop
        # path's "not supported", which would point at the wrong thing.
        logger.info("OAuth: hub cannot run %s (%s)", provider, hub_refusal or "unreachable")
        if hub_refusal and local is None:
            return ApiFailResponse(message=hub_refusal)
        if local is not None and local.hub_required:
            from flow_sdk.core.oauth.hub_providers import _hub_reachable  # noqa: PLC0415

            code = "hub_unavailable" if _hub_reachable() else "cloud_login_required"
            return ApiFailResponse(
                message=hub_refusal or "Hub login is required for this connection",
                data={"error_code": code},
            )

    return await get_desktop_oauth_auth_url(
        provider, user_id, getattr(request_info, "initiator_connection_id", "") or "", extra_scopes=extra
    )


async def _get_flowpad_cloud_oauth_auth() -> ApiResponse:
    """Generate Flowpad cloud login URL."""
    from flow_sdk.cli.auth.cloud_urls import desktop_login_callback_url, get_login_url

    return ApiSuccessResponse(
        data=OauthClientRequestInfo(
            provider=OAuthProvider.FLOWPAD_CLOUD,
            auth_url=get_login_url(desktop_login_callback_url()),
            # Fixed ID — must match the oauth_request_id broadcast by _finalize_login
            oauth_request_id=OAuthProvider.FLOWPAD_CLOUD,
        )
    )


async def _handle_callback(provider: str, request_info) -> ApiResponse:
    """Handle OAuth callback with authorization code.

    Desktop mode: if this is a desktop session (state matches), exchanges code for token.
    This serves as an alternative callback path if the redirect goes through the API
    instead of the localhost callback server.
    """
    params = dict(request_info.request_parameters or {})
    if not params.get("code"):
        body = await request_info.get_post_data()
        if isinstance(body, dict):
            params.update(body)
    code = params.get("code")
    state = params.get("state")

    if not code:
        return ApiFailResponse(message="Missing authorization code")

    # If we have code and state, and it's a desktop session, handle it
    if code and state and state in _desktop_oauth_sessions:
        if _desktop_oauth_sessions[state].provider != provider:
            return ApiFailResponse(message="Authorization provider mismatch")
        from flow_sdk.app.actions.desktop_oauth import complete_loopback_flow, flow_result_response  # noqa: PLC0415

        result, _delivered = await complete_loopback_flow(state, code)
        return flow_result_response(result)

    return ApiFailResponse(
        message=f"OAuth callback for {provider}: session not found. "
        "The callback may have been received by the localhost server already."
    )


async def _handle_wait_callback(provider: str, state: str) -> ApiResponse:
    """Wait for the OAuth flow to finish.

    Desktop grants: the localhost callback server receives the code, exchanges it
    and saves the credential — ``state`` identifies that session.

    Hub grants: the hub receives the callback, and its completion message goes
    out on the hub's websocket, which this process is not on. So we poll the
    hub's own env table until the token lands, then make it usable here.
    """
    if state in _desktop_oauth_sessions:
        return await wait_for_desktop_oauth_callback(state)

    from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415

    try:
        result, _delivered = await complete_hub_flow(provider, state)
    except HubError as exc:
        return ApiFailResponse(
            message=exc.reason,
            data={
                "oauth_request_id": state,
                "error_code": exc.code or "hub_wait_failed",
            },
            status_code=exc.status_code or 503,
        )
    data = {"oauth_request_id": state, "provider": provider, "status": "pending"}
    if result is not None:
        data.update(
            status=result.status.value,
            code=result.code or None,
            message=result.detail or None,
            identity=result.identity or None,
            account_key=result.account_key or None,
        )
    return ApiSuccessResponse(data=data)


@changes_status
async def complete_hub_flow(provider: str, flow_id: str) -> tuple[Optional["AuthFlowResult"], bool]:
    """Finish a hub-run grant: read the hub's result, store the local copy, tell the initiator.

    The ONE completion for the default flow. The browser's return to
    ``/auth/oauth/complete``, the hub's ``oauth_msg`` push and the ``wait-callback``
    poll all call it; whichever lands first does the work under the flow's lock,
    and the rest read the stored result. Returns ``(None, False)`` while the hub is
    still waiting on the user; ``(result, delivered)`` once it ended.
    """
    from flow_sdk.core.oauth import flows  # noqa: PLC0415
    from flow_sdk.core.oauth.hub_oauth import hub_wait_auth  # noqa: PLC0415

    async def produce() -> Optional["AuthFlowResult"]:
        hub = await hub_wait_auth(provider, flow_id)
        status = str(hub.get("status") or "error").lower()
        account = str(hub.get("account_key") or "")
        if status in {"pending", "polling"}:
            return None
        if status == "success":
            from flow_sdk.core.oauth.hub_oauth import resolve_group  # noqa: PLC0415
            from flow_sdk.core.oauth.hub_providers import invalidate_hub_providers  # noqa: PLC0415

            known = flows.get_flow(flow_id)
            stored_as = str(hub.get("credentials_name") or "")
            invalidate_hub_providers()
            names = await resolve_group(provider, known.group if known is not None else "", account)
            # An older single-account hub may omit both fields. Never substitute the group's first token.
            if (
                names.refusal
                or names.account != account
                or (known and known.account and known.account != account)
                or ((account or stored_as) and names.hub_name != stored_as)
            ):
                return flows.AuthFlowResult(
                    status=flows.AuthFlowStatus.ERROR,
                    provider=provider,
                    code="account_mismatch",
                    detail="Could not match this sign-in to the selected account. Please reconnect.",
                )
            await _adopt_hub_credential(
                provider, names.local_name, names.hub_name, names.sent, names.account, names.further
            )
        try:
            flow_status = flows.AuthFlowStatus(status)
        except ValueError:
            flow_status = flows.AuthFlowStatus.ERROR
        return flows.AuthFlowResult(
            status=flow_status,
            provider=provider,
            identity=str(hub.get("identity") or ""),
            account_key=account,
            code=str(hub.get("code") or ""),
            detail=str(hub.get("message") or ""),
        )

    return await flows.complete_once(flow_id, produce)


async def _adopt_hub_credential(
    provider: str, local_name: str, hub_name: str, group: str = "", account: str = "", further: bool = False
) -> None:
    """Store a completed hub grant locally before reporting it connected. ``account`` / ``further``: the
    account the token is for, and whether it is a further one, stored under a name of its own.

    The hub owns the OAuth exchange and refresh. Every desktop connection also
    holds the resulting access token in encrypted SOD, including dynamically
    discovered providers. A visibility row alone is not a completed adoption.
    """
    from flow_sdk.app.actions.desktop_oauth import record_credential  # noqa: PLC0415
    from flow_sdk.core.connections.specs import _connection_user  # noqa: PLC0415
    from flow_sdk.core.oauth.hub_mirror import hub_mirror  # noqa: PLC0415
    from flow_sdk.core.oauth.hub_providers import invalidate_hub_providers  # noqa: PLC0415
    from flow_sdk.core.oauth.provider_registry import get_local_provider  # noqa: PLC0415

    invalidate_hub_providers()

    # Request user when there is one, else this instance's own user: the browser's
    # return and the hub's push complete a flow with no request user attached.
    user = await _connection_user()
    if user is None:
        raise RuntimeError("OAuth token could not be stored: no local user")

    from flow_sdk.core.oauth.hub_oauth import hub_granted_scopes  # noqa: PLC0415

    descriptor = get_local_provider(provider)
    # A non-default group's token is not the one its provider row points at, so the row cannot vouch for it:
    # the value route itself answers whether the hub holds it.
    value = await hub_credential_value(hub_name, verify_held=not group and not further)
    if not value:
        raise RuntimeError(f"OAuth token for {provider} could not be read from the hub")
    # What the provider GRANTED (a person may untick a box), as the hub recorded it — kept with the copy.
    granted = await hub_granted_scopes(provider, group, account)
    if not await record_credential(user, provider, hub_mirror(value, hub_name, granted), name=local_name):
        raise RuntimeError(f"OAuth token for {provider} could not be stored locally")
    logger.info("OAuth: adopted the hub's %s token into local %s", provider, local_name)

    # Some providers also issue an app/bot token. It is not advertised in
    # the provider table, so read its separate credential without that check.
    app_local = descriptor.app_credentials_name if descriptor is not None else None
    if app_local:
        app_hub_name = hub_app_credentials_name_for(provider)
        app_value = await hub_credential_value(app_hub_name, verify_held=False)
        if app_value:
            mirrored = hub_mirror(app_value, app_hub_name)
            if not await record_credential(user, provider, mirrored, name=app_local):
                raise RuntimeError(f"OAuth bot token for {provider} could not be stored locally")
            logger.info("OAuth: adopted the hub's %s BOT token into local %s", provider, app_local)
        else:
            logger.info("OAuth: no %s bot token on the hub (app tokens are optional)", provider)


async def _handle_test(provider: str, group: str = "", account: str = "") -> ApiResponse:
    """Call the provider with the stored token and report what came back.

    Answers the question the Connected badge cannot: the row says a token exists
    and a project may use it, which stays true after the token is revoked at the
    provider. Only a real call can tell the difference.

    The token is looked for where it actually lives — local SOD first, then the
    hub for providers whose token it holds — so the same button works whichever
    side ran the flow.
    """
    from flow_sdk.core.oauth.provider_probe import (  # noqa: PLC0415
        ProbeResult,
        connection_answer,
        identity_from_credential,
        run_probe,
        token_from_credential,
    )
    from flow_sdk.request_context.methods import (  # noqa: PLC0415
        get_current_request_user_fresh,
        get_user_credentials,
    )

    cred_name = await resolve_user_credentials_name(provider)
    if not cred_name:
        return ApiFailResponse(message=unresolved_provider_reason(provider))
    # A scope group's grant (a calendar beside Drive) is its own token, tested for what IT may do — the same
    # answer a source's setup gets.
    if await group_credentials(provider, group, account):
        return ApiSuccessResponse(data=await connection_answer(provider, group=group, account=account))

    user = await get_current_request_user_fresh()
    if user is None:
        return ApiFailResponse(message="No user in request context")

    from flow_sdk.core.oauth.hub_mirror import HubMirrorUnavailable  # noqa: PLC0415

    stored: object = None
    try:
        stored = await get_user_credentials(user, cred_name, user.id)
    except HubMirrorUnavailable as e:
        return ApiSuccessResponse(data=ProbeResult(ok=False, detail=str(e), code="local_mirror_unavailable").as_data())
    except Exception as e:  # noqa: BLE001
        logger.debug("OAuth test: no local credential for %s: %s", cred_name, e)

    descriptor = get_local_provider(provider)
    if descriptor is None or descriptor.hub_required:
        from flow_sdk.core.oauth.hub_oauth import hub_test_provider  # noqa: PLC0415
        from flow_sdk.core.oauth.hub_providers import (  # noqa: PLC0415
            _cloud_user_id,
            _hub_reachable,
        )

        if descriptor is not None and descriptor.hub_required and not _hub_reachable():
            if _cloud_user_id() is None:
                return ApiSuccessResponse(
                    data=ProbeResult(
                        ok=False,
                        detail="Cloud login is required for this provider",
                        code="cloud_login_required",
                    ).as_data()
                )
            return ApiSuccessResponse(
                data=ProbeResult(
                    ok=None,
                    detail=f"Could not reach {provider}'s verification service",
                    code="verification_unreachable",
                ).as_data()
            )

        delegated = await hub_test_provider(provider, group, account)
        if delegated is None:
            result = ProbeResult(
                ok=None,
                detail=f"Could not reach {provider}'s verification service",
                code="verification_unreachable",
            )
            return ApiSuccessResponse(data=result.as_data())
        # The Hub owns the descriptor and its test. Preserve its typed result
        # instead of inventing a local provider-name branch.
        return ApiSuccessResponse(data=delegated)

    token = token_from_credential(stored)
    if not token and prefers_hub_flow(provider):
        # Only the hub can be holding it. A local-only provider (Anthropic's
        # loopback) has nothing there, so asking would be a wasted round-trip.
        stored = await hub_credential_value(hub_credentials_name_for(provider))
        token = token_from_credential(stored)

    result = await run_probe(provider, token or "")
    # A provider whose probe cannot name the holder may still have shipped one in
    # the credential itself (Anthropic stores the account email).
    if result.ok and not result.identity:
        result.identity = identity_from_credential(stored)
    logger.info("OAuth test: %s -> ok=%s (%s)", provider, result.ok, result.detail or result.identity)
    # Always a SUCCESS envelope: "the token is dead" is a successful test, and a
    # FAIL envelope would make the client show a transport error instead.
    return ApiSuccessResponse(data=result.as_data())


async def _get_github_token_for_current_user() -> str | None:
    """The current request user's GitHub token via ``token_for``'s tiers
    (request user → local user → hub). Kept as a name: tests patch it here."""
    from flow_sdk.core.oauth.provider_registry import GITHUB, token_for  # noqa: PLC0415

    return await token_for(GITHUB)


async def _handle_github_disconnect() -> ApiResponse:
    """Delete the user's github_credentials SOD entry."""
    try:
        from flow_sdk.builtin.user import User
        from flow_sdk.request_context.methods import delete_user_credentials

        request_info = get_current_request_info()
        if not request_info or not getattr(request_info, "user", None):
            return ApiFailResponse(message="No request user")
        user = await User.get_by_typeid(request_info.user)
        if not user:
            return ApiFailResponse(message="User not found")
        from flow_sdk.core.oauth import resolve_user_credentials_name  # noqa: PLC0415
        from flow_sdk.core.oauth.provider_registry import GITHUB  # noqa: PLC0415

        name = await resolve_user_credentials_name(GITHUB) or "github_credentials"
        await delete_user_credentials(user, name, user.id)
        # Drop the visibility row too, or the provider keeps reading CONNECTED.
        from flow_sdk.app.actions.desktop_oauth import _drop_credential_row  # noqa: PLC0415

        await _drop_credential_row(user, name)
        from flow_sdk.builtin.capability import restamp_capability_state
        from flow_sdk.core.capabilities import CapabilityKind

        await restamp_capability_state(CapabilityKind.GITHUB.value)
        return ApiSuccessResponse(
            message="GitHub disconnected",
            data={"remaining_attachment_count": 0},
        )
    except Exception as e:
        logger.exception(f"GitHub disconnect error: {e}")
        return ApiFailResponse(message=f"GitHub disconnect error: {e}")

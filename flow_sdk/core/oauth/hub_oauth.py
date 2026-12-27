"""Run a hub-defined provider's OAuth flow — on the hub, from the desktop.

The desktop cannot complete these flows itself, and that is not a gap to close
locally. Two things make it structural:

* **The client secret lives on the hub.** ``OauthProviderConfig`` requires one
  per provider, and shipping it to every desktop install would publish it.
* **The redirect URI is registered with the provider and points at the hub.**
  Slack redirects to ``<hub>/api/v1/graph/oauth/slack/callback``. A desktop
  process is not reachable there and cannot re-register a URI per install.

So the desktop delegates the whole flow: it asks the hub to open a session, the
browser visits the provider, the provider redirects to the hub, and the hub does
the code exchange and stores the token. This module is that delegation, and
nothing more — no provider config, no secret, no exchange.

What comes back is already the shape the client wants: the hub returns
``{oauth_request_id, provider, auth_url}`` (``OauthClientRequestInfo``), which is
exactly what ``oauthService.connect`` opens a popup for.

Completion: the desktop passes ``return_to`` so the hub, after storing the
grant, sends the browser back to this instance's ``/auth/oauth/complete`` —
which stores the local copy and confirms in the screen that asked. The hub's
``oauth_msg`` push and ``hub_wait_auth`` reach the same completion
(``oauth_action.complete_hub_flow``) when that return never arrives.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:  # pragma: no cover
    import httpx

from flow_sdk.db.drivers.db_base_record import BuiltinEntityType

logger = logging.getLogger(__name__)


async def _hub_data(
    user_id: str,
    *,
    action: str,
    sub_path: str,
    on_error: str,
    level: int = logging.WARNING,
    params: Optional[dict[str, str]] = None,
    unreachable_raises: bool = False,
) -> Optional[dict[str, Any]]:
    """One hub GET on the user, unwrapped to its data dict.

    Every read below shares the same response-shape contract — the hub may answer
    with the envelope ``{"data": {...}}`` or with the bare dict — and the same
    "a hub outage is a None, not a traceback" handling. Kept in one place so that
    contract cannot drift between callers; each caller is left with only its own
    field read.

    ``on_error`` is logged with the exception appended, at ``level``.

    ``unreachable_raises``: a hub that could not ANSWER (offline, or broken itself) raises
    ``SourceUnavailable`` instead of answering None — for a reader whose None means "not held",
    where "could not ask" must not pass for "the user is signed out".
    """
    from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415
    from flow_sdk.schema.data_spec.hub_failure_spec import HubFailureKind  # noqa: PLC0415

    try:
        from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

        payload = await HubProxy.call("GET", BuiltinEntityType.USER, user_id, action, sub_path, params=params or None)
    except HubError as e:
        if unreachable_raises and e.kind in (HubFailureKind.OFFLINE, HubFailureKind.SERVER_ERROR):
            from flow_sdk.sources.errors import SourceUnavailable  # noqa: PLC0415

            raise SourceUnavailable(f"{on_error}: {e.user_message()}") from e
        logger.debug("%s: %s", on_error, e)
        return None
    except Exception as e:  # noqa: BLE001
        logger.log(level, "%s: %s", on_error, e)
        return None

    if not isinstance(payload, dict):
        return None
    data = payload.get("data")
    return data if isinstance(data, dict) else payload


async def hub_start_auth(
    provider: str,
    *,
    return_to: str = "",
    scopes: "list[str] | tuple[str, ...]" = (),
    group: str = "",
    add_account: bool = False,
    account: str = "",
) -> Optional[dict[str, Any]]:
    """Ask the hub to open an OAuth session for ``provider``.

    ``return_to`` is where the hub sends the browser once it has stored the grant.
    A hub that predates it ignores the parameter and shows its own page. ``scopes`` are
    asked for on top of the group's own set (what the use point needs); the hub refuses
    one its manifest does not list as optional. ``group`` names a non-default scope group
    (``resolve_group``): its consent and its token are its own. ``add_account`` makes the provider ask
    which account. ``account`` pins a reconnect to the account already selected.

    Returns the hub's ``OauthClientRequestInfo`` payload, or ``None`` when the
    hub is unreachable / not logged in / does not know the provider — callers
    fall back to their own error, so a hub outage reads as "cannot connect this
    provider" rather than a traceback.
    """
    from flow_sdk.core.oauth.hub_providers import _cloud_user_id, _hub_reachable  # noqa: PLC0415

    if not _hub_reachable():
        logger.debug("[oauth] hub not reachable; cannot start a hub flow for %r", provider)
        return None
    user_id = _cloud_user_id()
    if not user_id:
        return None

    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415

    data = await HubProxy.call(
        "GET",
        BuiltinEntityType.USER,
        user_id,
        "oauth",
        f"{provider}/auth",
        params=_params(
            return_to=return_to,
            scopes=" ".join(scopes),
            group=group,
            account=account,
            add_account="1" if add_account else "",
        ),
    )
    if not data.get("auth_url"):
        logger.warning("[oauth] hub returned no auth_url for %r", provider)
        return None
    return data


def _params(**named: str) -> Optional[dict[str, str]]:
    """The named query parameters that have a value, or None."""
    return {k: v for k, v in named.items() if v} or None


async def hub_test_provider(provider: str, group: str = "", account: str = "") -> Optional[dict[str, Any]]:
    """Delegate verification for a Hub-defined descriptor to its owner — one scope group's token, of one
    account (none named: the first)."""
    from flow_sdk.core.oauth.hub_providers import _cloud_user_id, _hub_reachable  # noqa: PLC0415

    if not _hub_reachable():
        return None
    user_id = _cloud_user_id()
    if not user_id:
        return None
    return await _hub_data(
        user_id,
        action="oauth",
        sub_path=f"{provider}/test",
        on_error=f"[oauth] hub verification failed for {provider!r}",
        params=_params(group=group, account=account),
    )


def split_scopes(scopes: Any) -> tuple[str, ...]:
    """A recorded grant as single scopes. GitHub and Slack answer theirs comma-separated, Google space-separated;
    the hub keeps a comma list as one entry, which read as missing every permission."""
    return tuple(s for item in scopes for s in re.split(r"[,\s]+", str(item)) if s) if isinstance(scopes, list) else ()


async def hub_granted_scopes(provider: str, group: str = "", account: str = "") -> list[str]:
    """The scopes the hub says ``provider``'s (group's) token was GRANTED; empty when it never said."""
    from flow_sdk.core.oauth.hub_providers import _cloud_user_id, _hub_reachable  # noqa: PLC0415

    if not _hub_reachable() or not (user_id := _cloud_user_id()):
        return []
    data = await _hub_data(
        user_id,
        action="oauth",
        sub_path=f"{provider}/status",
        on_error=f"[oauth] hub status failed for {provider!r}",
        level=logging.DEBUG,
        params=_params(group=group, account=account),
    )
    granted = data.get("granted_scopes") if data else None
    return list(split_scopes(granted))


async def hub_wait_auth(provider: str, oauth_request_id: str) -> dict[str, Any]:
    """Read the exact Hub OAuth session's correlated state."""
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.core.oauth.hub_providers import _cloud_user_id  # noqa: PLC0415

    user_id = _cloud_user_id()
    if not user_id:
        from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415

        raise HubError(401, "not logged in", code="cloud_login_required")
    return await HubProxy.call(
        "GET",
        BuiltinEntityType.USER,
        user_id,
        "oauth",
        f"{provider}/wait-callback",
        params={"oauth_request_id": oauth_request_id},
    )


async def hub_disconnect(provider: str, group: str = "", account: str = "") -> None:
    """Return only when this grant was removed or confirmed absent. Otherwise raise HubError."""
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.cloud_client.shared.errors import HubError, HubErrorCode  # noqa: PLC0415
    from flow_sdk.core.oauth.hub_providers import _cloud_user_id  # noqa: PLC0415
    from flow_sdk.schema.data_spec.hub_failure_spec import HubFailureKind  # noqa: PLC0415

    user_id = _cloud_user_id()
    if not user_id:
        raise HubError(401, "not logged in", kind=HubFailureKind.SIGNED_OUT)

    params = _params(group=group, account=account)
    try:
        await HubProxy.call(
            "POST",
            BuiltinEntityType.USER,
            user_id,
            "oauth",
            f"{provider}/disconnect",
            params=params,
            payload={},
            strict=True,
        )
    except HubError as exc:
        # A 404 can also mean a missing route or masked access. Only the same grant's status proves absence.
        if exc.status_code != 404 or exc.code == HubErrorCode.TARGET_NOT_FOUND:
            raise
        status = await HubProxy.call(
            "GET", BuiltinEntityType.USER, user_id, "oauth", f"{provider}/status", params=params, strict=True
        )
        if not isinstance(status, dict) or status.get("has_token") is not False:
            raise


async def hub_cancel_auth(provider: str, oauth_request_id: str) -> dict[str, Any]:
    """Cancel only the exact Hub OAuth session."""
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.core.oauth.hub_providers import _cloud_user_id  # noqa: PLC0415

    user_id = _cloud_user_id()
    if not user_id:
        return {"oauth_request_id": oauth_request_id, "status": "not_found"}
    from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415
    from flow_sdk.schema.data_spec.hub_failure_spec import HubFailureKind  # noqa: PLC0415

    not_found = {"oauth_request_id": oauth_request_id, "status": "not_found"}
    try:
        answer = await HubProxy.call(
            "POST",
            BuiltinEntityType.USER,
            user_id,
            "oauth",
            f"{provider}/cancel",
            params={"oauth_request_id": oauth_request_id},
            payload={},
        )
    except HubError as e:
        if e.kind is not HubFailureKind.NOT_CONFIGURED:
            raise
        return not_found  # no hub: there is no hub session to cancel
    return answer or not_found


@dataclass(frozen=True)
class ScopeGroup:
    """A use point's scope group, resolved against the hub's catalogue in one pass."""

    #: The group's own name, the default one's included: what a finished sign-in says it was for.
    name: str = ""
    #: What to send the hub as ``group``: "" for the provider's default group (and on a hub with no groups).
    sent: str = ""
    #: The token's name on the hub, and on this machine.
    hub_name: str = ""
    local_name: str = ""
    #: Why the group cannot be connected (a hub that lists groups, but not this one; an account that is not
    #: signed in); "" when it can.
    refusal: str = ""
    #: The account whose token this is, as the hub lists it: its key and what a person reads (an address).
    #: Empty: the hub names no account for the group.
    account: str = ""
    identity: str = ""
    #: The token is a FURTHER account's: it has a name of its own, beside the group's.
    further: bool = False

    @property
    def own_token(self) -> bool:
        """Its token is not the provider's own: a non-default group's, or a further account's."""
        return bool(self.sent) or self.further


async def hub_provider_row(provider: str) -> Any:
    """The hub catalogue's row for ``provider`` (matched by its hub name), or None."""
    from flow_sdk.core.oauth.hub_providers import hub_provider_rows  # noqa: PLC0415

    wanted = provider.strip().lower()
    return next((r for r in (await hub_provider_rows()).values if r.name.strip().lower() == wanted), None)


#: The mark the hub puts in a further account's token name (``<name>__ACCT_<hash>``); its hash names the local copy.
ACCOUNT_MARK = "__ACCT_"


def _of_account(scope: ScopeGroup, provider: str, row: Any, account: str) -> ScopeGroup:
    """``scope`` narrowed to one account's token: the one ``account`` names (its key, or its address), else the
    first the hub lists. A named account that is not signed in is a refusal, never another account's token."""
    listed = [a for a in (getattr(row, "oauth_accounts", None) or []) if str(a.get("group") or "") == scope.name]
    wanted = account.strip().lower()
    if wanted:
        names = lambda a: (str(a.get("account_key") or "").lower(), str(a.get("identity") or "").lower())  # noqa: E731
        chosen = next((a for a in listed if wanted in names(a)), None)
    else:
        chosen = listed[0] if listed else None
    if chosen is None:
        return replace(scope, refusal=f"{provider} has no connected account {account!r}") if wanted else scope
    hub_name = str(chosen["credentials_name"])
    _, mark, tail = hub_name.partition(ACCOUNT_MARK)
    return replace(
        scope,
        hub_name=hub_name,
        local_name=f"{scope.local_name}{ACCOUNT_MARK.lower()}{tail.lower()}" if mark else scope.local_name,
        account=str(chosen.get("account_key") or ""),
        identity=str(chosen.get("identity") or ""),
        further=bool(mark),
    )


async def signed_in_accounts(provider: str, group: str = "") -> list[str]:
    """The accounts signed in to ``provider``'s scope ``group``, as a person reads them (addresses). Empty when
    the hub names none."""
    scope = await resolve_group(provider, group)
    row = await hub_provider_row(provider)
    listed = [a for a in (getattr(row, "oauth_accounts", None) or []) if str(a.get("group") or "") == scope.name]
    return [str(a["identity"]) for a in listed if a.get("identity")]


async def resolve_group(provider: str, group: str, account: str = "") -> ScopeGroup:
    """``group`` of ``provider`` as the hub defines it, for one ``account`` (:func:`_of_account`).
    The default group — and any group on a hub that predates
    groups — is the provider's own consent and token, exactly as before. A group the catalogue lists without
    it is a refusal, never a silent default. Where the catalogue cannot be read (a deployment's machine, an
    unreachable hub) the token is named by the hub's own rule, so asking for Gmail never answers Drive's."""
    from flow_sdk.core.oauth import resolve_user_credentials_name  # noqa: PLC0415
    from flow_sdk.core.oauth.provider_registry import get_local_provider, group_credentials_name  # noqa: PLC0415

    row = await hub_provider_row(provider)
    base_hub = (row.ref_name if row is not None and row.ref_name else "") or hub_credentials_name_for(provider)
    base_local = await resolve_user_credentials_name(provider) or base_hub
    entries = list(row.oauth_groups) if row is not None else []
    if group and row is None:
        local = get_local_provider(provider)
        is_default = local is not None and group == local.default_group
        entries = [{"name": group, "credentials_name": hub_credentials_name_for(provider, "" if is_default else group)}]
    # The hub marks its default group; an older hub that does not is told by the token name it shares.
    default = next((e for e in entries if e.get("default", e.get("credentials_name") == base_hub)), None)
    own = ScopeGroup(name=str(default["name"]) if default else group, hub_name=base_hub, local_name=base_local)
    if not group or not entries or (default and default["name"] == group):
        return _of_account(own, provider, row, account)
    entry = next((e for e in entries if e.get("name") == group), None)
    if entry is None:
        return replace(own, refusal=f"{provider} has no scope group {group!r}")
    grouped = ScopeGroup(
        name=group,
        sent=group,
        hub_name=str(entry["credentials_name"]),
        local_name=group_credentials_name(base_local, group),
    )
    return _of_account(grouped, provider, row, account)


async def hub_credentials_ref(provider: str) -> str:
    """The Hub catalogue's credential ref, including dynamic providers."""
    from flow_sdk.core.oauth.hub_providers import hub_provider_rows  # noqa: PLC0415

    wanted = provider.strip().lower()
    for row in (await hub_provider_rows()).values:
        if row.name.strip().lower() == wanted and row.ref_name:
            return row.ref_name
    return hub_credentials_name_for(provider)


async def hub_holds_credential(credentials_name: str, *, unreachable_raises: bool = False) -> bool:
    """Whether the hub now holds the token stored under ``credentials_name``.

    Read against the hub's own table rather than a status endpoint, so there is
    no second source to disagree with — but read the RIGHT row. That table holds
    PROVIDER rows (``google``, ``github``), not the token rows credentials
    are stored under, so the credentials name is never a row *name* in it. The
    provider row carries both facts instead: ``ref_name`` IS the credentials
    name, and ``var_status`` says whether the hub holds it.
    """
    from flow_sdk.core.oauth.hub_providers import _cloud_user_id  # noqa: PLC0415

    user_id = _cloud_user_id()
    if not user_id:
        return False
    data = await _hub_data(
        user_id,
        action="env-var",
        sub_path="table",
        on_error="[oauth] hub credential check failed",
        level=logging.DEBUG,
        unreachable_raises=unreachable_raises,
    )
    values = data.get("values") if data is not None else None
    if not isinstance(values, list):
        return False
    from flow_sdk.core.entity.entity_env.env_types import EnvStatusEnum  # noqa: PLC0415

    # StrEnum, so this compares equal to the raw JSON string — but a rename moves
    # both sides together. A literal here would fail closed exactly like the bug
    # this replaced: the poll would spin its timeout and nothing would say why.
    return any(
        isinstance(v, dict) and v.get("ref_name") == credentials_name and v.get("var_status") == EnvStatusEnum.AVAILABLE
        for v in values
    )


async def hub_credential_value(credentials_name: str, *, verify_held: bool = True) -> Optional[str]:
    """Read the token the hub stored, through the one route that returns a value.

    Needed for providers with LOCAL consumers of the raw token: `git push`, the
    `gh` capability and the repo actions read `github_credentials` out of local
    SOD, and the slack source's credential resolver (`_connection_token`) reads Slack's on every poll from the
    request-less ingest poller. A token that exists only on the hub would leave
    all of those broken while the Connections tab claimed success.

    ``verify_held=False`` skips the discoverability pre-check below. It exists
    for a credential the hub HOLDS but does not ADVERTISE: the provider table
    carries one row per provider pointing at the user token, so an app/bot token
    is never discoverable there even though the value route serves it happily.
    Emitting a second row hub-side is not the fix — that table drives the
    Connections UI and would render a duplicate provider line.
    """
    from flow_sdk.core.oauth.hub_providers import _cloud_user_id  # noqa: PLC0415
    from flow_sdk.instance_settings.runtime import get_assigned_compute_node  # noqa: PLC0415

    # On a deployment's machine: the box is its agent, not a person — it asks for the token its
    # deployment's owner authorized, through the route that answers only a key bound to this machine.
    node = get_assigned_compute_node()
    if node:
        return await _machine_connection_token(node, credentials_name)

    user_id = _cloud_user_id()
    if not user_id:
        return None

    # Ask only for something the hub says it has. Requesting a value the hub does
    # not hold is not merely wasted — a refusal from the hub surfaces to the user
    # as "Cloud request rejected", so the routine "not connected yet" case would
    # pop an error toast at them for nothing.
    if verify_held and not await hub_holds_credential(credentials_name, unreachable_raises=True):
        logger.debug("[oauth] hub does not hold %r; not asking for its value", credentials_name)
        return None

    data = await _hub_data(
        user_id,
        action="env-var",
        sub_path=f"{credentials_name}/value",
        on_error=f"[oauth] could not read {credentials_name!r} from the hub",
        unreachable_raises=True,
    )
    if data is None:
        return None
    value = data.get("value")
    return str(value) if value else None


def hub_credentials_name_for(provider: str, group: str = "") -> str:
    """The hub's own naming for a provider's user token: ``{PROVIDER}_OAUTH_USER_TOKEN``, or
    ``{PROVIDER}_{GROUP}_OAUTH_USER_TOKEN`` for a scope group that is not the default one.

    Mirrors ``OauthProviderConfig.user_credentials_name`` on the hub. Needed
    because a provider can be named differently on each side — GitHub's token is
    ``github_credentials`` locally and ``GITHUB_OAUTH_USER_TOKEN`` on the hub —
    and the poll has to watch the hub's name while the local row keeps ours.
    """
    return f"{'_'.join(filter(None, (provider.strip(), group))).upper()}_OAUTH_USER_TOKEN"


def hub_app_credentials_name_for(provider: str) -> str:
    """The hub's naming for a provider's APP (bot) token: ``{PROVIDER}_OAUTH_APP_TOKEN``.

    Mirrors ``OauthProviderConfig.app_credentials_name`` on the hub, the same way
    ``hub_credentials_name_for`` mirrors its user-token sibling. Slack stores both
    halves of one grant under these two names.

    Unlike the user token this name is NOT advertised in the hub's provider table
    (one row per provider, pointing at the user token), so a caller must read it
    with ``hub_credential_value(..., verify_held=False)``.
    """
    return f"{provider.strip().upper()}_OAUTH_APP_TOKEN"


#: Ceiling on the redirect-reachability preflight. Not a retry or backoff budget:
#: one request, and an unreachable host is the ANSWER rather than something to
#: wait longer for.
REDIRECT_PREFLIGHT_SECONDS = 6


def redirect_host_from(auth_url: str) -> Optional[str]:
    """The ``redirect_uri`` the provider will send the user back to, as an origin."""
    from urllib.parse import parse_qs, urlparse  # noqa: PLC0415

    try:
        redirect = parse_qs(urlparse(auth_url).query).get("redirect_uri", [None])[0]
        if not redirect:
            return None
        parts = urlparse(redirect)
        return f"{parts.scheme}://{parts.netloc}" if parts.netloc else None
    except Exception:  # noqa: BLE001
        return None


async def redirect_unreachable_reason(auth_url: str) -> Optional[str]:
    """``None`` when the flow's callback host answers; else why it will not.

    The failure this prevents is the worst kind: the provider's consent screen
    works perfectly, the user signs in, and the redirect lands on a host that no
    longer exists — so no token is ever stored and the row simply stays "Not
    connected" with nothing said. That is a dead end no amount of retrying
    resolves, and the user cannot see it from the outside.

    Common cause here: the hub builds the redirect from ``OAUTH_LOCAL_PROXY``,
    and a tunnel URL that has since changed leaves it pointing at nothing.

    "Answers HTTP" is NOT sufficient, and assuming it was is what let this slip
    through the first time: a tunnel whose agent has gone away still serves a
    404 from the tunnel provider's edge. So a 404 is accepted (we are asking
    whether something is listening at this origin, not whether the route
    exists), but a gateway that says it has nothing behind it is not — see
    ``_nothing_behind_the_proxy``.
    """
    origin = redirect_host_from(auth_url)
    if not origin:
        return None
    # A loopback redirect is this machine's own callback server; the flow starter
    # just opened it, so probing it proves nothing and can race the bind.
    if _is_loopback(origin):
        return None

    import httpx  # noqa: PLC0415

    try:
        async with httpx.AsyncClient(timeout=REDIRECT_PREFLIGHT_SECONDS, follow_redirects=False) as client:
            # HEAD: the verdict is status + one header; the body of a tunnel's
            # landing page is pure waste on a path that blocks the popup.
            response = await client.head(origin)
        empty = _nothing_behind_the_proxy(response)
        if empty:
            logger.warning("[oauth] redirect host %s answers but has nothing behind it: %s", origin, empty)
            return _unreachable_message(origin, f"but nothing is serving that address ({empty})")
        return None
    except Exception as e:  # noqa: BLE001
        reason = str(e) or type(e).__name__
        logger.warning("[oauth] redirect host %s is unreachable: %s", origin, reason)
        return _unreachable_message(origin, "which is not reachable")


def _unreachable_message(origin: str, problem: str) -> str:
    """The one piece of guidance both refusal paths give. Written once so the two
    do not drift — the consequence and the fix are identical either way; only the
    symptom differs."""
    return (
        f"This provider would send you back to {origin}, {problem}. The flow would "
        "complete at the provider and then have nowhere to return, so no connection "
        "would be stored. Check the hub's OAUTH_LOCAL_PROXY and that the provider "
        "app registers this exact redirect URI."
    )


def _nothing_behind_the_proxy(response: "httpx.Response") -> Optional[str]:
    """A short reason when a reachable host is only an edge with no origin behind it.

    A dead ngrok tunnel and a live one BOTH answer 404 at ``/``; the difference is
    the ``ngrok-error-code`` header the edge adds when it has no agent to forward
    to. The 5xx gateway codes are the same situation for any other reverse proxy.
    """
    tunnel_error = response.headers.get("ngrok-error-code")
    if tunnel_error:
        return str(tunnel_error)
    if response.status_code in (502, 503, 504):
        return f"HTTP {response.status_code}"
    return None


def _is_loopback(origin: str) -> bool:
    """Is this origin a port on THIS machine?

    Deliberately not shared with ``cli/auth/cloud_login._classify_hub``: that one
    answers "is the configured hub local", and counts ``host.docker.internal`` —
    correct there, wrong here, because a browser being redirected does not
    resolve Docker's host alias.
    """
    from urllib.parse import urlparse  # noqa: PLC0415

    return (urlparse(origin).hostname or "").lower() in ("localhost", "127.0.0.1", "::1", "0.0.0.0")


async def _machine_connection_token(node: str, credentials_name: str) -> Optional[str]:
    """This machine's authorized token for ``credentials_name``; ``None`` when not authorized (the hub
    answers 404 for every refusal). Never cached here: a revocation holds from the next ask."""
    from flow_sdk.cloud_client.hub_proxy import HubProxy  # noqa: PLC0415
    from flow_sdk.cloud_client.shared.errors import HubError  # noqa: PLC0415
    from flow_sdk.db.drivers.db_base_record import BuiltinEntityType  # noqa: PLC0415

    try:
        data = await HubProxy.call(
            "GET",
            BuiltinEntityType.COMPUTE_NODE,
            node.removeprefix("compute_node-"),
            "connection-token",
            credentials_name,
        )
    except HubError as e:
        logger.debug("[oauth] this machine has no authorized %r: %s", credentials_name, e.status_code)
        return None
    value = data.get("value") if isinstance(data, dict) else None
    return str(value) if value else None

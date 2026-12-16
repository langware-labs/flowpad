"""Locally-known OAuth providers.

The hub discovers providers by walking plugin manifests and caching them in
``oauth_providers_config_cache``. None of that machinery exists here — no
``PluginManifest``, no ``FunctionCapability``, no ``external_apis/oauth_lib``.
What the rest of the code actually needs from that cache is one mapping:

    provider name -> the name of the SOD entry holding the user's token

This module is that mapping, for the providers this instance can complete a
flow for on its own (see ``flow_sdk/app/actions/desktop_oauth.py``). Providers
defined by the hub are unioned in on top of these at a later layer; when the
two collide the local entry wins, because a locally-held token is directly
resolvable and a hub-held one is not.

``user_credentials_name`` must match what the desktop OAuth flows actually
write, or a connected provider reads as MISSING: ``github_credentials``
(both written through ``desktop_oauth.record_credential``) and ``anthropic_credentials``
(``desktop_oauth.ANTHROPIC_CREDENTIALS_NAME``).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional

from flow_sdk.stream_inbox._locks import keyed_loop_lock, new_registry

logger = logging.getLogger(__name__)

GITHUB = "github"
ANTHROPIC = "anthropic"
#: FlowPad's own account, connected through FlowPad's own OAuth grant.
#:
#: Deliberately NOT the same name as ``OAuthProvider.FLOWPAD_CLOUD``
#: (``"flowpad_cloud"``), which is the pre-existing api-key sign-in and is not a
#: registered provider at all. The two are separate rows on purpose: they are two
#: ways to authenticate the same account, both offered, and a user who has done
#: one can still do the other. Collapsing them onto one name would make the
#: Connections table unable to say which one is connected.
FLOWPAD = "flowpad"
SLACK = "slack"
GOOGLE = "google"
ATLASSIAN = "atlassian"
LINEAR = "linear"
ZOOM = "zoom"
GITLAB = "gitlab"
MICROSOFT = "microsoft"


class OAuthFlowKind(str, Enum):
    """Which OAuth grant a provider's flow uses.

    Surfaced to the user, because the three are not interchangeable from where
    they sit: a code grant hands the browser to the provider and comes back with
    a full-scope token, while a device grant makes them retype a code and — for
    GitHub — is limited to what a device-flow app is registered for.
    """

    #: Authorization code, redirect handled by the hub. The real thing.
    CODE = "code"
    #: Authorization code + PKCE, redirect to a loopback port on this machine.
    #: Also a real code grant; the redirect target is what differs.
    LOOPBACK = "loopback"
    #: RFC 8628 device grant — a user code typed into the provider's site.
    DEVICE = "device"


class TokenShape(str, Enum):
    """What a provider's token response becomes once stored.

    Providers do not agree, and the disagreement is load-bearing: GitHub's SOD
    entry is the token string, Anthropic's is the whole normalized response
    (``access_token``, ``refresh_token``, ``expires_at``, identity fields). This
    is the ONE thing that stays provider-shaped after the flow is generic — and
    it is selected by data rather than by a name comparison. See
    ``provider_probe.token_from_credential``, which exists to read both.
    """

    #: The stored value IS the bearer token.
    BEARER_STRING = "bearer_string"
    #: The stored value is a dict carrying the token plus refresh/identity.
    CREDENTIAL_DICT = "credential_dict"


@dataclass(frozen=True)
class OAuthProbeSpec:
    """A declarative, read-only proof that a provider token works."""

    method: str
    url: str
    query: tuple[tuple[str, str], ...] = ()
    headers: tuple[tuple[str, str], ...] = ()
    success_field: Optional[str] = None
    error_field: Optional[str] = None
    identity_fields: tuple[str, ...] = ()
    account_key_fields: tuple[str, ...] = ()
    account_key_parts: tuple[str, ...] = ()
    #: What ``success_field`` must equal for the response to count as a success.
    #:
    #: Slack answers HTTP 200 with ``{"ok": false}``, so ``success_field`` has
    #: always existed — it was just hard-wired to compare against ``True``. The
    #: hub needs the same mechanism with a different value: ``/current-user`` is a
    #: PUBLIC path, so a token it does not accept comes back 200 carrying
    #: ``{"status": "FAIL", "message": ...}`` rather than a 401, and a probe
    #: reading only the status code would call that verified. Naming the expected
    #: value lets the hub reuse the existing flag instead of adding a second,
    #: weaker one — and, because ``error_field`` comes along with it, the failure
    #: reports what the provider actually said.
    success_value: Any = True
    #: Asked instead when the provider refuses this request (403): a grant that does not cover this
    #: endpoint's scope can still prove itself — and say who it is — through one it does cover.
    fallback: Optional["OAuthProbeSpec"] = None


@dataclass(frozen=True)
class OAuthEndpoints:
    """Where a provider's flow actually goes.

    Nested rather than flattened onto the provider because a device grant and a
    code grant do not have the same URLs — a flat descriptor would carry three
    ``None``s for every entry and invite "which of these apply to me?" at each
    call site. Which ones are set is implied by ``LocalOAuthProvider.kind``.
    """

    token_url: str
    #: CODE / LOOPBACK grants.
    authorize_url: Optional[str] = None
    #: DEVICE grant (RFC 8628).
    device_code_url: Optional[str] = None
    device_grant: Optional[str] = None


@dataclass(frozen=True)
class LocalOAuthProvider:
    """A provider this instance can complete an OAuth flow for by itself."""

    name: str
    display_name: str
    user_credentials_name: str
    icon: Optional[str] = None
    kind: OAuthFlowKind = OAuthFlowKind.LOOPBACK
    scopes: tuple[str, ...] = ()
    #: Scopes a connect adds only when a data source on this machine needs them, to read or to write
    #: back (``core/oauth/wanted_scopes.py``). Nothing outside this list is ever requested that way.
    optional_scopes: tuple[str, ...] = ()

    #: Where the flow goes. ``None`` means "only the hub can run this one" — the
    #: presence of endpoints IS the predicate that used to be a comparison
    #: against the literals "github"/"anthropic" in `get_desktop_oauth_auth_url`.
    #: A provider with a row here but no endpoints still renders in Connections
    #: and still routes to the hub; it just cannot start a flow locally.
    endpoints: Optional[OAuthEndpoints] = None
    #: Env var that overrides the client id, and the fallback baked in here.
    client_id_env: Optional[str] = None
    client_id_default: Optional[str] = None
    #: Env var holding the client secret, for a provider whose token endpoint wants one even with PKCE
    #: (Google's "Desktop app" clients). Unset or empty: the exchange sends no secret.
    client_secret_env: Optional[str] = None
    #: Whether the authorize step sends a PKCE challenge.
    pkce: bool = False
    #: Optional first-party client supporting the registered sandbox callback.
    sandbox_client_id: Optional[str] = None
    #: Provider-hosted code display for remote runtimes without loopback access.
    manual_redirect_uri: Optional[str] = None
    #: Provider-specific authorize params that must NOT leak to other providers
    #: (Anthropic sends a bare ``code=true``). Tuple-of-tuples to keep the
    #: dataclass frozen and hashable.
    extra_authorize_params: tuple[tuple[str, str], ...] = ()
    #: Send the token exchange as JSON instead of a form.
    #:
    #: RFC 6749 §4.1.3 says the token request is
    #: ``application/x-www-form-urlencoded``, and a spec-following provider
    #: (Microsoft, Google) rejects a JSON body outright — Entra answers
    #: ``AADSTS900144: the request body must contain 'grant_type'`` because it
    #: never parsed it. Anthropic's endpoint takes JSON, and it was the only
    #: local code/loopback provider for long enough that JSON became the
    #: hard-coded default. So the DEFAULT is the spec and the exception is
    #: named, rather than the other way round.
    token_request_json: bool = False
    token_shape: TokenShape = TokenShape.BEARER_STRING
    probe: Optional[OAuthProbeSpec] = None
    #: The standard route is delegated to the Hub; local endpoints/client id
    #: are therefore intentionally absent and are not publication defects.
    hub_required: bool = False
    #: OPTIONAL. The local SOD name for this provider's APP (bot) credential,
    #: when the provider issues a second identity alongside the user's. Slack's
    #: one OAuth returns both an `xoxb` bot token and an `xoxp` user token; the
    #: bot is who an agent should speak AS in a channel, and it is the identity
    #: `_ensure_identity` was written to stamp. None means the provider has no
    #: second identity, which is every other provider we ship.
    app_credentials_name: Optional[str] = None
    #: OPTIONAL. The name the hub publishes this provider under when it is not
    #: ours (Google: ``googledrive``). Out-bound hub calls go through
    #: ``hub_provider_name``, in-bound rows through ``local_provider_name``.
    #: None means both sides agree, which is every other provider we ship.
    hub_name: Optional[str] = None
    #: OPTIONAL. The scope group whose token is the provider's own, for a machine that cannot read the hub's
    #: catalogue (``hub_oauth.resolve_group``). Empty: the provider is one group.
    default_group: str = ""


_PROVIDERS: dict[str, LocalOAuthProvider] = {
    GITHUB: LocalOAuthProvider(
        name=GITHUB,
        display_name="GitHub",
        user_credentials_name="github_credentials",
        icon="Github",
        # The DESKTOP-only grant. Preferred only when the hub cannot run the real
        # code flow — see `_handle_auth`.
        kind=OAuthFlowKind.DEVICE,
        scopes=("repo", "read:org"),
        # No client_secret — register an OAuth App, enable Device Flow, then set
        # GITHUB_CLIENT_ID or replace the default. (flowpad.ai - dev, langware-labs)
        endpoints=OAuthEndpoints(
            token_url="https://github.com/login/oauth/access_token",
            device_code_url="https://github.com/login/device/code",
            device_grant="urn:ietf:params:oauth:grant-type:device_code",
        ),
        client_id_env="GITHUB_CLIENT_ID",
        client_id_default="Ov23li9fNEH5ulTFINOZ",
        token_shape=TokenShape.BEARER_STRING,
        probe=OAuthProbeSpec(
            method="GET",
            url="https://api.github.com/user",
            identity_fields=("login", "name"),
            account_key_fields=("id",),
        ),
    ),
    ANTHROPIC: LocalOAuthProvider(
        name=ANTHROPIC,
        # Its token endpoint takes JSON; see the field's note.
        token_request_json=True,
        manual_redirect_uri="https://platform.claude.com/oauth/code/callback",
        display_name="Anthropic",
        user_credentials_name="anthropic_credentials",
        icon="ClaudeCode",
        kind=OAuthFlowKind.LOOPBACK,
        scopes=("user:profile", "user:inference"),
        endpoints=OAuthEndpoints(
            authorize_url="https://claude.ai/oauth/authorize",
            token_url="https://console.anthropic.com/v1/oauth/token",
        ),
        client_id_env="ANTHROPIC_CLIENT_ID",
        client_id_default="9d1c250a-e61b-44d9-88ed-5944d1962f5e",
        pkce=True,
        # Anthropic's authorize step wants a bare `code=true` alongside
        # `response_type=code`. Provider-specific and must not leak.
        extra_authorize_params=(("code", "true"),),
        token_shape=TokenShape.CREDENTIAL_DICT,
        probe=OAuthProbeSpec(
            method="GET",
            url="https://api.anthropic.com/api/oauth/profile",
            headers=(
                ("anthropic-version", "2023-06-01"),
                ("anthropic-beta", "oauth-2025-04-20"),
            ),
            identity_fields=("account.email", "account.display_name", "account.full_name"),
            account_key_fields=("account.uuid",),
        ),
    ),
    GOOGLE: LocalOAuthProvider(
        name=GOOGLE,
        display_name="Google",
        user_credentials_name="google_credentials",
        icon="Google",
        # Google's "Desktop app" client type is exactly this grant: authorize in
        # the browser, redirect to a loopback port, exchange with PKCE.
        kind=OAuthFlowKind.LOOPBACK,
        # Read-only Drive and read-only Storage — what the `gdrive` and
        # `gcs` sources ask for. Listed here AND in each source manifest
        # because this is what the consent screen requests while the manifest is what
        # the source declares it needs; the verify path asserts the granted set covers
        # the requested one.
        #
        # `devstorage.read_only` was missing until GCS shipped, so a Google connection
        # granted before then carries Drive only and every GCS call 403s — including the
        # bucket picker, which then reads as "this project has no buckets". Adding a
        # scope invalidates existing consent: anyone already connected reconnects once.
        scopes=(
            "https://www.googleapis.com/auth/drive.readonly",
            "https://www.googleapis.com/auth/devstorage.read_only",
        ),
        # Full Drive, asked for only while a Drive source on this machine writes back (not read-only).
        # A restricted scope: a person connecting only to read never consents to it.
        # Full mail access, asked for only while a declared credential offers a sign-in with this provider
        # covering it as one of its ways (``wanted_scopes``).
        # Read-write Storage, asked for only while a dataset keeps its rows in a GCS bucket.
        # The calendar, asked for only while a calendar source reads it.
        optional_scopes=(
            "https://www.googleapis.com/auth/drive",
            "https://mail.google.com/",
            "https://www.googleapis.com/auth/devstorage.read_write",
            "https://www.googleapis.com/auth/calendar",
        ),
        endpoints=OAuthEndpoints(
            authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
            token_url="https://oauth2.googleapis.com/token",
        ),
        # No default: unlike GitHub and Anthropic, this repo has no registered
        # Google client to fall back on. Set GOOGLE_CLIENT_ID from a Google Cloud
        # OAuth client of type "Desktop app" to run the flow here. Without one,
        # `prefers_hub_flow` routes the connection to the hub's plugin, which asks
        # for the same scopes; the grant is adopted into `google_credentials` and
        # refreshed through the hub mirror.
        client_id_env="GOOGLE_CLIENT_ID",
        client_id_default=None,
        # Google's token endpoint wants a Desktop client's secret alongside PKCE.
        client_secret_env="GOOGLE_CLIENT_SECRET",
        # The hub's plugin keeps this name: the Google web client registers its
        # callback URL by it on every hub host.
        hub_name="googledrive",
        default_group="drive",
        pkce=True,
        # Google returns access_token + refresh_token + expiry, and the refresh
        # token is the half that matters — an access token lasts an hour.
        token_shape=TokenShape.CREDENTIAL_DICT,
        probe=OAuthProbeSpec(
            method="GET",
            url="https://www.googleapis.com/drive/v3/about",
            query=(("fields", "user(permissionId,displayName,emailAddress)"),),
            identity_fields=("user.emailAddress", "user.displayName"),
            account_key_fields=("user.permissionId",),
            # A mail-only grant (no Drive scope): the Gmail profile proves it and names the account.
            fallback=OAuthProbeSpec(
                method="GET",
                url="https://gmail.googleapis.com/gmail/v1/users/me/profile",
                identity_fields=("emailAddress",),
                account_key_fields=("emailAddress",),
            ),
        ),
    ),
    MICROSOFT: LocalOAuthProvider(
        name=MICROSOFT,
        display_name="Microsoft",
        user_credentials_name="microsoft_credentials",
        icon="Microsoft",
        # GOOGLE's shape, NOT Slack's, and the difference is load-bearing. A
        # Teams source is POLLED, and a background poll has no request user, so
        # `credential_for` lands on the local tier and can never reach a
        # hub-held token (see its docstring). Slack gets away with a hub flow
        # because its bot token does not expire and is copied down once; a
        # Microsoft access token lasts an hour, so a copy would be stale before
        # the next poll. Entra ID supports a public client with PKCE and a
        # loopback redirect — the same desktop grant Google Drive uses — which
        # keeps the refresh token on this machine where the poller can spend it.
        kind=OAuthFlowKind.LOOPBACK,
        # `offline_access` is the one that matters: without it there is no
        # refresh token and the connection dies after an hour. The provider's
        # OWN set is only the sign-in: Teams and Outlook share this one app, and
        # Teams' channel scopes do not exist for a personal Microsoft account,
        # so asking for them on every sign-in refuses Outlook.com outright. Each
        # source asks for its own from its manifest (``wanted_scopes``); Graph
        # tokens carry every scope the account has consented to, so a second
        # source's consent adds to the first instead of replacing it.
        scopes=(
            "offline_access",
            "User.Read",
        ),
        # Teams channels (work/school accounts only) and Outlook mail.
        optional_scopes=(
            "Team.ReadBasic.All",
            "Channel.ReadBasic.All",
            "ChannelMessage.Read.All",
            "ChannelMessage.Send",
            "Mail.ReadWrite",
            "Mail.Send",
        ),
        endpoints=OAuthEndpoints(
            # `common` covers any work/school tenant. A single-tenant app
            # registration replaces it with the tenant id, which is a change to
            # the app, not to this table.
            authorize_url="https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
            token_url="https://login.microsoftonline.com/common/oauth2/v2.0/token",
        ),
        # Langware's Entra app "Flowpad" (tenant langware labs ltd): a public
        # "Mobile and desktop" client with `http://localhost` as its redirect,
        # open to any work/school tenant and to personal Microsoft accounts. A
        # public client id is not a secret. MICROSOFT_CLIENT_ID overrides it.
        client_id_env="MICROSOFT_CLIENT_ID",
        client_id_default="54731719-98a1-4530-8a7b-7f3809b6d9fe",
        pkce=True,
        # access_token + refresh_token + expiry: the refresh half is what the
        # poller spends an hour from now.
        token_shape=TokenShape.CREDENTIAL_DICT,
        probe=OAuthProbeSpec(
            method="GET",
            url="https://graph.microsoft.com/v1.0/me",
            identity_fields=("userPrincipalName", "displayName"),
            account_key_fields=("id",),
        ),
    ),
    SLACK: LocalOAuthProvider(
        name=SLACK,
        display_name="Slack",
        user_credentials_name="slack_credentials",
        icon="Slack",
        # The hub runs this one: it holds the client secret, and Slack matches
        # the redirect URI against the app's registered
        # `<hub>/api/v1/graph/oauth/slack/callback`. A loopback port could never
        # be registered, so `endpoints` is None and `prefers_hub_flow` routes it.
        kind=OAuthFlowKind.CODE,
        endpoints=None,
        # Scopes live in the hub's plugin manifest, which is what actually asks
        # for them. Publishing a second list here would drift from the consent
        # screen the user really sees.
        scopes=(),
        # Slack's token is a bearer string.
        token_shape=TokenShape.BEARER_STRING,
        probe=OAuthProbeSpec(
            method="POST",
            url="https://slack.com/api/auth.test",
            success_field="ok",
            error_field="error",
            identity_fields=("user", "team"),
            account_key_parts=("team_id", "user_id"),
        ),
        hub_required=True,
        # the slack source's credential resolver (`_connection_token`) calls `token_for(SLACK)` on every poll, from the
        # background poller, which has no request user and so cannot reach the hub
        # tier. Adoption runs once inside the wait-callback request (which can),
        # and the poller then reads local SOD.
        # The bot half of the same grant. An agent posts AS this, not as the
        # human who connected — which is also what makes an inbound message from
        # that human read as someone else, so a reply is addressable at all.
        app_credentials_name="slack_bot_credentials",
    ),
    ATLASSIAN: LocalOAuthProvider(
        name=ATLASSIAN,
        display_name="Atlassian",
        user_credentials_name="atlassian_credentials",
        icon="Atlassian",
        # Same shape as Slack: the hub holds the client secret and the
        # registered callback URLs (exact-match, hub-hosted), so the desktop
        # can only delegate. `endpoints=None` is what routes it there.
        kind=OAuthFlowKind.CODE,
        endpoints=None,
        # Scopes are the hub plugin's; the consent screen shows that list.
        scopes=(),
        token_shape=TokenShape.BEARER_STRING,
        # `/me` answers with account_id/email/name for any token carrying
        # `read:me`. Site-scoped calls need a cloud_id and are not a probe.
        probe=OAuthProbeSpec(
            method="GET",
            url="https://api.atlassian.com/me",
            identity_fields=("email", "name"),
            account_key_fields=("account_id",),
        ),
        hub_required=True,
    ),
    LINEAR: LocalOAuthProvider(
        name=LINEAR,
        display_name="Linear",
        user_credentials_name="linear_credentials",
        icon="Linear",
        # Hub-run code flow, like Slack and Atlassian.
        kind=OAuthFlowKind.CODE,
        endpoints=None,
        scopes=(),
        token_shape=TokenShape.BEARER_STRING,
        # GraphQL over GET: the query rides in the URL, and the JSON content-type
        # is what gets the request past Linear's CSRF guard.
        probe=OAuthProbeSpec(
            method="GET",
            url="https://api.linear.app/graphql",
            query=(("query", "{ viewer { id name email } }"),),
            headers=(("Content-Type", "application/json"),),
            identity_fields=("data.viewer.email", "data.viewer.name"),
            account_key_fields=("data.viewer.id",),
        ),
        hub_required=True,
    ),
    ZOOM: LocalOAuthProvider(
        name=ZOOM,
        display_name="Zoom",
        user_credentials_name="zoom_credentials",
        icon="Zoom",
        # Hub-run code flow, like Slack and Linear: the hub holds the client
        # secret (Zoom's token endpoint wants it as HTTP Basic) and the
        # registered callbacks. The app's scopes are ticked in the Zoom console.
        kind=OAuthFlowKind.CODE,
        endpoints=None,
        scopes=(),
        token_shape=TokenShape.BEARER_STRING,
        # `/users/me` needs `user:read:user` and names the person who consented.
        probe=OAuthProbeSpec(
            method="GET",
            url="https://api.zoom.us/v2/users/me",
            identity_fields=("email", "display_name"),
            account_key_fields=("id",),
        ),
        hub_required=True,
    ),
    FLOWPAD: LocalOAuthProvider(
        name=FLOWPAD,
        # Named for the method, because the account already has a row: the
        # api-key sign-in renders as "FlowPad" (flowpad-connection-row.tsx). Two
        # rows reading "FlowPad" would be a puzzle; this one says how it connects.
        display_name="FlowPad (OAuth)",
        user_credentials_name="flowpad_credentials",
        # PLACEHOLDER, not a design choice: the brands pack has no `flowpad.svg`,
        # so "Flowpad" resolved to nothing and the icon fence failed
        # (test_icon_spec: "icon names nothing serves exactly"). A served lucide
        # name keeps the row rendering — the hub IS the cloud side of this
        # connection, so it is at least honest — but the FlowPad mark belongs
        # here. Swap this for "Flowpad" the moment artwork lands in
        # flow_sdk/server/icons/brands/ with a matching icon_pack.json entry;
        # only a logo.png exists today and inventing a vector from it is a
        # brand decision, not a build fix.
        icon="Cloud",
        # A real authorization-code grant against the hub's own
        # /api/v1/oauth/authorize + /oauth/token, redirected to a loopback port —
        # RFC 8252, the same grant Google and Microsoft use here. NOT
        # OAuthFlowKind.CODE: that means "the hub runs this flow against a third
        # party on our behalf", and here the hub is the authorization server
        # itself, so the flow is ours to run.
        kind=OAuthFlowKind.LOOPBACK,
        # `{hub}` is expanded at lookup time against the configured hub — prod,
        # staging or a local one. Every other provider is a fixed third party and
        # so carries literal URLs; FlowPad's authorization server is whichever hub
        # this instance points at, and a literal here would hard-wire one
        # environment into a table that is otherwise environment-free. Keeping it
        # a template means the URLs still live in this table, where a reader looks
        # for them. See `_with_hub_endpoints`.
        endpoints=OAuthEndpoints(
            authorize_url="{hub}/oauth/authorize",
            token_url="{hub}/oauth/token",
        ),
        # Scopes are not modelled yet: the hub issues one credential carrying the
        # user's own authority, exactly as the api-key login does. An empty tuple
        # is the honest statement, and inventing scope names the server does not
        # enforce would be worse than none.
        scopes=(),
        # A public client (RFC 8252 §8.5): a desktop binary ships no secret,
        # because a secret inside a distributed binary is not one. PKCE is what
        # authenticates the exchange. The id is a fixed, PUBLIC identifier — so
        # unlike Google/Microsoft it carries a default and needs no setup, and
        # the env var is here only to point a dev build at a differently
        # configured hub.
        client_id_env="FLOWPAD_OAUTH_CLIENT_ID",
        client_id_default="flowpad-desktop",
        sandbox_client_id="flowpad-sandbox",
        pkce=True,
        # The hub's token response is `{access_token, token_type, scope}` — no
        # refresh token, because the credential it returns does not expire (the
        # same non-expiring key the api-key login has always minted). Stored as
        # a dict anyway so that when the hub does start issuing an expiry and a
        # refresh token, the stored shape does not have to change under it.
        token_shape=TokenShape.CREDENTIAL_DICT,
        probe=OAuthProbeSpec(
            method="GET",
            url="{hub}/current-principal",
            # The hub answers in its `{status, message, data}` envelope, so the
            # verdict is the envelope's own status and every other field is
            # addressed under `data.`. Reading the envelope rather than inferring
            # from a missing id also means a rejection reports the hub's message.
            success_field="status",
            success_value="SUCCESS",
            error_field="message",
            identity_fields=("data.email", "data.name"),
            account_key_fields=("data.id",),
        ),
        # The whole point is that this credential lives on THIS machine and is
        # never fetched from the hub — the hub is the issuer, not a holder.
        hub_required=False,
    ),
    GITLAB: LocalOAuthProvider(
        name=GITLAB,
        display_name="GitLab",
        user_credentials_name="gitlab_credentials",
        # lucide ships this one, so the name is all the frontend needs.
        icon="Gitlab",
        kind=OAuthFlowKind.CODE,
        endpoints=None,
        scopes=(),
        token_shape=TokenShape.BEARER_STRING,
        probe=OAuthProbeSpec(
            method="GET",
            url="https://gitlab.com/api/v4/user",
            identity_fields=("email", "username"),
            account_key_fields=("id",),
        ),
        hub_required=True,
    ),
}

#: The hub-name aliases, both ways, read off the static table once. Test
#: providers declare none, so neither map needs the dynamic set.
_HUB_NAME_OF: dict[str, str] = {name: p.hub_name for name, p in _PROVIDERS.items() if p.hub_name}
_LOCAL_NAME_OF: dict[str, str] = {hub.lower(): name for name, hub in _HUB_NAME_OF.items()}


def _client_id(provider: LocalOAuthProvider) -> Optional[str]:
    """The descriptor's client id: env override, else its default."""
    import os  # noqa: PLC0415

    override = os.getenv(provider.client_id_env) if provider.client_id_env else None
    return override or provider.client_id_default


def client_secret_for(name: str) -> Optional[str]:
    """A provider's OAuth client secret from its env var, or None when it declares none or it is unset."""
    import os  # noqa: PLC0415

    provider = get_local_provider(name)
    env = provider.client_secret_env if provider is not None else None
    return (os.getenv(env) or None) if env else None


def client_id_for(name: str) -> Optional[str]:
    """A provider's OAuth client id: env override, else the registry default.

    One function instead of `_get_<provider>_client_id` per provider, so a new
    provider's client id is a data change like everything else about it.
    """
    provider = get_local_provider(name)
    return _client_id(provider) if provider is not None else None


def local_flow_executable(provider: LocalOAuthProvider) -> bool:
    """Whether this machine can run the provider's grant by itself: the
    endpoints the grant needs, and a client id to present to them. The ONE
    encoding of that fact — `publishable_local_providers` and `prefers_hub_flow`
    both read it, so a row never advertises a flow the button cannot start."""
    endpoints = provider.endpoints
    return (
        endpoints is not None
        and bool(endpoints.token_url)
        and (provider.kind == OAuthFlowKind.DEVICE or bool(endpoints.authorize_url))
        and bool(_client_id(provider))
    )


def _with_hub_endpoints(provider: LocalOAuthProvider) -> LocalOAuthProvider:
    """Expand ``{hub}`` in a provider's URLs against the configured hub.

    The placeholder IS the predicate — a provider whose URLs carry no ``{hub}``
    is returned untouched, so this costs one substring check for the fixed third
    parties and needs no per-provider flag to say which kind it is.

    Resolved at every lookup rather than baked into the table at import, because
    the hub is per-instance configuration. Note what that does and does not buy:
    ``ApiConfig`` reads ``default_service_config.flowpad_hub_url`` at call time,
    but that config object is itself built when ``flow_sdk.config`` is imported —
    so setting ``FLOWPAD_HUB_URL`` after import changes nothing (it has to be in
    the process env before start). What this is NOT is a live re-read; do not
    rely on it as one.

    A hub URL that cannot be resolved leaves the placeholder unexpanded and
    returns the provider as-is, which surfaces through the ordinary "cannot start
    a flow" path rather than as a half-built URL.
    """
    from dataclasses import replace  # noqa: PLC0415

    endpoints, probe = provider.endpoints, provider.probe
    urls = [u for u in (getattr(endpoints, "authorize_url", None), getattr(endpoints, "token_url", None),
                        getattr(probe, "url", None)) if u]
    if not any("{hub}" in u for u in urls):
        return provider
    try:
        from flow_sdk.cloud_client import ApiConfig  # noqa: PLC0415

        base = (ApiConfig.from_env().api_base_url or "").rstrip("/")
    except Exception:  # noqa: BLE001 — an unresolvable hub is "no local flow", not a crash
        logger.debug("provider_registry: could not resolve the hub base URL", exc_info=True)
        return provider
    if not base:
        return provider

    def _expand(url: Optional[str]) -> Optional[str]:
        return url.replace("{hub}", base) if url else url

    if endpoints is not None:
        endpoints = replace(
            endpoints,
            authorize_url=_expand(endpoints.authorize_url),
            token_url=_expand(endpoints.token_url) or "",
        )
    if probe is not None:
        probe = replace(probe, url=_expand(probe.url) or "")
    return replace(provider, endpoints=endpoints, probe=probe)


#: The end-to-end test providers' names. Distinct from the hub plugin's ``dummyauth``,
#: so a local row never shadows the hub one (local wins a name collision).
TEST_LOOPBACK = "dummyloop"
TEST_DEVICE = "dummydevice"


def _test_providers() -> dict[str, LocalOAuthProvider]:
    """A loopback provider for unattended end-to-end runs, only under ``FLOWPAD_ENABLE_TEST_OAUTH``.

    The same flag the hub's ``dummyauth`` plugin reads. It targets
    ``tests/utils/dummy_oauth_server.py`` (``DUMMY_OAUTH_BASE_URL``), which approves
    without a person, so the CLI, SDK and browser can each run a real PKCE loopback
    grant against a real backend. Read at lookup time, like the hub URL, so a spawned
    test backend picks it up from its own environment.
    """
    import os  # noqa: PLC0415

    from flow_sdk.utils.environment import get_bool_env_var  # noqa: PLC0415

    if not get_bool_env_var("FLOWPAD_ENABLE_TEST_OAUTH", False):
        return {}
    base = os.getenv("DUMMY_OAUTH_BASE_URL", "http://127.0.0.1:6787").rstrip("/")
    probe = OAuthProbeSpec(
        method="GET",
        url=f"{base}/userinfo",
        success_field="ok",
        identity_fields=("login",),
        account_key_fields=("id",),
    )
    common = dict(icon="Cloud", client_id_env="DUMMYAUTH_CLIENT_ID", client_id_default="dummy-client", probe=probe)
    return {
        TEST_LOOPBACK: LocalOAuthProvider(
            name=TEST_LOOPBACK,
            display_name="Dummy (loopback)",
            user_credentials_name=f"{TEST_LOOPBACK}_credentials",
            kind=OAuthFlowKind.LOOPBACK,
            endpoints=OAuthEndpoints(token_url=f"{base}/token", authorize_url=f"{base}/authorize"),
            pkce=True,
            **common,
        ),
        TEST_DEVICE: LocalOAuthProvider(
            name=TEST_DEVICE,
            display_name="Dummy (device)",
            user_credentials_name=f"{TEST_DEVICE}_credentials",
            kind=OAuthFlowKind.DEVICE,
            endpoints=OAuthEndpoints(
                token_url=f"{base}/token",
                device_code_url=f"{base}/device/code",
                device_grant="urn:ietf:params:oauth:grant-type:device_code",
            ),
            **common,
        ),
    }


def _all_providers() -> dict[str, LocalOAuthProvider]:
    return {**_PROVIDERS, **_test_providers()}


def get_local_provider(name: str) -> Optional[LocalOAuthProvider]:
    """Look up a provider by name, case-insensitively. ``None`` when unknown."""
    provider = _all_providers().get((name or "").strip().lower())
    return _with_hub_endpoints(provider) if provider is not None else None


def local_providers() -> list[LocalOAuthProvider]:
    """Every locally-known provider, in a stable order."""
    providers = _all_providers()
    return [_with_hub_endpoints(providers[name]) for name in sorted(providers)]


def publishable_local_providers() -> list[LocalOAuthProvider]:
    """Providers with a complete connection contract: a probe, a credential
    name, and a flow that can run — here, or on the hub. An entry that declares
    a ``hub_name`` is hub-run by construction: the hub's row merges onto it in
    ``union_providers`` under OUR name and credential entry."""
    return [
        provider
        for provider in local_providers()
        if provider.probe is not None
        and bool(provider.user_credentials_name)
        and (provider.hub_required or bool(provider.hub_name) or local_flow_executable(provider))
    ]


def user_credentials_name(name: str) -> Optional[str]:
    """The SOD entry name holding this provider's user token, or ``None``.

    Callers that previously read ``oauth_providers_config_cache[p].user_credentials_name``
    and would have raised ``KeyError`` on an unknown provider should treat
    ``None`` as "not a provider we can resolve locally".
    """
    provider = get_local_provider(name)
    return provider.user_credentials_name if provider else None


def group_credentials_name(base: str, group: str) -> str:
    """The local SOD name of a provider's NON-default scope group's token, from its default name:
    ``google_credentials`` + ``gmail`` → ``google_gmail_credentials``. Each group keeps its own token."""
    from flow_sdk.schema.data_spec.connection_need_spec import token_name  # noqa: PLC0415

    return token_name(base, group)


def app_credentials_name(name: str) -> Optional[str]:
    """The SOD entry name holding this provider's APP (bot) token, or ``None``.

    ``None`` for every provider that issues only one identity, which is all of
    them but Slack — so a caller can ask unconditionally.
    """
    provider = get_local_provider(name)
    return provider.app_credentials_name if provider else None


def hub_provider_name(name: str) -> str:
    """The name the hub knows ``name`` by — ``name`` itself unless the registry
    entry declares a ``hub_name``. Applied wherever a provider name is put into
    a hub URL or a hub credential name."""
    key = (name or "").strip()
    return _HUB_NAME_OF.get(key.lower(), key)


def local_provider_name(hub_name: str) -> str:
    """The inverse: what a hub row is called here."""
    key = (hub_name or "").strip()
    return _LOCAL_NAME_OF.get(key.lower(), key)


def prefers_hub_flow(name: str) -> bool:
    """Whether this provider should run its flow on the hub when one is available.

    True for a provider we do not know at all, for one we can only complete with
    a DEVICE grant, and for one that has NO local endpoints — Slack, whose client
    secret and registered redirect URI both live on the hub. False for a local
    code grant (Anthropic's loopback), which is already the real thing.

    The endpoints clause is what lets a hub-run provider still have a registry
    entry. That entry is not decoration: `_adopt_hub_credential` copies a
    hub-held token into local SOD only for a provider it can look up, so without
    one the desktop finishes the flow holding a row and no token.

    The ONE encoding of that rule. `_handle_auth` routes by it and the provider
    row derives its advertised grant from it — written twice, the table would
    eventually claim a grant the button does not run.
    """
    local = get_local_provider(name)
    if local is None:
        return True
    # A grant this machine cannot run (no endpoints, or no client id to present
    # to them) can only run on the hub.
    return local.kind == OAuthFlowKind.DEVICE or not local_flow_executable(local)


def normalize_credential_dict(provider: LocalOAuthProvider, token_response: dict) -> dict:
    """The stored shape for a CREDENTIAL_DICT provider.

    Persists only Flowpad-owned OAuth fields — never the harness's own
    credentials. Selected by ``TokenShape``, not by provider name, so this is
    the one place a provider's token shape is allowed to matter.
    """
    import time  # noqa: PLC0415

    now = int(time.time() * 1000)
    expires_at = token_response.get("expires_at")
    expires_in = token_response.get("expires_in")
    if expires_at is None and expires_in is not None:
        try:
            expires_at = now + int(expires_in) * 1000
        except (TypeError, ValueError):
            expires_at = None

    scope = token_response.get("scope")
    scopes = token_response.get("scopes")
    if scopes is None and isinstance(scope, str):
        scopes = scope.split()

    credentials = {
        "provider": provider.name,
        "access_token": token_response.get("access_token"),
        "refresh_token": token_response.get("refresh_token"),
        "token_type": token_response.get("token_type"),
        "scope": scope,
        "scopes": scopes or [],
        "expires_at": expires_at,
        "created_at": now,
    }
    for key in (
        "account",
        "account_uuid",
        "email",
        "organization",
        "organization_name",
        "organization_uuid",
        "subscription_type",
        "rate_limit_tier",
    ):
        if key in token_response:
            credentials[key] = token_response[key]
    return credentials


def token_request(provider: LocalOAuthProvider, data: dict) -> dict:
    """``httpx`` keyword arguments for a POST to ``provider``'s token endpoint carrying ``data``.

    FORM-encoded unless the provider is the exception: RFC 6749 §4.1.3 says the
    token request is ``application/x-www-form-urlencoded``, and a spec-following
    endpoint rejects a JSON body outright rather than ignoring it (Entra answers
    ``AADSTS900144: the request body must contain 'grant_type'``). One builder for
    the code exchange and the refresh, so neither drifts from the other.
    """
    if provider.token_request_json:
        body, content_type = {"json": data}, "application/json"
    else:
        body, content_type = {"data": data}, "application/x-www-form-urlencoded"
    return {**body, "headers": {"Content-Type": content_type, "Accept": "application/json"}}


#: Refresh a local grant this close to its expiry (ms), so a token handed out does not die mid-call.
REFRESH_MARGIN_MS = 60_000


def _is_local_grant(value: Any) -> bool:
    """A grant this machine got itself (loopback): a dict holding a ``refresh_token``. A hub-mirrored
    grant is the hub's to refresh."""
    from flow_sdk.core.oauth.hub_mirror import is_hub_mirror  # noqa: PLC0415

    return isinstance(value, dict) and bool(value.get("refresh_token")) and not is_hub_mirror(value)


async def refresh_local_grant(provider: str, value: Any) -> Any:
    """``value`` with a fresh access token when it is a local grant (a dict holding a ``refresh_token``)
    that has expired or is about to; else ``value`` itself. Asks the provider's ``token_url`` with its client
    id (and its client secret, only when one is set). A refresh the provider refuses leaves ``value`` as it was
    — the caller's own check then says the sign-in is stale. A hub-mirrored grant is the hub's to refresh."""
    import time  # noqa: PLC0415

    if not _is_local_grant(value):
        return value
    expires_at = value.get("expires_at")
    if not isinstance(expires_at, (int, float)):
        return value
    now = int(time.time() * 1000)
    if expires_at < 10**12:  # seconds, not ms
        expires_at *= 1000
    if expires_at > now + REFRESH_MARGIN_MS:
        return value
    spec = get_local_provider(provider)
    client_id = client_id_for(provider)
    if spec is None or not spec.endpoints.token_url or not client_id:
        return value
    form = {"grant_type": "refresh_token", "refresh_token": value["refresh_token"], "client_id": client_id}
    if secret := client_secret_for(provider):
        form["client_secret"] = secret
    try:
        import httpx  # noqa: PLC0415

        from flow_sdk.core.oauth.provider_probe import PROBE_TIMEOUT_SECONDS  # noqa: PLC0415

        # The same bound the connection's own probe has: one request to the same provider.
        async with httpx.AsyncClient(timeout=PROBE_TIMEOUT_SECONDS) as client:
            response = await client.post(spec.endpoints.token_url, **token_request(spec, form))
        body = response.json() if response.status_code == 200 else None
    except Exception:  # noqa: BLE001 — unreachable: the stale grant stands, and its check says so
        logger.warning("%s: could not refresh the local grant", provider, exc_info=True)
        return value
    if not isinstance(body, dict) or not body.get("access_token"):
        logger.warning("%s: the provider refused to refresh the local grant (%s)", provider, response.status_code)
        return value
    # The stored shape the code exchange writes; what the refresh response leaves out (the refresh token,
    # the scope, the account fields) stays as the grant had it.
    normalized = normalize_credential_dict(spec, {"expires_in": 3600, **body})
    return {**value, **{k: v for k, v in normalized.items() if v not in (None, [])}}


#: One refresh at a time per (provider, user): two readers of an expiring grant must not both spend its
#: refresh token (a provider that rotates it voids the loser's).
_REFRESH_LOCKS = new_registry()


def _refresh_lock(provider: str, user_id: str) -> asyncio.Lock:
    return keyed_loop_lock(_REFRESH_LOCKS, f"{provider}\0{user_id}")


async def credential_for(
    provider: str, *, user: Any = None, hub: bool = True, name: str | None = None, group: str = "", fresh: bool = False
) -> Any:
    """The stored credential for ``provider`` in whatever shape it was saved
    (GitHub: the token string; Anthropic: the normalized OAuth dict), or ``None``.

    Tiers, in order: the current request's user (re-read, so a token stored
    since the process booted is visible), then this machine's local user when
    it is a different principal, then the hub. Connection sharing copies a
    hub-held token down, so on a set-up machine it is already local, and the
    hub covers the window before a desktop has adopted it. Background contexts
    (discovery sweeps, the OAuth poll task) have no request user and land on
    the local tier. ``hub=False`` skips the hub round trip for a credential
    that is desktop-local by construction (Anthropic).

    ``user`` names ONE principal (a ``User`` or its typeid) and disables the
    chain — the publish path acts for an explicit actor, never a fallback.

    ``fresh=True`` is for a caller that HANDS THE TOKEN OUT (``token_for``): a local
    grant that has expired or is about to is refreshed first and written back. A
    plain read (a status row, an identity) leaves the grant as it is stored.

    One copy, because the precedence IS the policy: it lived in six places
    (two ingest drivers, two "current user" action helpers, a publish-side
    resolver and a capability probe) and a new tier reached some of them.
    Absence is the normal case for a provider nobody connected, so it answers None — but
    a hub that cannot be reached raises ``SourceUnavailable``: "could not ask" is not
    "signed out", and a source polled during an outage must retry, not park.
    """
    # ``name`` reads a NON-default credential for the same provider (Slack's bot token beside the user's);
    # ``group`` a scope group's own (Gmail's beside Drive's). A group the hub does not have holds nothing.
    from flow_sdk.core.oauth import resolve_user_credentials_name  # noqa: PLC0415
    from flow_sdk.core.oauth.hub_oauth import resolve_group  # noqa: PLC0415

    scope = await resolve_group(provider, group) if group and not name else None
    if scope is not None and scope.refusal:
        return None
    if scope is not None and scope.sent:  # else the default group, whose token is the provider's own
        entry = scope.local_name
    else:
        scope = None
        entry = name or user_credentials_name(provider)
        entry = entry or (await resolve_user_credentials_name(provider) if hub else None)
    if not entry:
        return None

    from flow_sdk.builtin.user import User  # noqa: PLC0415
    from flow_sdk.core.oauth.hub_mirror import HubMirrorUnavailable  # noqa: PLC0415
    from flow_sdk.sources.errors import SourceUnavailable  # noqa: PLC0415
    from flow_sdk.request_context.methods import (  # noqa: PLC0415
        get_current_request_user_fresh,
        get_user_credentials,
        set_user_credentials,
    )

    async def _read(target: Any) -> Any:
        u = target if isinstance(target, User) else await User.get_by_typeid(target)
        if u is None:
            return None
        try:
            value = await get_user_credentials(u, entry, u.id)
        except KeyError:  # no SOD entry — the ordinary "not connected"
            return None
        if not fresh or not _is_local_grant(value):
            return value
        # A grant this machine got itself (loopback) is refreshed where a token is handed out: an access token
        # lasts an hour, and nothing else spends the refresh token. Re-read under the lock — the reader that
        # waited finds the grant the first one already refreshed.
        async with _refresh_lock(provider, str(u.id)):
            value = await get_user_credentials(u, entry, u.id)
            refreshed = await refresh_local_grant(provider, value)
            if refreshed is not value:
                await set_user_credentials(u, entry, refreshed, u.id)
            return refreshed

    try:
        if user is not None:
            return await _read(user)
        seen: set[str] = set()
        for target in (await get_current_request_user_fresh(), await User.get_local()):
            if target is None or getattr(target, "id", None) in seen:
                continue
            seen.add(getattr(target, "id", None))
            value = await _read(target)
            if value:
                return value
    except HubMirrorUnavailable:
        return None
    except SourceUnavailable:
        raise
    except Exception:  # noqa: BLE001
        logger.debug("%s: no local credential", provider, exc_info=True)

    if not hub:
        return None
    try:
        from flow_sdk.core.oauth.hub_oauth import (  # noqa: PLC0415
            hub_app_credentials_name_for,
            hub_credential_value,
            hub_credentials_name_for,
        )
        from flow_sdk.instance_settings.runtime import get_assigned_compute_node  # noqa: PLC0415

        if scope is not None:
            # A deployment's machine holds no copy, so it asks for the group's own token. A person's computer keeps
            # one from the sign-in, and the hub's table does not say whether it holds a group's.
            if not get_assigned_compute_node():
                return None
            return await hub_credential_value(scope.hub_name)
        if name:
            # The provider's APP (bot) token is the one non-default name the hub holds too (Slack's bot beside
            # the user's grant). The hub does not advertise it, so it is read without the held pre-check. Any
            # other explicit name is local-only.
            if name != app_credentials_name(provider):
                return None
            return await hub_credential_value(hub_app_credentials_name_for(provider), verify_held=False)
        return await hub_credential_value(hub_credentials_name_for(provider))
    except SourceUnavailable:
        raise
    except Exception:  # noqa: BLE001
        logger.debug("%s: no hub credential", provider, exc_info=True)
        return None


async def granted_scopes(provider: str, user: Any, *, name: str | None = None) -> tuple[str, ...]:
    """What the provider GRANTED ``user``'s stored token for ``provider`` (``name``: a scope group's own
    token), as kept with the copy — a local grant's token response, or the hub's record on a mirror.
    Empty when unknown or not held. A plain read: no refresh, no hub call."""
    entry = name or user_credentials_name(provider)
    if not entry or user is None:
        return ()
    from flow_sdk.request_context.methods import stored_user_credentials  # noqa: PLC0415

    try:
        value = await stored_user_credentials(user, entry, user.id)
    except KeyError:
        return ()
    except Exception:  # noqa: BLE001 — never raises: a status read must not fail on one row
        logger.debug("%s: granted scopes unreadable", provider, exc_info=True)
        return ()
    scopes = value.get("scopes") if isinstance(value, dict) else None
    return tuple(str(s) for s in scopes) if isinstance(scopes, list) else ()


async def group_credentials(provider: str, group: str) -> str | None:
    """The local token name of ``provider``'s scope group ``group`` (``gmail`` → ``google_gmail_credentials``);
    ``None`` for no group or the default one, whose token is the provider's own."""
    if not group:
        return None
    from flow_sdk.core.oauth.hub_oauth import resolve_group  # noqa: PLC0415

    names = await resolve_group(provider, group)
    return names.local_name if names.sent else None


async def missing_granted(
    provider: str, scopes: "list[str] | tuple[str, ...]", *, name: str | None = None, group: str = ""
) -> list[str]:
    """The scopes of ``scopes`` the provider did NOT grant this machine's token (``name``: a group's own).
    An unrecorded grant (one made before grants were kept) is taken as covering: ``[]``."""
    if not scopes:
        return []
    from flow_sdk.core.connections.specs import _connection_user  # noqa: PLC0415

    name = name or await group_credentials(provider, group)
    granted = await granted_scopes(provider, await _connection_user(), name=name)
    return [s for s in dict.fromkeys(scopes) if granted and s not in granted]


def grant_gap(missing: "list[str] | tuple[str, ...]", title: str = "") -> str:
    """The one sentence for a sign-in that lacks scopes a use needs; ``title`` names the sign-in when given."""
    lead = f"{title} is missing" if title else "Missing"
    return f"{lead} permissions ({', '.join(missing)}) — connect again"


async def token_for(
    provider: str, *, user: Any = None, hub: bool = True, name: str | None = None, group: str = ""
) -> Optional[str]:
    """The bearer token for ``provider`` — ``credential_for`` unwrapped by
    ``token_from_credential`` (a dict credential yields its ``access_token``).

    ``name`` selects a non-default credential for the same provider (Slack's bot
    token beside the user's) and is passed straight through, so a caller never
    has to unwrap by hand. ``group`` selects a scope group's own token (Gmail beside Drive)."""
    from flow_sdk.core.oauth.provider_probe import token_from_credential  # noqa: PLC0415

    return token_from_credential(await credential_for(provider, user=user, hub=hub, name=name, group=group, fresh=True))

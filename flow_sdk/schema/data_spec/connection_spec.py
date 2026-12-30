"""Shared, transport-neutral connection contracts."""

from __future__ import annotations

from typing import ClassVar, Optional

from flow_sdk._compat import StrEnum
from flow_sdk.schema.data_spec.spec import DataSpec


class ConnectionStage(StrEnum):
    SERVICE = "service"
    CATALOG = "catalog"
    SECRETS = "secrets"
    CLOUD = "cloud"
    AUTHORIZATION = "authorization"
    CALLBACK = "callback"
    VERIFICATION = "verification"


class ConnectionTokenStatus(StrEnum):
    AVAILABLE = "available"
    NOT_CONNECTED = "not_connected"
    UNAVAILABLE = "unavailable"


class ConnectionKind(StrEnum):
    """What KIND of thing a connection is — the discriminator.

    Four genuinely different credential lifetimes, not four styles of one:
    an OAuth grant is refreshed against a provider, an API key is a value in
    this project's environment, the FlowPad account is this instance's own hub
    login, and a harness login is a vendor CLI's session that only that CLI can
    spend.
    """

    OAUTH = "oauth"
    API_KEY = "api_key"
    FLOWPAD = "flowpad"
    HARNESS = "harness"


#: The provider id of this instance's own hub-account row (kind ``FLOWPAD``).
#: Deliberately NOT ``"flowpad"``: that id belongs to the "FlowPad (OAuth)"
#: provider in the OAuth catalogue, and every lookup matches on provider id, so
#: two rows sharing it made the OAuth one unreachable by name.
FLOWPAD_ACCOUNT_PROVIDER = "flowpad_account"


class ConnectionState(StrEnum):
    """What we can say about it right now.

    ``UNKNOWN`` is a first-class answer rather than a hedge: a harness login's
    state lives on a ``Persist.FALSE`` field, so "nobody has asked" is the normal
    reading after any restart and must not be reported as "not connected".
    """

    CONNECTED = "connected"
    DISCONNECTED = "disconnected"
    NEEDS_REAUTH = "needs_reauth"
    UNKNOWN = "unknown"
    # A harness whose CLI is not on this machine. Reported, not hidden: a missing CLI is
    # the answer to "why does nothing fund this harness", and dropping the row hid it.
    NOT_INSTALLED = "not_installed"
    #: A sign-in is in flight (a device login, a hub login).
    SIGNING_IN = "signing_in"
    #: There is no login to have: a harness with no account of its own (it spends a key).
    N_A = "n_a"


class ConnectionSpec(DataSpec):
    """One connection, whatever kind it is — the whole vocabulary, in one shape.

    There used to be two lists calling themselves connections and they shared no
    rows: this type modelled OAuth providers only, while the Connections screen
    folded four separate fetches in the browser and never saw this type at all.
    Two definitions of "connected" is how they drifted.

    ``provider`` is the identifier WITHIN a kind — a provider name, a credential
    definition's name, ``flowpad_account``, or a worker type. It keeps its old name
    because the OAuth state machine addresses rows by it.

    Per-kind fields are defaulted rather than ``Optional`` and the class is
    registered, so both the authoring form and a growing payload stay legal.
    """

    spec_kind: ClassVar[str] = "connection"

    provider: str
    #: The provider's scope group this row is (Google's ``gmail``), each with its own token; "" for a provider
    #: of one group. A provider's default group is its FIRST row.
    group: str = ""
    display_name: str
    kind: ConnectionKind = ConnectionKind.OAUTH
    state: ConnectionState = ConnectionState.DISCONNECTED
    #: Kept alongside ``state``: the public SDK row and the CLI both read it, and
    #: it is the one field every kind can answer without qualification.
    connected: bool = False
    #: The sentence the resolver wrote. Rendered verbatim; never rewritten by a
    #: caller, because the backend is the only side that knows why.
    detail: str = ""
    identity: str = ""
    #: WHICH of the person's accounts at the provider this row is, when the provider names it: the key its
    #: token is found by (``identity`` is the same account as a person reads it). Empty: the only account.
    account_key: str = ""
    #: WHAT KIND of account this is, in the vendor's own words — "Max plan",
    #: "API key", "GitHub account". Empty when the provider does not say: a
    #: guess here would be a claim about someone's billing.
    account: str = ""
    #: HOW it signs in: ``oauth`` (approved in a browser), ``device`` (a vendor
    #: CLI's own login on this machine) or ``api_key`` (a stored key). Empty on an
    #: OAuth grant: whether it is a device grant is the provider catalogue's
    #: ``kind``, which this row does not carry.
    sign_in: str = ""
    icon: str = ""
    #: ``machine`` for sign-ins and harnesses; a credential row carries its own
    #: scope, ``user`` or ``project``.
    scope: str = "machine"
    credential_ref: str = ""
    scopes: tuple[str, ...] = ()
    #: What the provider GRANTED the held token (a person may untick a box on the consent screen).
    #: Empty: never recorded — a grant made before this was kept — so only ``scopes`` can be checked.
    granted_scopes: tuple[str, ...] = ()
    #: The environment variables an API-key credential is made of. Names only.
    env_vars: tuple[str, ...] = ()

    @property
    def held_scopes(self) -> tuple[str, ...]:
        """What the held grant covers: what the provider granted, else (a grant recorded before
        grants were kept) what the connect asked for."""
        return self.granted_scopes or self.scopes

    @classmethod
    def from_wire(cls, value: dict) -> "ConnectionSpec":
        """Build one from a catalogue payload, field by field.

        Never ``cls(**value)``. The CLI leases whatever backend happens to be
        running, so a new client meets an old server and an old client meets a
        new one — and a splat turns either mismatch into a ``TypeError`` raised
        out of the transport layer rather than a connection error the caller can
        report. Projecting means an unknown key is ignored and a missing one
        takes its default, which is what lets this shape grow at all.
        """

        def _tuple(raw) -> tuple[str, ...]:
            return tuple(str(x) for x in raw) if isinstance(raw, (list, tuple)) else ()

        def _member(enum_cls, raw, fallback):
            try:
                return enum_cls(str(raw))
            except ValueError:
                return fallback

        return cls(
            provider=str(value.get("provider") or ""),
            group=str(value.get("group") or ""),
            display_name=str(value.get("display_name") or ""),
            kind=_member(ConnectionKind, value.get("kind"), ConnectionKind.OAUTH),
            state=_member(ConnectionState, value.get("state"), ConnectionState.DISCONNECTED),
            connected=bool(value.get("connected")),
            detail=str(value.get("detail") or ""),
            identity=str(value.get("identity") or ""),
            account_key=str(value.get("account_key") or ""),
            account=str(value.get("account") or ""),
            sign_in=str(value.get("sign_in") or ""),
            icon=str(value.get("icon") or ""),
            scope=str(value.get("scope") or "machine"),
            credential_ref=str(value.get("credential_ref") or ""),
            scopes=_tuple(value.get("scopes")),
            granted_scopes=_tuple(value.get("granted_scopes")),
            env_vars=_tuple(value.get("env_vars")),
        )


class ConnectionTestResult(DataSpec):
    """Whether a connection answers, and as whom.

    These five were frozen ``@dataclass``es inside ``data_spec``, where the
    rule is that every value is a ``DataSpec``. They travel — a test result and
    an authorization both reach the API — so they were the rule's own package
    breaking it. ``frozen`` they already were; what they gain is
    ``extra="forbid"`` and a shape they can state.
    """

    ok: Optional[bool]
    identity: Optional[str] = None
    account_key: Optional[str] = None
    detail: Optional[str] = None
    code: Optional[str] = None

    def matches_account(self, row: ConnectionSpec) -> bool:
        """Prefer stable keys. Older catalogues and probes may supply only an address."""
        if self.account_key and row.account_key:
            return self.account_key == row.account_key
        return bool(row.identity and self.identity and row.identity.lower() == self.identity.lower())


class ConnectionResult(DataSpec):
    spec: ConnectionSpec
    test: ConnectionTestResult


class ConnectionTokenResult(DataSpec):
    status: ConnectionTokenStatus
    token: Optional[str] = None


class BrowserAuthorization(DataSpec):
    oauth_request_id: str
    provider: str
    url: str


class DeviceAuthorization(DataSpec):
    oauth_request_id: str
    provider: str
    verification_uri: str
    user_code: str


Authorization = BrowserAuthorization | DeviceAuthorization


class ConnectionConnectError(RuntimeError):
    """A stable, stage-labelled connection failure for every client surface."""

    def __init__(
        self,
        provider: str,
        stage: ConnectionStage,
        code: str,
        detail: Optional[str] = None,
    ) -> None:
        self.provider = provider
        self.stage = stage
        self.code = code
        self.detail = detail
        message = detail or code.replace("_", " ")
        super().__init__(f"{provider}: {message}")


class ConnectionCancelled(ConnectionConnectError):
    def __init__(self, provider: str, detail: Optional[str] = None) -> None:
        super().__init__(provider, ConnectionStage.CALLBACK, "cancelled", detail)

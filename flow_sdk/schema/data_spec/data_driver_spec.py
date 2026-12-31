"""Filesystem contracts independent of application entities."""

from __future__ import annotations

import json
from typing import Any, ClassVar, Optional

from pydantic import ConfigDict, Field, field_validator, model_validator

from flow_sdk._compat import StrEnum
from flow_sdk.schema.data_spec.dependency_spec import Dependencies
from flow_sdk.schema.data_spec.permission_spec import PermissionMappingSpec, validate_permission
from flow_sdk.schema.data_spec.setup_stage_spec import SetupStageSpec, unique_stages
from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.schema.data_spec.webhook_spec import DriverWebhookSpec

CURRENT_SCHEMA = 1


class ReflectMode(StrEnum):
    """How a source's payload becomes locally present.

    ``RECORD`` is the default and is NOT a filesystem mode — it is the existing
    ``ingest_items`` path every record source takes. It lives in this enum
    because the choice is genuinely one axis: a source lands its payload in
    the graph as a record, or on disk as an asset. Splitting it across two
    settings would let a source ask for both and get neither.
    """

    #: The graph. `ingest_items` → SourceItem. Today's behaviour for rss,
    #: hackernews, slack, agent, agentmail, cloud_email.
    RECORD = "record"
    #: The source's own directory is the walk root; nothing is duplicated.
    #: The mount-not-copy case.
    NONE = "none"
    #: Bytes duplicated into the project.
    COPY = "copy"
    #: Linked into the project instead of duplicated. NOTE: `gitignore_walk`
    #: never follows symlinked DIRECTORIES, so this cannot work for a
    #: folder-layout asset — only for a file-layout one.
    SYMLINK = "symlink"


class Runtime(StrEnum):
    """Who implements the source. There is one runtime: the folder's own ``source.py``, one
    ``flow_sdk.sources.Source`` subclass, loaded in process by the source registry."""

    SOURCE = "source"


class FieldType(StrEnum):
    """What a config field renders as. The ts mirror (``ts_sdk/src/entities/data-driver.ts``)
    compares against these values."""

    TEXT = "text"
    LINES = "lines"
    CSV = "csv"
    NUMBER = "number"
    PATH = "path"
    #: On/off; a source that never set it gets the config class's default.
    BOOL = "bool"


class DriverLimitsSpec(DataSpec):
    """A driver's own limits, declared in its ``data_driver.json``. Blank = the engine's default for its
    family (a message channel's read and send: 30s; any other family: none), and no cap on how many at once."""

    #: Seconds one read of the outside system may take before it is stopped (``read_stopped``).
    read_seconds: Optional[int] = Field(default=None, ge=1)
    #: Seconds one send may take before it is stopped; its outcome is then unknown.
    send_seconds: Optional[int] = Field(default=None, ge=1)
    #: How many reads of this driver run at once, across every source; a read past it waits (``queued``).
    concurrent_reads: Optional[int] = Field(default=None, ge=1)
    #: How many sends of this driver run at once, across every source.
    concurrent_sends: Optional[int] = Field(default=None, ge=1)


class ManifestError(ValueError):
    """A manifest folder that cannot be loaded. The message is shown to an author."""


class FieldHints(DataSpec):
    """How the form draws one config field: its widget, words and placement. The field's RULES —
    required, pattern, default, type — are the driver's Config (DataDriver.config_schema);
    extra="forbid" refuses a catalog that still states them here."""

    model_config = ConfigDict(frozen=True)

    #: The widget: lines / csv a list typed one per line or comma, path a folder picker.
    type: FieldType = FieldType.TEXT
    label: str = ""
    hint: str = ""
    placeholder: str = ""
    advanced: bool = False
    #: Marks the field that names the remote account. Descriptive only — ids are
    #: uuid4 and nothing dedupes on it, so a wrong one is a plain edit. Absent
    #: on every field means the source has no account to name, which is Slack's
    #: case: the workspace belongs to the connection, not to this form.
    account_key: bool = False
    #: Marks the field that says WHERE the source reads (a feed's URL): what "Change address" opens the form on
    #: when that address does not answer.
    address: bool = False
    #: The provider can enumerate this field's legal values, so the form offers a
    #: list instead of asking for an id nobody can produce from memory (a shared
    #: drive is `0AB1cdEfGhIjKlMnOpQ`). Deliberately a FLAG, not a `FieldType`:
    #: `type` already decides the widget's shape — `text` picks one, `lines` picks
    #: many — and a `select` member would fork that axis in two, leaving every
    #: call site that switches on `type` to answer "one or many?" a second way.
    choices: bool = False

    @model_validator(mode="after")
    def _choices_needs_a_pickable_type(self) -> "FieldHints":
        """A choosable field must be one `type` already knows how to render.

        The pairing IS the design: without it, `choices` on a `number` would reach the
        form as a picker with no widget to draw, which is the same shape of bug as a
        picker offering a reflect mode that cannot work.
        """
        if self.choices and self.type not in (FieldType.TEXT, FieldType.LINES):
            raise ValueError(
                f"choices is only legal on {FieldType.TEXT.value}/{FieldType.LINES.value} "
                f"fields — {self.type.value} has no picker shape"
            )
        return self


class AuthSpec(DataSpec):
    """How the source is credentialed. Exactly one shape.

    They are different resolvers, not a style choice (``flow_sdk/ingest/credentials.py``): a
    connector reaches the connection store and refreshes mid-sync, env names are read from the
    operator's environment, and secrets name the values a row supplies — each optionally kept as a
    machine secret. None of them ever carries a value.
    """

    model_config = ConfigDict(frozen=True)

    connector: str = ""
    #: The connector's scope group this source reads through (``drive`` for Google Drive): a group is
    #: connected separately and keeps its own token. "" — or the provider's default group — is the
    #: provider's own token, as before.
    group: str = ""
    scopes: list[str] = Field(default_factory=list)
    env: list[str] = Field(default_factory=list)
    #: ``{value key: machine secret name}`` — ``""`` when only the row supplies it.
    secrets: dict[str, str] = Field(default_factory=dict)
    #: A Credential NAME, declared in the owner's project or the user scope — its values come
    #: from that scope's ``.env.local`` or vault, exactly as a worker process reads them.
    credential: str = ""
    #: ``{value key: env var of that credential}`` — required with ``credential``.
    vars: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _one_shape(self) -> "AuthSpec":
        present = (
            ("connector", self.connector),
            ("env", self.env),
            ("secrets", self.secrets),
            ("credential", self.credential),
        )
        shapes = [name for name, value in present if value]
        if len(shapes) > 1:
            raise ValueError(f"auth declares {' and '.join(shapes)}; a source has one credential lifetime")
        if not shapes:
            raise ValueError("auth must declare one of connector, env, secrets or credential")
        if bool(self.credential) != bool(self.vars):
            raise ValueError("auth `credential` and `vars` go together: which credential, and which of its variables")
        return self


class DriverOfferSpec(DataSpec):
    """A choice of its own a driver offers: it opens the driver's form already set (``preset``) and asking only
    for ``fields``. One with a ``preset`` is a tile in the add picker (a multi-channel driver's channel); one with
    none is a way to connect the driver's own channel, drawn as a card where that is chosen."""

    #: Unique within the driver; the tile's key is ``<driver>:<key>``.
    key: str = Field(min_length=1)
    #: What the tile is called, and the name a new source starts with.
    title: str = Field(min_length=1)
    #: The channel it is: its glyph and badge are the driver's own for that channel.
    channel: str = ""
    description: str = ""
    #: Config values the choice fixes; the form does not show them.
    preset: dict[str, str] = Field(default_factory=dict)
    #: The config fields the form asks for, each required; the driver's other fields stay hidden.
    fields: list[str] = Field(default_factory=list)
    #: What a field's hint says in this choice, where the driver's own says more than applies to it.
    hints: dict[str, str] = Field(default_factory=dict)
    #: What a source made from this choice needs in place of the driver's entry of the same name: its own
    #: sign-in, apart from the one the project's other sources of this driver use.
    dependencies: Dependencies = Field(default_factory=dict)
    #: Offered among the message channels (an empty stream inbox, "Add a channel"), as ``featured`` is.
    featured: bool = False
    #: Where a person signs in to this channel, for one read through a browser: what "Sign in" opens there.
    sign_in_url: str = ""


def auth_of(dependencies: dict) -> Optional[AuthSpec]:
    """The ``auth`` a driver's runtime reads (``sign_in_auth``), as an :class:`AuthSpec`; ``None`` for none."""
    from flow_sdk.schema.data_spec.dependency_spec import sign_in_auth  # noqa: PLC0415

    raw = sign_in_auth(dependencies or {})
    return AuthSpec.model_validate(raw) if raw else None


class DataDriverSpec(DataSpec):
    """``data_driver.json`` — the shape, with every authoring rule as a validator."""

    main_file: ClassVar[str | None] = "data_driver.json"

    model_config = ConfigDict(populate_by_name=True)  # extra="forbid" is DataSpec's

    #: The registry key AND the folder name. One noun: `rss` resolves the folder's own source class.
    name: str
    #: Whose ontology this driver's kinds belong to; blank is ours. Declared here
    #: rather than inherited because ``DataDriverSpec`` is a plain ``DataSpec``,
    #: not an ``AssetDocumentSpec`` — see the re-basing follow-up.
    ns: str = ""
    title: str = ""
    description: str = ""
    #: The record kind a source row carries (``datasource.api.slack``); ``datasource.<name>`` when omitted.
    kind: str = ""
    #: A lucide glyph name for THIS source in the provider picker. Deliberately
    #: not `icon`: `APIEntity.icon` is a getter returning the TYPE's registry
    #: glyph, which every spec shares; a field by that name shadows the getter
    #: and throws on hydration.
    icon_name: str = ""
    #: Per-CHANNEL glyph names, for a spec that serves several channels through
    #: one transport (the agent spec reaches gmail AND slack). The stream inbox chip
    #: resolves `origin.kind` → the channel-named spec's `icon_name` first, then
    #: this map on the transport's spec — so a channel's icon stays an asset
    #: fact, never a frontend map.
    channel_icon_names: dict[str, str] = Field(default_factory=dict)
    #: Per-channel corner badge on that glyph, saying HOW the channel is reached (a browser).
    channel_badge_icon_names: dict[str, str] = Field(default_factory=dict)
    #: Wiki page explaining the setup step a provider cannot do for you. Only
    #: meaningful for a source whose class is `Verifiable`.
    setup_wiki: str = ""
    #: Manifest format version — the file says `schema`; the row says
    #: `manifest_schema` because the base Entity already owns `schema_version`.
    manifest_schema: int = Field(default=0, alias="schema", validate_default=True)
    #: Minimum host the source's code needs. Recorded, not yet enforced.
    requires: dict[str, str] = Field(default_factory=dict)
    #: What this driver needs to be allowed to do, by permission (``permission.google.drive.read``),
    #: and how each is granted. ``auth`` stays the wire truth; this is the vocabulary requirements,
    #: readiness and consent speak (``flow_sdk/permissions.py``).
    permissions: dict[str, PermissionMappingSpec] = Field(default_factory=dict)
    #: What this asset needs, in the one dependency shape (``dependency_spec``).
    dependencies: Dependencies = Field(default_factory=dict)
    #: Supported reflect modes, head first as the default. A list because the
    #: picker must not offer a mode that silently fails.
    reflect: list[str] = Field(default_factory=lambda: ["record"])
    #: The user-facing form. Replaces the frontend's hardcoded provider catalog.
    config: dict[str, FieldHints] = Field(default_factory=dict)
    #: Offered in the add-source picker. ``False`` keeps a provider loadable — its rows
    #: still poll, scripts still name it — without offering it to a person. A vendor
    #: reached through the cloud (AgentMail behind Agent Email) is unlisted.
    listed: bool = True
    #: A message channel: offered in an empty stream inbox and in its add dialog (a driver without it is not
    #: offered there), and drawn by default on an agent's channel line until it connects one. Any member of a
    #: group may declare it for the group. A calendar: the empty Calendar page offers to connect it.
    featured: bool = False
    #: The cloud creates the account for the owning agent: there is nothing to paste
    #: and no form, so the picker asks the cloud instead of saving a draft.
    provisioned: bool = False
    #: This driver takes provider pushes: which ``auth.vars`` key holds the machine's public webhook URL, and
    #: what a genuine delivery looks like. A cloud deployment gets a hub webhook for it (``webhook_spec.py``).
    webhook: Optional[DriverWebhookSpec] = None
    #: This driver reads a hub help desk: which config key names it. A cloud deployment asks the hub to
    #: give the agent's Identity its role on that desk (``Agent.hub_desks``).
    hub_desk: Optional[str] = None
    #: The wizards a source of this driver is set up with, in order (``setup_stage_spec.py``).
    setup_wizards: list[SetupStageSpec] = Field(default_factory=list)
    #: Drivers that are ONE choice to a person ("WhatsApp") and several ways to it (Flowpad's number, your
    #: own Meta app): the picker shows one tile for the group, and choosing it opens the group's setup
    #: phase, where each member is a card. ``group_order`` orders the cards (lowest first).
    group: str = ""
    group_order: int = 0
    #: The group tile's own glyph (a lucide / brand icon name). The tile is the CHOICE ("WhatsApp"), not any one
    #: way to it, so it does not borrow a member's icon -- Flow's card is Flowpad's logo, the tile is WhatsApp's.
    #: Any member may declare it; the first declared, in ``group_order``, wins.
    group_icon_name: str = ""
    #: The name a new source of this driver starts with ("Flow WhatsApp agent"): what it IS to the person, which
    #: the group ("WhatsApp") is not. Blank: the driver's title. Always editable.
    default_name: str = ""
    #: Channels of this driver that are choices of their own in the picker (``DriverOfferSpec``).
    offers: list[DriverOfferSpec] = Field(default_factory=list)
    #: How long one read or send may take and how many may run at once. The engine enforces them
    #: (``ingest/read_run.py``); a driver never holds its own deadline or slot pool.
    limits: DriverLimitsSpec = Field(default_factory=lambda: DriverLimitsSpec())

    @model_validator(mode="after")
    def _offers_name_real_fields(self) -> "DataDriverSpec":
        keys = [offer.key for offer in self.offers]
        if len(keys) != len(set(keys)):
            raise ValueError(f"offers must have unique keys, got {keys}")
        for offer in self.offers:
            if unknown := sorted({*offer.preset, *offer.fields, *offer.hints} - set(self.config)):
                raise ValueError(f"offer {offer.key!r} names config fields the driver does not declare: {unknown}")
            if unknown := sorted(set(offer.dependencies) - set(self.dependencies)):
                raise ValueError(f"offer {offer.key!r} replaces needs the driver does not declare: {unknown}")
        return self

    @field_validator("setup_wizards")
    @classmethod
    def _stages_unique(cls, value: list[SetupStageSpec]) -> list[SetupStageSpec]:
        return unique_stages(value)

    @model_validator(mode="after")
    def _webhook_url_is_a_var(self) -> "DataDriverSpec":
        if self.webhook is not None and (self.auth is None or self.webhook.url_var not in self.auth.vars):
            raise ValueError(
                f"webhook.url_var {self.webhook.url_var!r} must be a key of auth.vars: the URL is a credential variable"
            )
        return self

    @field_validator("name")
    @classmethod
    def _named(cls, value: str) -> str:
        value = str(value or "").strip()
        if not value:
            raise ValueError("manifest has no name")
        return value

    @field_validator("permissions")
    @classmethod
    def _named_permissions(cls, value: dict[str, PermissionMappingSpec]) -> dict[str, PermissionMappingSpec]:
        for name in value:
            validate_permission(name)
        return value

    @field_validator("manifest_schema")
    @classmethod
    def _current_schema(cls, value: int) -> int:
        if value != CURRENT_SCHEMA:
            raise ValueError(f"unsupported schema {value}; this build reads {CURRENT_SCHEMA}")
        return value

    @field_validator("reflect", mode="before")
    @classmethod
    def _reflect_modes(cls, raw: Any) -> list[str]:
        if raw in (None, (), []):
            return [ReflectMode.RECORD.value]
        modes = [str(m) for m in (raw if isinstance(raw, (list, tuple)) else [raw])]
        valid = {m.value for m in ReflectMode}
        for mode in modes:
            if mode not in valid:
                raise ValueError(f"unknown reflect mode {mode!r}; expected one of {sorted(valid)}")
        # A source lands its payload in the graph as a record OR on disk as an
        # asset. Offering both in one picker lets a user ask for both and get
        # neither, which is the split `ReflectMode` exists to prevent.
        if len(modes) > 1 and ReflectMode.RECORD.value in modes:
            raise ValueError("reflect cannot offer 'record' alongside filesystem modes")
        return modes

    @model_validator(mode="before")
    @classmethod
    def _no_written_auth(cls, data: Any) -> Any:
        """A driver declares what it needs in ``dependencies`` only: a file that still writes ``auth`` is refused,
        and the refusal names the ``dependencies`` to write instead."""
        if isinstance(data, dict) and data.get("auth"):
            from flow_sdk.dependencies.declared import dependencies_of_auth  # noqa: PLC0415

            instead = dependencies_of_auth(data["auth"], name=str(data.get("name") or "driver"))
            raise ValueError(
                "`auth` is no longer written: declare what the driver needs in `dependencies` (its first entry is "
                f'the one its sources sign in with), e.g. "dependencies": {json.dumps(instead)}'
            )
        return data

    @property
    def auth(self) -> Optional[AuthSpec]:
        """What the runtime reads its values with, computed from the first of ``dependencies``."""
        return auth_of(self.dependencies)

    @model_validator(mode="before")
    @classmethod
    def _title_defaults_to_name(cls, data: Any) -> Any:
        """A manifest that omits ``title`` is titled by its name.

        Filled BEFORE construction rather than assigned after it: a ``DataSpec`` is
        frozen, so an after-validator cannot write to the instance it was handed.
        """
        if isinstance(data, dict) and not data.get("title"):
            name = str(data.get("name") or "").strip()
            if name:
                return {**data, "title": name}
        return data

    def runtime_for_folder(self, files: set[str]) -> Runtime:
        """The runtime the folder's contents imply. Pure: no reads, no registry, no network.

        The retired authored runtimes are refused where the author can read why, rather than
        indexing a definition nothing can run.
        """
        retired = sorted(files & set(RETIRED_RUNTIME_FILES))
        if retired:
            raise ManifestError(f"{' and '.join(retired)} belong to a retired runtime — {RETIRED_RUNTIME_UPGRADE}")
        return Runtime.SOURCE


SOURCE_FILE = "source.py"
SCRIPT_FILE = "fetch.py"
AGENT_FILE = "FETCH.md"
#: The authored runtimes a folder may still carry. No migration converts one: it is code to port.
RETIRED_RUNTIME_FILES = (SCRIPT_FILE, AGENT_FILE)
RETIRED_RUNTIME_UPGRADE = (
    "upgrade: write source.py, one flow_sdk.sources.Source subclass whose provider is this manifest's name "
    "(docs/data-management/data-source-asset.md, 'Porting a retired runtime')"
)

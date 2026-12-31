"""DataDriver — a data source driver: the code and manifest that know how to talk to a system.

``agentic-assets/data_driver/<name>/`` holds ``data_driver.json`` (the ``DataDriverSpec``) and
``source.py`` (the one ``Source`` subclass). A ``DataSource`` is one configured instance of a driver,
its own asset. The split is the one the codebase already makes twice: ``GraphWorkflow`` is the
definition and ``GraphWorkflowRun`` the execution; a driver's file never churns, a source's row does.

One class for the indexed row and the loaded driver. The row (a ``data_driver.json`` the indexer
read) carries the manifest's fields; a LOADED driver also holds its class, manifest and folder —
``DataDriver.loaded(name)`` / ``await DataDriver.get(name)`` return it, and the run-time verbs
(``open``, ``traverse``, ``send``, ``verify``) come from ``DriverRuntime``::

    driver = await DataDriver.get("rss")
    source = driver.create_source({"feed_url": url}, name="news")  # unsaved
    await source.save()                                               # writes data_source.json
"""

from __future__ import annotations

from functools import cache, lru_cache
from pathlib import Path
from typing import ClassVar, Literal, Optional

from pydantic import PrivateAttr, computed_field

from flow_sdk.api.api_types.api_field import APIField, Persist, Sharing
from flow_sdk.assets.placement import AGENTIC_ASSETS_DIR
from flow_sdk.core import Entity
from flow_sdk.core import action as core_action
from flow_sdk.core.named_lookup import NameNotFound
from flow_sdk.ingest.driver_runtime import DRIVERS, DriverRuntime
from flow_sdk.schema.data_spec.contact_profile_spec import AddressKind
from flow_sdk.schema.data_spec.data_driver_spec import (
    CURRENT_SCHEMA,
    AuthSpec,
    DataDriverSpec,
    DriverLimitsSpec,
    DriverOfferSpec,
    FieldHints,
    Runtime,
    auth_of,
)
from flow_sdk.schema.data_spec.dependency_spec import DependencySpec
from flow_sdk.schema.data_spec.permission_spec import PermissionMappingSpec
from flow_sdk.schema.data_spec.setup_stage_spec import SetupStageSpec
from flow_sdk.schema.data_spec.webhook_spec import DriverWebhookSpec
from flow_sdk.schema.types import EntityType
from flow_sdk.sources.base import Source
from flow_sdk.sources.capabilities import EventCapabilitiesSpec
from flow_sdk.sources.config import SourceConfig


class DataDriverNotFound(NameNotFound):
    """No data driver answers that name; the message lists the ones that do."""

    message = "no data driver named {name!r}"

    def __init__(self, name: str, installed: "list[str] | tuple[str, ...]" = ()) -> None:
        super().__init__(name)
        if installed:
            self.args = (f"{self.args[0]} — installed: {', '.join(sorted(installed))}",)


class DataDriver(DriverRuntime, Entity):
    """The ROW; its shape on disk is ``DataDriverSpec`` (``TypeInfo.asset_spec``). The folder beside
    the manifest holds the source's own code (``source.py``), loaded by the source registry."""

    type: str = APIField(default=EntityType.DATA_DRIVER.value)

    # A folder-backed asset, so it OWNS its path — declaring `asset_ref` is what
    # enrolls the class in `Entity.asset_owner_classes()`, and therefore what
    # lets `get_by_asset_ref` resolve a folder to this row. PRIVATE: the path is
    # this machine's, and means nothing to a receiver.
    asset_ref: Optional[str] = APIField(None, sharing=Sharing.PRIVATE)

    # ── the header, held as entity fields ──
    title: str = APIField(default="")
    description: str = APIField(default="")
    kind: str = APIField(default="")
    ns: str = APIField(
        default="",
        description=(
            "Whose ontology this driver's kinds belong to. Blank is OURS — the "
            "flow namespace is the default and it is silent. An externally "
            "authored driver names itself here and every kind it mints is "
            "prefixed `--<ns>--`."
        ),
    )
    icon_name: str = APIField(default="")
    channel_icon_names: dict[str, str] = APIField(default_factory=dict)
    channel_badge_icon_names: dict[str, str] = APIField(default_factory=dict)
    setup_wiki: str = APIField(default="")
    manifest_schema: int = APIField(default=CURRENT_SCHEMA)
    requires: dict[str, str] = APIField(default_factory=dict)
    permissions: dict[str, PermissionMappingSpec] = APIField(default_factory=dict)
    #: What it needs, in the one dependency shape (``schema/data_spec/dependency_spec.py``).
    dependencies: dict[str, DependencySpec] = APIField(default_factory=dict)
    webhook: Optional[DriverWebhookSpec] = APIField(default=None)
    hub_desk: Optional[str] = APIField(default=None)
    setup_wizards: list[SetupStageSpec] = APIField(default_factory=list)
    group: str = APIField(default="")
    group_order: int = APIField(default=0)
    group_icon_name: str = APIField(default="")
    default_name: str = APIField(default="")
    offers: list[DriverOfferSpec] = APIField(default_factory=list)
    #: How long this driver's reads and sends may take and how many run at once, as its manifest declares
    #: them; ``applied_limits`` is what the engine runs them under.
    limits: DriverLimitsSpec = APIField(default_factory=DriverLimitsSpec)
    reflect: list[str] = APIField(default_factory=list)
    config: dict[str, FieldHints] = APIField(default_factory=dict)
    listed: bool = APIField(default=True)
    featured: bool = APIField(default=False)
    provisioned: bool = APIField(default=False)

    #: DERIVED from the folder by the extractor (``DataDriverSpec.runtime_for_folder``), never
    #: authored; mirrored to the shadow.
    runtime: str = APIField(default=Runtime.SOURCE.value, persist=Persist.TRUE)

    _api_visible: ClassVar[bool] = True

    # ── a LOADED driver (``for_class``); None / empty on a row read from the index ──
    _cls: Optional[type[Source]] = PrivateAttr(default=None)
    _manifest: Optional[DataDriverSpec] = PrivateAttr(default=None)
    _folder: Optional[Path] = PrivateAttr(default=None)
    _content_hash: str = PrivateAttr(default="")
    _shipped: bool = PrivateAttr(default=False)

    @property
    def auth(self) -> Optional[AuthSpec]:
        """What the runtime reads its values with, computed from the first of its ``dependencies``."""
        return auth_of(self.dependencies)

    def __setattr__(self, name: str, value) -> None:
        """A loaded driver's verb may be replaced on the one instance (a test double's ``send``, a
        stubbed ``credentials_for``); everything else is a model field."""
        if name in _VERBS:
            object.__setattr__(self, name, value)
            return
        super().__setattr__(name, value)

    @classmethod
    def for_class(
        cls,
        source_cls: type[Source],
        manifest: Optional[DataDriverSpec] = None,
        *,
        kind: str = "",
        folder: Optional[Path] = None,
        content_hash: str = "",
        shipped: bool = False,
        **fields,
    ) -> "DataDriver":
        """A driver for ``source_cls``: the loader builds one per folder, a test one per double. Not
        registered — ``DataDriver.register`` does that."""
        if "auth" in fields:
            raise TypeError("a driver declares `dependencies`, not `auth` (dependencies_of_auth converts one)")
        header = manifest.model_dump(exclude={"name"}, exclude_unset=True) if manifest is not None else {}
        header = {k: v for k, v in header.items() if k in cls.model_fields}
        kind = kind or (
            manifest.kind if manifest is not None and manifest.kind else f"datasource.{source_cls.provider}"
        )
        driver = cls(**{**header, **fields, "name": source_cls.provider, "kind": kind})
        driver._cls, driver._manifest, driver._folder = source_cls, manifest, folder
        driver._content_hash, driver._shipped = content_hash, shipped
        return driver

    @classmethod
    def loaded(cls, name: str) -> Optional["DataDriver"]:
        """The registered driver for ``name``, or None. An authored folder not loaded yet is a miss
        here; ``await DataDriver.get(name)`` loads it."""
        return DRIVERS.get_or_none(name or "")

    @classmethod
    def private_config_fields(cls, name: str) -> frozenset[str]:
        """The config fields the loaded driver ``name`` declares ``Sharing.PRIVATE`` — on a source's row,
        never in its file. A driver not loaded yet declares none here."""
        driver = cls.loaded(name)
        config_cls = driver.config_cls if driver is not None else None
        return config_cls.private_fields() if config_cls is not None else frozenset()

    @core_action.get(action_name="profile")
    async def profile_action(self):
        """GET /api/v1/graph/data_driver/{id}/profile — what this way of connecting looks like right now
        (``Source.profile()``: a card's name, avatar, detail, availability), for the group's setup phase.
        A driver that declares none answers ``{}``; one that cannot answer says why, never a 500."""
        from flow_sdk.responses.response import ApiSuccessResponse  # noqa: PLC0415

        driver = await DataDriver.get(self.name or "")
        profile = getattr(getattr(driver, "cls", None), "profile", None)
        if profile is None:
            return ApiSuccessResponse(data={})
        try:
            return ApiSuccessResponse(data=dict(await profile() or {}))
        except Exception as exc:  # noqa: BLE001 — a card that cannot load says so; the picker still works
            return ApiSuccessResponse(data={"available": False, "detail": f"unavailable: {exc}"})

    @core_action.get(action_name="recent")
    async def recent_action(cls, driver: str = "", hours: str = "24"):
        """GET /api/v1/graph/data_driver/recent?driver=slack&hours=24 — what happened lately on the driver named,
        read with this machine's own connection (``Source.recent(hours)``); the answer is content, never a token.
        Named, not addressed by id: the agent asking knows "slack", not a row id. 404 for a driver that declares
        none, 409 when it is not connected here, 502 when its service fails."""
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        found = await DataDriver.get(driver)
        recent = getattr(getattr(found, "cls", None), "recent", None)
        if recent is None:
            return ApiFailResponse(message=f"{driver} has no recent read", status_code=404)
        try:
            return ApiSuccessResponse(data=await recent(float(hours or 24)))
        except LookupError as e:
            return ApiFailResponse(message=str(e), status_code=409)
        except (RuntimeError, ValueError) as e:
            return ApiFailResponse(message=str(e), status_code=502)

    @classmethod
    async def get(cls, name: str) -> "DataDriver":
        """The driver for ``name``: registered, or an authored folder loaded now from its indexed row
        (again when its code changed since). ``DataDriverNotFound`` — naming what IS installed — when
        there is none: a script that names a driver means that one (``DataSource.get`` answers alike)."""
        driver = await cls.find(name)
        if driver is None:
            raise DataDriverNotFound(name, DRIVERS.kinds())
        return driver

    @classmethod
    async def find(cls, name: str) -> Optional["DataDriver"]:
        """``get``, but ``None`` for a name no driver answers — for callers that branch on absence."""
        from flow_sdk.ingest.driver_registry import resolve  # noqa: PLC0415

        return await resolve(name)

    async def on_installed(self) -> None:
        """Load it now. One that only lies in a project waits for its first use, since its code runs in Flowpad;
        pressing Install is that yes. Until it is loaded nothing knows it is a channel, so nobody is offered to add it."""
        from flow_sdk.ingest.driver_registry import a_person_asked  # noqa: PLC0415

        with a_person_asked():
            found = self.loaded(self.name) is None and await self.find(self.name) is not None
        if found:
            await self.notify_updated()

    @classmethod
    async def load_installed(cls) -> None:
        """Every driver a person installed here, loaded again after a restart."""
        from flow_sdk.app.actions.message_attachment_action import installed_entity  # noqa: PLC0415
        from flow_sdk.builtin.message_attachment import MessageAttachment  # noqa: PLC0415

        for row in await MessageAttachment.get_all({"asset_type": cls.get_type()}):
            if row.installed and (driver := await installed_entity(row)) is not None:
                await driver.on_installed()

    async def delete(self):
        """Removed with its folder, its code stops here too."""
        from flow_sdk.ingest.driver_registry import forget_removed  # noqa: PLC0415

        gone = await super().delete()
        forget_removed()
        return gone

    @classmethod
    def register(cls, driver: "DataDriver") -> "DataDriver":
        return DRIVERS.register(driver)

    @computed_field
    @property
    def family(self) -> Optional[str]:
        """``object`` / ``record`` / ``message`` / ``calendar`` — the base the driver's class extends (files, records,
        messages, calendar entries); None for a driver nothing has loaded. Computed at serialization for ``sends``'s reason."""
        driver = self._loaded()
        return driver.cls.family.value if driver is not None else None

    @computed_field
    @property
    def supports_projects(self) -> bool:
        """Whether a source of this driver may be saved in a project; a calendar is its person's alone unless
        its driver says otherwise (``EventChannel.supports_projects``)."""
        driver = self._loaded()
        return driver.cls.supports_projects if driver is not None else True

    @computed_field
    @property
    def own_events(self) -> bool:
        """Whether this calendar is the one Flowpad's own events live on: made here, and made by itself
        for each person (its class's ``capabilities.own_events``)."""
        events = self._events()
        return events is not None and events.own_events

    @computed_field
    @property
    def answers_entries(self) -> bool:
        """Whether an invitation on this calendar can be answered Yes / No / Maybe from here (its class's
        ``capabilities.answers``)."""
        events = self._events()
        return events is not None and events.answers

    def _events(self) -> Optional[EventCapabilitiesSpec]:
        """What this driver's calendar can do; None for a driver that is no calendar, or that nothing has loaded."""
        from flow_sdk.sources.families import EventChannel  # noqa: PLC0415

        driver = self._loaded()
        return driver.cls.capabilities if driver is not None and issubclass(driver.cls, EventChannel) else None

    @computed_field
    @property
    def holds_rows(self) -> bool:
        """Whether a source of this driver can be a DATA STORE -- hold a dataset's rows whole: its source is
        ``RowFiles`` and places a dataset's folder inside its own (``rows_within``), or keeps the rows in a
        folder on this machine (``rows_folder``). What a store picker offers, without naming a provider."""
        from flow_sdk.sources.protocols import RowFiles  # noqa: PLC0415

        driver = self._loaded()
        cls = driver.cls if driver is not None else None
        if cls is None:
            return False
        return callable(getattr(cls, "rows_folder", None)) or (
            callable(getattr(cls, "rows_within", None)) and issubclass(cls, RowFiles)
        )

    @computed_field
    @property
    def is_system_of_record(self) -> bool:
        """Whether a source of this driver is a SYSTEM OF RECORD: its records are a dataset's ``truth``
        fields (a record driver: a CRM); the rest of each row lives in the project's data store."""
        return self.family == "record"

    @computed_field
    @property
    def sends(self) -> bool:
        """Whether a source of this driver answers on its channel: a MessageSource that sends.

        Computed at serialization, not derived by the indexer like ``runtime``: the answer lives on
        the source CLASS, and importing source code from inside the indexer's per-record sync
        deadlocks on the import lock. By the time a row reaches the wire the shipped drivers are
        loaded, so this is a dict lookup. A driver nothing has registered answers False — the same
        answer the poller gives, which reports it as ``unknown_provider``.
        """
        driver = self._loaded()
        return bool(driver is not None and driver.can_send)

    @computed_field
    @property
    def starts_with(self) -> Literal["", "address", "email"]:
        """Who a source of this driver can write to first, opening a conversation: somebody by the ``address`` the
        channel knows them by; anybody with an ``email`` (a mailbox); ``""``: nobody."""
        from flow_sdk.sources.families import channel_class  # noqa: PLC0415

        driver = self._loaded()
        cls = channel_class(driver.cls) if driver is not None else None
        if cls is None or not cls.capabilities.send_new:
            return ""
        return "email" if cls.address_kind is AddressKind.EMAIL else "address"

    @computed_field
    @property
    def calls(self) -> Literal["", "webrtc", "clip", "dial"]:
        """How a person starts a call on a source of this driver (its class's ``capabilities.calls``): this browser's
        microphone, a recorded file, a number the agent calls; ``""``: it takes no calls."""
        from flow_sdk.sources.capabilities import Calls  # noqa: PLC0415
        from flow_sdk.sources.families import channel_class  # noqa: PLC0415

        driver = self._loaded()
        cls = channel_class(driver.cls) if driver is not None else None
        return cls.capabilities.calls.value if cls is not None and cls.capabilities.calls is not Calls.NONE else ""

    @computed_field
    @property
    def sign_in_title(self) -> str:
        """What a person calls the sign-in this driver reads through (its ``auth.connector``) — ``GitHub`` —
        or ``""`` when it needs none. Read off the provider registry, so no surface spells a provider name."""
        connector = self.auth.connector if self.auth is not None else ""
        if not connector:
            return ""
        from flow_sdk.builtin.credential_service import shipped_provider_title  # noqa: PLC0415

        return shipped_provider_title(connector) or connector.title()

    @computed_field
    @property
    def load_error(self) -> str:
        """Why this folder's source did not load (no ``source.py``, an import error, a name a
        shipped source owns), or ``""``."""
        from flow_sdk.ingest.driver_registry import load_error_for  # noqa: PLC0415

        return load_error_for(self.name or "")

    @computed_field
    @property
    def config_schema(self) -> dict:
        """The JSON Schema of this driver's ``Config`` — the form's rules (required, pattern, type);
        ``config`` holds only its hints. ``{}`` for a driver that declares none."""
        return _schema_of(self.config_cls) if self.config_cls is not None else {}

    @computed_field
    @property
    def applied_limits(self) -> DriverLimitsSpec:
        """The limits the engine runs this driver under: ``limits`` with its family's defaults filled
        (``ingest/read_run.effective_limits``) -- what a form shows as the channel's default."""
        from flow_sdk.ingest.read_run import effective_limits  # noqa: PLC0415

        driver = self._loaded()
        return effective_limits(self.limits, driver.cls if driver is not None else None)

    @property
    def config_cls(self) -> Optional[type[SourceConfig]]:
        """The loaded driver's ``Config``, or None (not loaded, or a test double with none)."""
        driver = self._loaded()
        return getattr(driver.cls, "Config", None) if driver is not None else None

    def create_config(self, **fields) -> SourceConfig:
        """This driver's config, typed and validated (``Config.validated``): a ``ValueError`` names the
        field at fault. Optional before ``create_source``, which also takes a plain dict."""
        if self.config_cls is None:
            raise TypeError(f"the {self.name} driver declares no Config")
        return self.config_cls.validated(fields)

    def coerce_config(self, config: dict) -> dict:
        """A config as a person typed it, shaped by the ``Config``: what validates replaces what was typed."""
        return {**config, **self.config_cls.draft(config)} if self.config_cls is not None else dict(config)

    def config_of(self, source) -> dict:
        """A stored source's config, read as well as it still validates."""
        raw = dict(getattr(source, "config", None) or {})
        return self.config_cls.best_match(raw) if self.config_cls is not None else raw

    @property
    def conversation_app(self) -> str:
        """The conversation app inside this driver's folder, which its conversations are shown through: its typeid here,
        or "". The app comes and goes with the channel, so nothing declares it."""
        driver = self._loaded()
        if driver is None or driver._folder is None:
            return ""
        apps = driver._folder / AGENTIC_ASSETS_DIR / "webapp"
        try:
            return _conversation_app_in(apps, apps.stat().st_mtime_ns)
        except (OSError, LookupError):  # no app in it
            return ""

    def _loaded(self) -> Optional["DataDriver"]:
        """This driver when it is the loaded one; for a row read from the index, the registered driver."""
        return self if self._cls is not None else DataDriver.loaded(self.name or "")


#: The run-time verbs a single driver instance may have replaced (a test's stub); computed once.
_VERBS = frozenset(name for name, value in vars(DriverRuntime).items() if callable(value) and not name.startswith("__"))


@lru_cache(maxsize=256)
def _conversation_app_in(apps: Path, _changed: int) -> str:
    """Read once per folder and change of it: a list request serializes every conversation. LookupError while an app in
    it has no manifest yet, which is not remembered: it may be written a moment after its folder."""
    from flow_sdk.assets import Asset  # noqa: PLC0415
    from flow_sdk.builtin.faas.webapp_spec import is_conversation_app  # noqa: PLC0415
    from flow_sdk.schema.data_spec.layout import load_json_dict  # noqa: PLC0415

    manifests = {folder: load_json_dict(folder / "webapp.json") for folder in sorted(apps.iterdir()) if folder.is_dir()}
    found = next((folder for folder, said in manifests.items() if is_conversation_app(said.get("kind"))), None)
    if found is not None:
        return str(Asset.from_path(found).typeid)
    if not all(manifests.values()):
        raise LookupError(apps)
    return ""


@cache
def _schema_of(config_cls: type[SourceConfig]) -> dict:
    """A ``Config``'s JSON Schema, built once per class — a list request serializes every driver row."""
    return config_cls.model_json_schema()

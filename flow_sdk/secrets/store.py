"""SecretStore — a place secret values live, the way a DataSource is a place records come from.

A store is a TYPE plus its CONFIG, and the config says WHERE: a store never infers a path or a
prefix from a scope or an environment. Every store is keyed by the environment variable name
(``ENV_VAR_NAME``); how it spells that key inside (a file line, a vault entry) is its own business,
so moving values between stores, or into a process, is a dict.

Types ship here (``env_file``, ``vault``, ``hub``) and in secret manager assets; each secret manager asset
(``flow_sdk.secrets.managers``) registers its own under its name. Another registers with
:func:`register_store`.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import TYPE_CHECKING, Any, ClassVar, Iterable, Mapping, Optional, Union

from pydantic import ConfigDict, Field, SecretStr

from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.secrets.errors import MissingSecrets, NoCurrentProject, UnknownSecretStore

if TYPE_CHECKING:
    from flow_sdk.connections import ConnectionRequirements
    from flow_sdk.schema.data_spec.permission_spec import PermissionMappingSpec
    from flow_sdk.schema.data_spec.project_manifest_spec import CloudLinkSpec
    from flow_sdk.schema.data_spec.secret_manager_spec import DiscoveryChoiceSpec, ManagerDiscoverySpec

logger = logging.getLogger(__name__)

_TYPES: dict[str, type["SecretStore"]] = {}


class SecretStoreRef(DataSpec):
    """A store as a value — what a consumer persists to find its store again. Never a value."""

    model_config = ConfigDict(frozen=True)
    spec_kind: ClassVar[str] = "secrets.store_ref"

    type: str
    config: dict[str, Any] = Field(default_factory=dict)
    #: The provider of the connection a store that acts as an account is bound to (``""``: none).
    #: Not config: the account comes from the connection, and a restart re-binds it from here.
    #: Omitted when empty, so an unbound store — every local store's ref, and every row saved
    #: before a store could act as an account — dumps byte-identical as ``{type, config}``.
    connection: str = Field(default="", exclude_if=lambda v: not v)

    @property
    def key(self) -> tuple[str, str]:
        """Equal for two refs that name the same place."""
        return (self.type, json.dumps(self.config, sort_keys=True))


def register_store(cls: type["SecretStore"]) -> type["SecretStore"]:
    """Make ``cls`` reachable as ``SecretStore.get(cls.type_name, config)``."""
    if not cls.type_name:
        raise ValueError(f"{cls.__name__} has no type_name")
    _TYPES[cls.type_name] = cls
    return cls


class SecretStore:
    """Load and save named values. Subclasses set ``type_name`` and ``config_spec``."""

    type_name: ClassVar[str] = ""
    config_spec: ClassVar[type[DataSpec]]
    #: ``{provider: scopes}`` a store that acts as an account needs; a local store declares none.
    connection_scopes: ClassVar[Mapping[str, tuple[str, ...]]] = {}
    #: The same need as a permission (``flow_sdk/permissions.py``): what the account must be allowed to do.
    permissions: ClassVar[Mapping[str, "PermissionMappingSpec"]] = {}

    def __init__(self, config: DataSpec, *, connection: str = "") -> None:
        self.config = config
        self._bind(connection)

    # ── the account a store acts as (`connections` → `set_connection`) ──────
    @property
    def connections(self) -> "ConnectionRequirements":
        """The providers this store acts as, and the scopes it needs from each — empty for a local store."""
        from flow_sdk.connections import ConnectionRequirements  # noqa: PLC0415

        return ConnectionRequirements(self.connection_scopes)

    async def set_connection(self, connection: Any) -> None:
        """Bind the account this store acts as (a ``Connection`` or its provider); ``None`` unbinds.
        Refuses a provider the store does not declare. The binding travels in :attr:`ref`."""
        self._bind(connection)

    def _bind(self, connection: Any) -> None:
        self.connection = self.connections.bind(connection, who=f"a {self.type_name} store")

    # ── lookup ──────────────────────────────────────────────────────────────
    @classmethod
    async def get(cls, type: Optional[str] = None, config: Union[Mapping[str, Any], DataSpec, None] = None) -> "SecretStore":
        """A store of ``type`` configured by ``config``; with no arguments, the default store:
        ``env_file`` on the current project's ``.env.local``. Raises :class:`NoCurrentProject`
        outside any project — there is no default file to guess."""
        if type is None:
            if config:
                raise TypeError("a store config needs a store type")
            return await _default_store()
        return cls.from_ref(SecretStoreRef(type=type, config=_as_dict(config)))

    @classmethod
    def from_ref(cls, ref: Union[SecretStoreRef, Mapping[str, Any]]) -> "SecretStore":
        """The store a persisted ref names. No I/O."""
        if not isinstance(ref, SecretStoreRef):
            ref = SecretStoreRef.model_validate(dict(ref))
        store_cls = _TYPES.get(ref.type)
        if store_cls is None:
            from flow_sdk.secrets.managers import load_managers  # noqa: PLC0415 — a manager's store registers on load

            load_managers()
            store_cls = _TYPES.get(ref.type)
        if store_cls is None:
            raise UnknownSecretStore(ref.type, sorted(_TYPES))
        return store_cls(store_cls.config_spec.model_validate(ref.config), connection=ref.connection)

    @property
    def ref(self) -> SecretStoreRef:
        return SecretStoreRef(
            type=self.type_name,
            config=self.config.model_dump(mode="json", exclude_defaults=True),
            connection=self.connection,
        )

    @property
    def where(self) -> str:
        """The place in words — a path, a prefix, a project — for a report. Never a value."""
        return json.dumps(self.ref.config, sort_keys=True)

    # ── the verbs ───────────────────────────────────────────────────────────
    async def load(self, names: Iterable[str]) -> dict[str, SecretStr]:
        """``{name: SecretStr}`` for the names the store holds; a missing name is absent."""
        raise NotImplementedError

    async def save(self, values: Mapping[str, Any], *, description: str = "") -> None:
        """Write ``{name: value}``. An empty value is skipped, never cleared."""
        raise NotImplementedError

    async def names(self) -> list[str]:
        """The names the store holds — never a value."""
        raise NotImplementedError

    async def forget(self, names: Iterable[str]) -> tuple[list[str], list[str]]:
        """Remove what the store owns: ``(deleted, kept)`` names."""
        raise NotImplementedError

    async def open_url(self) -> str:
        """Where a person opens this store in its own screen (an app link, a console page); "" when it has none."""
        return ""

    async def validate_keys(self, names: Iterable[str]) -> None:
        """Nothing when every name has a value; :class:`MissingSecrets` naming the rest."""
        wanted = list(dict.fromkeys(names))
        held = await self.load(wanted)
        missing = [name for name in wanted if name not in held]
        if missing:
            raise MissingSecrets(missing, store=self.type_name)

    # ── setting itself up (a secret manager's store answers these; others keep the defaults) ──
    @classmethod
    async def discover(cls, *, project_name: str, cloud: Optional["CloudLinkSpec"]) -> Optional["ManagerDiscoverySpec"]:
        """Check this machine (tool installed, signed in) and propose a vault for the Flowpad project
        ``project_name`` ("" for this instance's global vault), using its linked ``cloud`` project when it has
        one. None: this store cannot find out by itself, and the person fills in its config."""
        return None

    @classmethod
    async def prepare(cls, config: Mapping[str, Any]) -> None:
        """Make the place ``config`` names exist before a vault is saved on it (create a missing 1Password
        vault). Default: nothing to make."""
        return None

    @classmethod
    async def cloud_projects(cls) -> tuple[str, list["DiscoveryChoiceSpec"]]:
        """``(signed-in identity, projects)`` of the cloud this manager declares (``cloud_provider``)."""
        raise NotImplementedError(f"{cls.type_name} lists no cloud projects")

    @classmethod
    async def load_group(cls, requests: list[tuple["SecretStore", list[str]]]) -> list[dict[str, SecretStr]]:
        """Load several stores of this type. A type whose read is expensive reads once here."""
        return list(await asyncio.gather(*(store.load(names) for store, names in requests)))

    def __repr__(self) -> str:
        return f"<SecretStore {self.type_name} {self.ref.config}>"


async def load_all(requests: Iterable[tuple[SecretStore, Iterable[str]]]) -> list[dict[str, SecretStr]]:
    """Load many stores together, one :meth:`SecretStore.load_group` per type.

    For spawns, where a missing value must never take a process down: a store that fails
    contributes nothing, and only its type is logged.
    """
    requests = [(store, list(names)) for store, names in requests]
    by_type: dict[type[SecretStore], list[int]] = {}
    for index, (store, _) in enumerate(requests):
        by_type.setdefault(type(store), []).append(index)

    async def group(store_cls: type[SecretStore], indexes: list[int]) -> list[dict[str, SecretStr]]:
        try:
            return await store_cls.load_group([requests[i] for i in indexes])
        except Exception as e:  # noqa: BLE001
            logger.debug("[secrets] could not read a %s store: %s", store_cls.type_name, type(e).__name__)
            return [{} for _ in indexes]

    out: list[dict[str, SecretStr]] = [{} for _ in requests]
    groups = list(by_type.items())
    for (_, indexes), loaded in zip(groups, await asyncio.gather(*(group(c, i) for c, i in groups))):
        for index, values in zip(indexes, loaded):
            out[index] = values
    return out


def plain_values(values: Mapping[str, Any]) -> dict[str, str]:
    """``values`` as text a store writes: a ``SecretStr`` (what ``load`` returns) unwrapped, and an
    empty or ``None`` value dropped — ``save(await other.load(names))`` moves values, never masks."""
    out: dict[str, str] = {}
    for name, value in values.items():
        text = value.get_secret_value() if isinstance(value, SecretStr) else ("" if value is None else str(value))
        if text != "":
            out[name] = text
    return out


def _as_dict(config: Union[Mapping[str, Any], DataSpec, None]) -> dict[str, Any]:
    if config is None:
        return {}
    if isinstance(config, DataSpec):
        return config.model_dump(mode="json")
    return dict(config)


async def _default_store() -> SecretStore:
    from flow_sdk import context  # noqa: PLC0415
    from flow_sdk.builtin.credential_store import project_scope  # noqa: PLC0415

    project = await context.current_project()
    scope = project_scope(project) if project is not None else None
    if scope is None or scope.root is None or not scope.root.is_dir():
        raise NoCurrentProject(
            "no current project to take a default store from; run inside a project folder, or name one: "
            'SecretStore.get("env_file", {"env_file_path": ...})'
        )
    # The project's credential env store: its .env.local, then the env files it declares.
    return SecretStore.from_ref(scope.env_file_ref())


__all__ = ["SecretStore", "SecretStoreRef", "load_all", "plain_values", "register_store"]

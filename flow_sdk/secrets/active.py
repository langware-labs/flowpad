"""The active secret vault — the ONE a target (an entity, a project, this instance) reads a missing secret from.

    active = await active_vault_of(target)                      # None: no vault anywhere
    values = await read_from_vault(["STRIPE_API_KEY"], target)  # from that vault; never writes

The most specific scope wins (:class:`SecretScope`):

==========  ======================================================================================
``pick``    the person's own choice for this project on THIS computer (:func:`set_vault_pick`)
``entity``  the target's own ``secret_vault()`` — a project vault's name, or a vault of its own
``project`` its project's ``default_secret_vault``, else the first of ``secret_vaults`` by name
``global``  this instance's vault (``preferences.json``, :data:`PREF_GLOBAL_VAULT`)
==========  ======================================================================================

Which vault ONE variable is read from, most specific first (:func:`read_from_vault`):

1. the deployment's choice (:data:`VAULT_REFS_VAR`) — the vault the person picked for it at deploy time, placed on
   the machine with the deployment's values; it applies wherever that deployment runs;
2. the person's pick for the project on this computer (``pick`` above) — it has the final word over the project:
   with a pick, every variable the deployment does not point elsewhere is read from the picked vault;
3. the credential's own ``secret_ref`` (the project's pointer, ``{vault, key}``);
4. the active vault (the table above).

Only :func:`read_from_vault`, :func:`read_deployment_refs` and :func:`held_in_vault` (an open vault only) run a
manager's command line, and a caller asks for them by name: describing a vault never raises an unlock prompt.
"""

from __future__ import annotations

import logging
from enum import StrEnum
from pathlib import Path
from typing import Any, ClassVar, Iterable, Mapping, Optional

from pydantic import SecretStr, TypeAdapter, ValidationError

from flow_sdk.schema.data_spec.secret_vault_spec import SecretRefSpec, SecretVaultSpec, VaultAccess, VaultAccessSpec
from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.secrets.errors import MissingSecrets, SecretStoreError

logger = logging.getLogger(__name__)

#: This instance's vault, used where no project or entity names one: ``{manager, config}``.
PREF_GLOBAL_VAULT = "preferences.secrets.vault"
#: The person's pick per project, on this computer only: ``{<project id>: <vault name> | "global"}``.
PREF_VAULT_PICK = "preferences.secrets.vault_pick"
#: The pick that names this instance's vault rather than one of the project's.
PICK_GLOBAL = "global"
#: Which vault a deployment reads each variable from: ``{VAR: {vault, key}}`` — names only, never a value. A plain
#: value of the deployment's own store, which the hub places on its machine; nothing is written into the project.
VAULT_REFS_VAR = "FLOWPAD_VAULT_REFS"
#: Its value: each variable's :class:`SecretRefSpec`.
_VAULT_REFS = TypeAdapter(dict[str, SecretRefSpec])


class SecretScope(StrEnum):
    ENTITY = "entity"
    PROJECT = "project"
    GLOBAL = "global"


class ActiveVaultSpec(DataSpec):
    """One vault as a screen or an agent sees it: where it was declared and whether this computer can use it.
    Never a value."""

    spec_kind: ClassVar[str] = "secrets.active_vault"

    scope: SecretScope
    name: str
    vault: SecretVaultSpec
    #: The manager's title (``1Password``); its name when the manager is unknown here.
    manager_title: str = ""
    #: The manager's icon tag (``brands.1password``); "" when it has none or is unknown here.
    icon: str = ""
    #: The manager's command line when it is not on this computer (or the unknown manager's name), else "".
    missing_tool: str = ""
    #: This computer has what the manager needs (its command line). Signed in or not is ``access``.
    usable: bool = True
    #: Where in its manager it points (the manager's ``choice_field``: a 1Password vault, a cloud project); a project
    #: vault's name when the manager has no such field.
    place: str = ""
    #: Its sign-in is a cloud's, in a browser — not the manager's own app.
    in_browser: bool = False
    #: Seconds without use after which it locks by itself; 0: it does not.
    idle_seconds: int = 0
    #: Its access on this computer as last answered (``secrets.access``); None: nobody asked yet.
    access: Optional[VaultAccessSpec] = None
    #: A project vault: it is the project's default.
    is_default: bool = False
    #: The person chose it for this project on this computer — it wins over every other scope.
    picked: bool = False


class NoActiveVault(SecretStoreError, LookupError):
    """Nothing names a vault here: not the target, not its project, not this instance."""

    code = "no_vault"


class VaultSealed(SecretStoreError):
    """The vault's access is sealed on this machine: someone opens it (``flow secrets open``) before a read.
    Refused here, before the manager is asked — asked while sealed, a manager raises its own prompt."""

    code = "sealed"


class VaultUnread(StrEnum):
    """Why a variable the deployment points at a vault (:data:`VAULT_REFS_VAR`) is not read from it on this machine."""

    #: The project declares no vault by that name.
    UNKNOWN_VAULT = "unknown_vault"
    #: The vault is sealed on this machine (:class:`VaultSealed`): someone opens it here.
    SEALED = "sealed"
    #: The vault's manager is signed out here.
    SIGNED_OUT = "signed_out"
    #: The vault is read, and holds no value under the variable's key.
    NOT_FOUND = "not_found"
    #: The manager could not be read for another reason (not installed, access denied, failed).
    UNREADABLE = "unreadable"


def describe(scope: SecretScope, name: str, vault: SecretVaultSpec, *, is_default: bool = False) -> ActiveVaultSpec:
    """``vault`` as a screen or an agent sees it. Runs no manager: its access is the last answer."""
    from flow_sdk.secrets import access, managers  # noqa: PLC0415  (lazy: managers load assets)

    try:
        manager, missing = managers.get_manager(vault.manager), managers.tool_missing(vault)
    except managers.UnknownSecretManager:
        manager, missing = None, vault.manager
    chosen = vault.config.get(manager.choice_field) if manager and manager.choice_field else None
    last = access.last_access(vault)
    if missing:  # known without asking
        last = VaultAccessSpec(state=VaultAccess.NOT_INSTALLED)
    elif last is not None and last.state == VaultAccess.NOT_INSTALLED:  # installed since
        last = None
    return ActiveVaultSpec(
        scope=scope,
        name=name,
        vault=vault,
        manager_title=(manager.title if manager else "") or vault.manager,
        icon=manager.icon if manager else "",
        missing_tool=missing,
        usable=not missing,
        place=str(chosen or ("" if scope == SecretScope.GLOBAL else name)),
        in_browser=bool(access.cloud_of(vault)),
        idle_seconds=manager.idle_seconds if manager else 0,
        access=last,
        is_default=is_default,
    )


def global_vault() -> Optional[ActiveVaultSpec]:
    """This instance's vault, or None when it names none (or an unreadable one)."""
    from flow_sdk.preferences import read_instance_pref  # noqa: PLC0415

    raw = read_instance_pref(PREF_GLOBAL_VAULT, None)
    if not isinstance(raw, dict) or not raw.get("manager"):
        return None
    try:
        vault = SecretVaultSpec.model_validate({"manager": raw["manager"], "config": raw.get("config") or {}})
    except ValueError:
        return None
    return describe(SecretScope.GLOBAL, SecretScope.GLOBAL.value, vault)


def set_global_vault(vault: Optional[SecretVaultSpec]) -> None:
    """Name (or, with None, clear) this instance's vault. Raises ``UnknownSecretManager`` for a manager not installed here."""
    from flow_sdk.preferences import write_instance_pref  # noqa: PLC0415
    from flow_sdk.secrets import managers  # noqa: PLC0415

    if vault is not None:
        managers.get_manager(vault.manager)
    write_instance_pref(PREF_GLOBAL_VAULT, vault.model_dump(mode="json") if vault is not None else None)


def project_vaults(project: Any) -> list[ActiveVaultSpec]:
    """The project's vaults, its default first then by name — one manifest read. [] when it has none."""
    from flow_sdk.assets.project_manifest import read_secret_vault_setup  # noqa: PLC0415

    root = getattr(project, "fs_storage_mount_path", None) if project is not None else None
    vaults, named = read_secret_vault_setup(Path(root)) if root else ({}, "")
    default = named if named in vaults else min(vaults, default="")
    return [
        describe(SecretScope.PROJECT, name, vaults[name], is_default=name == default)
        for name in sorted(vaults, key=lambda n: (n != default, n))
    ]


def vault_pick(project_id: Any) -> str:
    """The person's pick for the project on this computer: a project vault's name, ``global``, or ""."""
    from flow_sdk.preferences import read_project_pick  # noqa: PLC0415

    return read_project_pick(PREF_VAULT_PICK, project_id)


def set_vault_pick(project_id: Any, name: str) -> None:
    """Pick the project's vault on this computer (a project vault's name or ``global``); "" clears the pick."""
    from flow_sdk.preferences import write_project_pick  # noqa: PLC0415

    write_project_pick(PREF_VAULT_PICK, project_id, name)


def _picked(rows: list[ActiveVaultSpec], pick: str) -> Optional[ActiveVaultSpec]:
    """The vault a pick names; None when it names nothing that is still there."""
    found = global_vault() if pick == PICK_GLOBAL else next((row for row in rows if pick and row.name == pick), None)
    return found.model_copy(update={"picked": True}) if found is not None else None


def active_among(
    rows: list[ActiveVaultSpec],
    chosen: Any = None,
    *,
    entity_name: str = "",
    pick: str = "",
) -> Optional[ActiveVaultSpec]:
    """The vault in use given a project's ``rows``, the person's ``pick`` and an entity's own choice (a row's
    name, a vault, or None). The pick wins: the person has the final word on their own computer."""
    picked = _picked(rows, pick)
    if picked is not None:
        return picked
    if isinstance(chosen, SecretVaultSpec):
        return describe(SecretScope.ENTITY, entity_name, chosen)
    own = next((row for row in rows if chosen and row.name == chosen), None)
    if own is not None:
        return own.model_copy(update={"scope": SecretScope.ENTITY})
    return next((row for row in rows if row.is_default), None) or global_vault()


async def active_vault_of(target: Any = None) -> Optional[ActiveVaultSpec]:
    """The vault ``target`` uses — an entity or a project; None is this instance's vault alone."""
    from flow_sdk.builtin.asset_publishing import owning_project  # noqa: PLC0415
    from flow_sdk.builtin.project import Project  # noqa: PLC0415

    if target is None:
        return global_vault()
    project = target if isinstance(target, Project) else await owning_project(target)
    own = getattr(target, "secret_vault", None)
    return active_among(
        project_vaults(project),
        own() if callable(own) else None,
        entity_name=str(getattr(target, "name", "") or ""),
        pick=vault_pick(getattr(project, "id", None)),
    )


async def read_from_vault(names: Iterable[str], target: Any = None) -> dict[str, SecretStr]:
    """Every one of ``names`` from the vault it is read from (the order in this module's docstring). Never writes.
    Raises :class:`NoActiveVault`, ``MissingSecrets`` (a vault lacks some) or the store's own error (not installed,
    sealed, denied).

    Call it in the process that holds the manager's access — an instance's backend: a manager that grants its
    command line a sign-in per process session (1Password) asks again in every other one."""
    wanted = list(dict.fromkeys(names))
    refs = await _vault_of_each(wanted, target)
    if nowhere := [name for name in wanted if name not in refs]:
        raise NoActiveVault(
            f"{', '.join(nowhere)} not in the environment, and no secret vault is set here or on this instance"
        )
    found: dict[str, SecretStr] = {}
    for vault, keys in _by_vault(refs):
        held = await _load(vault, list(keys.values()))
        found.update({name: held[key] for name, key in keys.items() if key in held})
        if missing := [name for name in keys if name not in found]:
            raise MissingSecrets(missing, store=f"{vault.name} vault")
    return found


async def held_in_vault(
    names: Iterable[str], target: Any = None, *, declared: Optional[Mapping[str, Any]] = None
) -> dict[str, tuple[str, SecretStr]]:
    """``{NAME: (vault's name, value)}`` for those of ``names`` held by the vault :func:`read_from_vault` would read
    them from — to compare with a value kept elsewhere. Asks only a vault that is OPEN here, so it never raises an
    unlock prompt, and never raises: a check must not fail the read it is made for."""
    from flow_sdk.secrets.access import access_of, read  # noqa: PLC0415

    out: dict[str, tuple[str, SecretStr]] = {}
    for vault, keys in _by_vault(await _vault_of_each(list(names), target, declared=declared)):
        try:
            if (await access_of(vault.vault)).state == VaultAccess.OPEN:
                held = await read(vault.vault, list(keys.values()))
                out.update({name: (vault.name, held[key]) for name, key in keys.items() if key in held})
        except Exception as e:  # noqa: BLE001
            logger.debug("[secrets] vault %s not compared: %s", vault.name, type(e).__name__)
    return out


async def read_deployment_refs(
    project: Any, names: Iterable[str], *, placement: Any = None, declared: Optional[Mapping[str, Any]] = None
) -> dict[str, SecretStr]:
    """Of ``names``, those the deployment at ``placement`` (default: this computer's) points at a vault
    (:data:`VAULT_REFS_VAR`), read from it — what a deployed agent's own process environment gets for them. Never
    raises: a vault that cannot be read here (sealed, signed out, lacking a key) is logged by name and reason and
    left out, as a store that fails is on a spawn (``credential_resolver.resolve_project_secrets``)."""
    refs = await _deployment_refs(list(names), project, placement=placement, declared=declared)
    return (await _read_refs(refs))[0]


async def read_referenced(project: Any, names: Iterable[str]) -> dict[str, SecretStr]:
    """Of ``names``, those pointed at one of ``project``'s vaults (the deployment's choice, else the credential's
    ``secret_ref``), read from it. Never raises: a vault that cannot be read here yields nothing for its names."""
    refs = await _referenced(list(dict.fromkeys(names)), project)
    return (await _read_refs(refs))[0] if refs else {}


async def referenced_vault_access(project: Any, names: Iterable[str]) -> tuple[set[str], set[str]]:
    """``(available, sealed)`` among ``names`` pointed at a vault, WITHOUT reading a value: available when its
    vault is open on this computer, sealed when it is sealed or its tool is missing. Each vault is asked once."""
    import asyncio  # noqa: PLC0415

    from flow_sdk.secrets.access import access_of  # noqa: PLC0415

    groups = _by_vault(await _referenced(list(dict.fromkeys(names)), project))
    states = await asyncio.gather(*(access_of(vault.vault) for vault, _ in groups), return_exceptions=True)
    available: set[str] = set()
    sealed: set[str] = set()
    for (_vault, keys), access in zip(groups, states):
        if isinstance(access, BaseException):
            continue
        blocked = access.state in (VaultAccess.SEALED, VaultAccess.NOT_INSTALLED)
        (sealed if blocked else available).update(keys)
    return available, sealed


async def vault_problems(project: Any, *, placement: Any = None) -> dict[str, VaultUnread]:
    """``{VAR: why}`` for every variable the deployment at ``placement`` (default: this computer's) points at a vault
    (:data:`VAULT_REFS_VAR`) that this machine cannot read it from — what its health check reports, names and reasons
    only. Nothing to ask when the deployment points nothing at a vault; a sealed vault is not asked (it would prompt)."""
    refs = await _deployment_ref_specs(project, placement=placement)
    if not refs:
        return {}
    vaults = {v.name: v for v in project_vaults(project)}
    unknown = {name: VaultUnread.UNKNOWN_VAULT for name, ref in refs.items() if ref.vault not in vaults}
    known = {name: (vaults[ref.vault], ref.key) for name, ref in refs.items() if ref.vault in vaults}
    return unknown | (await _read_refs(known))[1]


async def _read_refs(
    refs: Mapping[str, tuple[ActiveVaultSpec, str]],
) -> tuple[dict[str, SecretStr], dict[str, VaultUnread]]:
    """``refs`` read from their vaults: the values held, and why each of the rest was not read (logged by name)."""
    out: dict[str, SecretStr] = {}
    unread: dict[str, VaultUnread] = {}
    for vault, keys in _by_vault(refs):
        try:
            held = await _load(vault, list(keys.values()))
        except Exception as e:  # noqa: BLE001 -- a value missing from a spawn is told, never raised
            why = _unread_reason(e)
            logger.warning(
                "[secrets] %s not read from vault %s: %s (%s)", ", ".join(keys), vault.name, why, type(e).__name__
            )
            unread.update(dict.fromkeys(keys, why))
            continue
        out.update({name: held[key] for name, key in keys.items() if key in held})
        if missing := [name for name in keys if name not in out]:
            logger.warning(
                "[secrets] vault %s holds no value for %s: %s", vault.name, ", ".join(missing), VaultUnread.NOT_FOUND
            )
            unread.update(dict.fromkeys(missing, VaultUnread.NOT_FOUND))
    return out, unread


def _unread_reason(e: Exception) -> VaultUnread:
    from flow_sdk.secrets.errors import StoreNeedsConnection  # noqa: PLC0415

    if isinstance(e, VaultSealed):
        return VaultUnread.SEALED
    if isinstance(e, StoreNeedsConnection):
        return VaultUnread.SIGNED_OUT
    return VaultUnread.UNREADABLE


def parse_vault_refs(raw: str) -> dict[str, SecretRefSpec]:
    """A :data:`VAULT_REFS_VAR` value as ``{VAR: SecretRefSpec}``. A malformed one is ignored with a warning: it is a
    plain value on a machine, and a bad one must never stop a read or a spawn."""
    try:
        return _VAULT_REFS.validate_json(raw or "{}")
    except ValidationError as e:
        logger.warning("[secrets] %s is not {VAR: {vault, key}}, ignored: %d error(s)", VAULT_REFS_VAR, e.error_count())
        return {}


def dump_vault_refs(refs: Mapping[str, SecretRefSpec]) -> str:
    """``refs`` as the :data:`VAULT_REFS_VAR` value :func:`parse_vault_refs` reads."""
    return _VAULT_REFS.dump_json(dict(sorted(refs.items()))).decode()


async def refuse_sealed(vault: SecretVaultSpec, label: str) -> None:
    """:class:`VaultSealed` when ``vault`` (``label`` in the message) is sealed on this computer — said before its
    manager is asked: asked then, it prompts. The session that wanted the value now waits for the vault."""
    from flow_sdk.secrets.access import access_of, refused  # noqa: PLC0415

    if (await access_of(vault)).state == VaultAccess.SEALED:
        refused(vault)
        raise VaultSealed(f"vault {label} is locked on this computer")


async def read_open(vault: SecretVaultSpec, label: str, keys: list[str]) -> dict[str, SecretStr]:
    """``keys`` from ``vault`` — refused before the manager is asked when it is sealed (:func:`refuse_sealed`)."""
    from flow_sdk.secrets.access import read  # noqa: PLC0415

    await refuse_sealed(vault, label)
    return await read(vault, keys)


async def _load(vault: ActiveVaultSpec, keys: list[str]) -> dict[str, SecretStr]:
    return await read_open(vault.vault, f"{vault.name} ({vault.manager_title})", keys)


def _by_vault(refs: Mapping[str, tuple[ActiveVaultSpec, str]]) -> list[tuple[ActiveVaultSpec, dict[str, str]]]:
    """``refs`` grouped per vault — ``(vault, {NAME: key})`` — so each vault is asked once."""
    groups: dict[str, tuple[ActiveVaultSpec, dict[str, str]]] = {}
    for name, (vault, key) in refs.items():
        groups.setdefault(vault.name, (vault, {}))[1][name] = key
    return list(groups.values())


async def _vault_of_each(
    names: list[str], target: Any, *, declared: Optional[Mapping[str, Any]] = None
) -> dict[str, tuple[ActiveVaultSpec, str]]:
    """``{NAME: (vault, key)}`` in the order this module's docstring gives; a name with no vault at all is left out."""
    refs = await _referenced(names, target, declared=declared)
    if (rest := [name for name in names if name not in refs]) and (active := await active_vault_of(target)) is not None:
        refs |= {name: (active, name) for name in rest}
    return refs


async def _referenced(
    names: list[str], target: Any, *, declared: Optional[Mapping[str, Any]] = None
) -> dict[str, tuple[ActiveVaultSpec, str]]:
    """``{NAME: (vault, key)}`` for each of ``names`` pointed at one of the project's vaults: by the deployment
    (:data:`VAULT_REFS_VAR`), else — unless the person picked a vault for the project here — by its credential's
    ``secret_ref``. A name with neither, or pointing at a vault the project does not declare, is left out."""
    from flow_sdk.builtin.credential_resolver import declared_vars  # noqa: PLC0415

    if getattr(target, "fs_storage_mount_path", None) is None:
        return {}
    declared = await declared_vars(target) if declared is None else declared
    out: dict[str, tuple[ActiveVaultSpec, str]] = {}
    rows = project_vaults(target)
    if _picked(rows, vault_pick(getattr(target, "id", None))) is None:
        vaults = {v.name: v for v in rows}
        for name in names:
            ref = getattr(((declared[name].spec.vars or {}) if name in declared else {}).get(name), "secret_ref", None)
            if ref is not None and ref.vault in vaults:
                out[name] = (vaults[ref.vault], ref.key)
    return out | await _deployment_refs(names, target, declared=declared)


async def _deployment_refs(
    names: list[str], project: Any, *, placement: Any = None, declared: Optional[Mapping[str, Any]] = None
) -> dict[str, tuple[ActiveVaultSpec, str]]:
    """``{NAME: (vault, key)}`` for each of ``names`` the deployment's :data:`VAULT_REFS_VAR` points at one of the
    project's vaults; one pointing at a vault the project does not declare is left out, with a warning."""
    refs = {
        name: ref
        for name, ref in (await _deployment_ref_specs(project, placement=placement, declared=declared)).items()
        if name in names
    }
    if not refs:
        return {}
    vaults = {v.name: v for v in project_vaults(project)}
    if unknown := sorted(name for name, ref in refs.items() if ref.vault not in vaults):
        logger.warning("[secrets] %s point at a vault the project does not declare: ignored", ", ".join(unknown))
    return {name: (vaults[ref.vault], ref.key) for name, ref in refs.items() if ref.vault in vaults}


async def _deployment_ref_specs(
    project: Any, *, placement: Any = None, declared: Optional[Mapping[str, Any]] = None
) -> dict[str, SecretRefSpec]:
    """The deployment's :data:`VAULT_REFS_VAR` as placed for ``project`` at ``placement``; none when it has none."""
    from flow_sdk.builtin.credential_resolver import resolve_project_secrets  # noqa: PLC0415

    if getattr(project, "fs_storage_mount_path", None) is None or (
        declared is not None and VAULT_REFS_VAR not in declared
    ):
        return {}
    placed = (
        await resolve_project_secrets(project, only=[VAULT_REFS_VAR], declared=declared, placement=placement)
    ).get(VAULT_REFS_VAR)
    return parse_vault_refs(placed.get_secret_value()) if placed else {}


__all__ = [
    "PICK_GLOBAL",
    "PREF_GLOBAL_VAULT",
    "PREF_VAULT_PICK",
    "ActiveVaultSpec",
    "NoActiveVault",
    "SecretScope",
    "VAULT_REFS_VAR",
    "VaultSealed",
    "VaultUnread",
    "active_among",
    "active_vault_of",
    "describe",
    "dump_vault_refs",
    "global_vault",
    "held_in_vault",
    "parse_vault_refs",
    "project_vaults",
    "read_deployment_refs",
    "read_referenced",
    "referenced_vault_access",
    "read_from_vault",
    "set_global_vault",
    "set_vault_pick",
    "vault_pick",
    "vault_problems",
]

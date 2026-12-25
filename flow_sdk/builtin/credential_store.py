"""Where a credential's values are read and written.

A credential lives in a scope (``user`` or ``project``) and names variables; a Deployment says where
their values live (``DeploymentSecretsSpec``: a store, per-variable exceptions). A :class:`Placement`
is that binding plus the deployment's ``environment``, and :func:`secret_store_ref` is the ONE place a
scope, a variable and a placement become a store config. A local store type with no config is
completed per scope:

    env_file → <scope root>/.env.local (development) or .env.<env>.local; read after it, in development: a
               project's declared env files (``project_manifest.json`` ``env_files``), a named instance's ~/.env.local
    vault    → prefix credential.[<env>.]user. / credential.[<env>.]project.<pid>.

The scope root is the asset scope root Flowpad already has
(``asset_placement.root_for_scope``): the project's mount, or the user's asset root — the home
folder, and a named instance's own: a key stored for a test never replaces the person's.
Everything past the config is the store's own verbs (``flow_sdk.secrets``).
Values only flow out through :func:`read_values`, which the injection resolver
uses.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Iterable, Optional

from pydantic import SecretStr

from flow_sdk.core.project_status import changes_status
from flow_sdk.schema.data_spec.credential_contract import (
    DEFAULT_ENVIRONMENT,
    ENV_LOCAL_FILENAME,
    SCOPE_PROJECT,
    SCOPE_SYSTEM,
    SCOPE_USER,
    vault_name,
)
from flow_sdk.schema.data_spec.credential_status_spec import StoreForgottenSpec
from flow_sdk.schema.data_spec.deployment_secrets_spec import DeploymentSecretsSpec
from flow_sdk.secrets import SecretStore, SecretStoreRef, load_all
from flow_sdk.secrets.errors import SecretStoreError

if TYPE_CHECKING:
    from flow_sdk.builtin.credential import Credential
    from flow_sdk.builtin.deployment import Deployment
    from flow_sdk.builtin.project import Project
    from flow_sdk.schema.data_spec.secret_vault_spec import SecretVaultSpec

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CredentialScope:
    """One place credentials are declared: the user, or one project."""

    scope: str
    project_id: Optional[str]
    root: Optional[Path]
    #: Read after the written env file in development, never written, and declared by no project.
    read_only: tuple[Path, ...] = ()

    @property
    def key(self) -> tuple[str, Optional[str]]:
        return (self.scope, self.project_id)

    @cached_property
    def declared_env_files(self) -> tuple[tuple[Path, str], ...]:
        """``(path, declared)`` for the extra env files a project lists in its manifest (``env_files``).
        Read once per scope object, on first use — most callers (a vault, a write, a named
        environment) never need it. A path a symlink takes out of the project is skipped."""
        if self.scope != SCOPE_PROJECT or self.root is None:
            return ()
        from flow_sdk.assets.project_manifest import read_env_files  # noqa: PLC0415
        from flow_sdk.fs_store.origin.fs_origin import safe_join  # noqa: PLC0415

        joined = ((safe_join(self.root, rel), rel) for rel in read_env_files(self.root))
        return tuple((path, rel) for path, rel in joined if path is not None)

    def env_files(self, environment: str = DEFAULT_ENVIRONMENT) -> list[tuple[Optional[Path], Optional[str]]]:
        """``(path, declared)`` for every env file ``environment`` reads here, the written one first
        (``declared`` None), a ``read_only`` one last (``declared`` empty). All but the first are this
        computer's development files only: a named environment's values must never fall back to a
        developer's local ones."""
        from flow_sdk.builtin.env_local_store import env_local_path  # noqa: PLC0415

        files: list[tuple[Optional[Path], Optional[str]]] = [(env_local_path(self.root, environment), None)]
        if environment == DEFAULT_ENVIRONMENT:
            files += [*self.declared_env_files, *((path, "") for path in self.read_only)]
        return files

    def env_file_ref(self, environment: str = DEFAULT_ENVIRONMENT) -> SecretStoreRef:
        """The ``env_file`` store for ``environment`` here: the written file, then the declared extras."""
        main, *extras = (str(path) if path else "" for path, _ in self.env_files(environment))
        config: dict = {"env_file_path": main}
        if extras:
            config["fallback_paths"] = extras
        return SecretStoreRef(type="env_file", config=config)


def user_scope() -> CredentialScope:
    from flow_sdk.assets.placement import AssetClass, Scope  # noqa: PLC0415
    from flow_sdk.builtin.asset_placement import root_for_scope  # noqa: PLC0415
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    root = root_for_scope(Scope.USER, asset_class=AssetClass.REPO)
    settings = get_instance_settings()
    if settings.user_asset_root == settings.user_home:
        return CredentialScope(SCOPE_USER, None, root)
    root.mkdir(parents=True, exist_ok=True)  # a named instance's own: a scope with no folder refuses every save
    return CredentialScope(SCOPE_USER, None, root, read_only=(settings.user_home / ENV_LOCAL_FILENAME,))


def project_scope(project: "Project") -> CredentialScope:
    from flow_sdk.assets.placement import Scope  # noqa: PLC0415
    from flow_sdk.builtin.asset_placement import root_for_scope  # noqa: PLC0415

    mount = getattr(project, "fs_storage_mount_path", None)
    return CredentialScope(SCOPE_PROJECT, str(project.id), root_for_scope(Scope.PROJECT, project_mount=mount))


def spec_scope_name(spec: "Credential") -> Optional[str]:
    """``user`` / ``project`` / ``system`` for a spec row, or None if unplaced."""
    scope = getattr(spec, "scope", None)
    return scope if scope in (SCOPE_USER, SCOPE_PROJECT, SCOPE_SYSTEM) else None


async def scope_of(spec: "Credential") -> tuple[Optional[CredentialScope], Optional["Project"]]:
    """The scope a spec row declares for, and its project when project-scoped.

    ``(None, None)`` for templates and rows whose project is gone.
    """
    name = spec_scope_name(spec)
    if name == SCOPE_USER:
        return user_scope(), None
    if name == SCOPE_PROJECT and spec.project_id:
        from flow_sdk.builtin.project import Project  # noqa: PLC0415

        project = await Project.get_by_id(str(spec.project_id))
        if project is not None:
            return project_scope(project), project
    return None, None


@dataclass(frozen=True)
class Placement:
    """Where credential values are read and written: a deployment's binding and its environment."""

    secrets: DeploymentSecretsSpec
    environment: str = DEFAULT_ENVIRONMENT
    deployment_id: str = ""

    @classmethod
    async def of(cls, deployment: Optional["Deployment"] = None) -> "Placement":
        """``deployment``'s placement; ``None`` is this computer's. This computer's environment is the
        instance default however its row was loaded: the stored one is whatever it was when the row was
        first saved (a cloud box's template still says ``development``)."""
        from flow_sdk.builtin.deployment import Deployment  # noqa: PLC0415
        from flow_sdk.instance_settings.environment import get_default_environment  # noqa: PLC0415

        if deployment is None or _runs_on_this_machine(deployment):
            # A cloud machine's OWN placement reads where the hub placed its values: this machine's
            # store (``credential_service.place_values``), never the write-only hub store a desktop
            # binds that same row to -- seen: an invite box's agent got none of its approved Env.
            deployment = await Deployment.this_computer()
        environment = get_default_environment() if deployment.is_this_computer else deployment.environment
        return cls(await deployment.secrets_binding(), environment or DEFAULT_ENVIRONMENT, str(deployment.id))

    def required(self, spec: "Credential") -> list[str]:
        """``spec``'s variables that must have a value here: its own required ones, plus what this
        deployment additionally requires."""
        extra = set(self.secrets.require)
        return [name for name, var in (spec.vars or {}).items() if var.is_must or name in extra]


def _runs_on_this_machine(deployment: "Deployment") -> bool:
    """Whether ``deployment`` is placed on THIS machine: a cloud box running its own deployment.
    A desktop has no assigned node, so a cloud deployment it looks at never matches."""
    from flow_sdk.builtin.faas.compute_node import ComputeNode  # noqa: PLC0415
    from flow_sdk.instance_settings.runtime import get_assigned_compute_node  # noqa: PLC0415

    if deployment.is_this_computer:
        return False
    # This machine by either name: its own local node (a project deployed here, provider ``local``) or the
    # node the hub assigned it (a cloud box's own placement). Such a row's stored environment is the
    # template's (``development``); the values were placed in this machine's default environment.
    mine = {ComputeNode._local_id(), (get_assigned_compute_node() or "").removeprefix("compute_node-")} - {""}
    return (deployment.compute_node_id or "") in mine


def secret_store_ref(spec: "Credential", scope: CredentialScope, env_var: str, placement: Placement) -> SecretStoreRef:
    """The store ``placement`` keeps ``spec``'s ``env_var`` in, for ``scope``. No I/O."""
    environment = placement.environment
    if spec.lm_provider:
        # The funding resolver reads one entry per provider, whatever a deployment says.
        entry = vault_name(
            scope=scope.scope, project_id=scope.project_id, env_var=env_var,
            lm_provider=spec.lm_provider, environment=environment,
        )
        return SecretStoreRef(type="vault", config={"entries": {env_var: entry}})
    ref = placement.secrets.store_of(env_var)
    if ref.config:
        return ref
    if ref.type == "vault":
        prefix = vault_name(scope=scope.scope, project_id=scope.project_id, env_var="", environment=environment)
        return SecretStoreRef(type="vault", config={"prefix": prefix})
    if ref.type == "env_file":
        return scope.env_file_ref(environment)
    return ref


class UnknownVault(SecretStoreError, LookupError):
    """A vault name the project's ``secret_vaults`` does not declare."""

    code = "unknown_vault"

    def __init__(self, name: str, known: Iterable[str] = ()) -> None:
        known = sorted(known)
        super().__init__(f"no secret vault named {name!r} in this project" + (f" (has: {', '.join(known)})" if known else ""))
        self.name = name


def vaults_of(project: Optional["Project"]) -> dict[str, "SecretVaultSpec"]:
    """The project's declared vaults (``secret_vaults`` in ``project_manifest.json``), by name — the ONE
    reader of them. Never raises: no project, no local root, or an unreadable manifest is ``{}`` (the
    manifest reader is lenient; a vault list is read on every share, receive and setup derive)."""
    from flow_sdk.assets.project_manifest import read_secret_vaults  # noqa: PLC0415

    root = getattr(project, "fs_storage_mount_path", None) if project is not None else None
    return read_secret_vaults(Path(root)) if root else {}


def project_vaults(project: Optional["Project"]) -> dict[str, SecretStore]:
    """The project's named vaults (:func:`vaults_of`), each as the store it names: where its shared
    values live and where a teammate fetches them from — not where any process reads (that is each
    deployment's binding, above). Empty: no project, or it names none. No I/O beyond the manifest
    read; each store's ``.where`` is its place in words."""
    from flow_sdk.secrets.managers import store_for  # noqa: PLC0415  (lazy: managers load assets)

    return {name: store_for(vault) for name, vault in vaults_of(project).items()}


def project_vault(project: Optional["Project"], name: str) -> SecretStore:
    """The project's vault ``name`` as a store. Raises :class:`UnknownVault` when it declares none by that name."""
    from flow_sdk.secrets.managers import store_for  # noqa: PLC0415

    vaults = vaults_of(project)
    if name not in vaults:
        raise UnknownVault(name, vaults)
    return store_for(vaults[name])


@changes_status
async def write_value(
    spec: "Credential", scope: CredentialScope, env_var: str, value: str, placement: Placement
) -> None:
    """Store one variable's value where ``placement`` keeps it. Raises ``EnvLocalNotWritable``
    (with a code) or :class:`VaultNotEnabled`."""
    label = f"{spec.title or spec.name}: {env_var}"
    if placement.environment != DEFAULT_ENVIRONMENT:
        label = f"{label} ({placement.environment})"
    store = SecretStore.from_ref(secret_store_ref(spec, scope, env_var, placement))
    await store.save({env_var: value}, description=label)


async def read_values(
    targets: Iterable[tuple["Credential", CredentialScope, str]], placement: Placement
) -> dict[str, SecretStr]:
    """``placement``'s values for ``(spec, scope, env_var)`` targets, keyed by env var.

    Each store is read once: every env file is parsed once, and the encrypted
    vault is decrypted once, however many variables it holds. A store that
    cannot be read contributes nothing — a missing value must never take down a
    spawn — and only names are ever logged.
    """
    stores: dict[tuple[str, str], tuple[SecretStore, list[str]]] = {}
    for spec, scope, env_var in targets:
        ref = secret_store_ref(spec, scope, env_var, placement)
        stores.setdefault(ref.key, (SecretStore.from_ref(ref), []))[1].append(env_var)
    out: dict[str, SecretStr] = {}
    for values in await load_all(stores.values()):
        out.update(values)
    return out


@changes_status
async def forget_in(refs: Iterable[SecretStoreRef], names: Iterable[str]) -> list[StoreForgottenSpec]:
    """Remove ``names`` from every store in ``refs`` (each place once), one report per store.

    A store that raises is reported with its error and every name counted as kept — a store is
    never silently skipped.
    """
    names = list(dict.fromkeys(names))
    reports: list[StoreForgottenSpec] = []
    seen: set[tuple[str, str]] = set()
    for ref in refs:
        if ref.key in seen:
            continue
        seen.add(ref.key)
        store = SecretStore.from_ref(ref)
        report = {"type": ref.type, "where": store.where}
        try:
            deleted, kept = await store.forget(names)
        except Exception as e:  # noqa: BLE001 — reported, never raised past the other stores
            reports.append(StoreForgottenSpec(**report, kept=names, error=f"{type(e).__name__}: {e}"))
            continue
        reports.append(StoreForgottenSpec(**report, deleted=deleted, kept=kept))
    return reports


async def forget_values(
    spec: "Credential", scope: CredentialScope, placements: Iterable[Placement]
) -> list[StoreForgottenSpec]:
    """Delete the values a credential owns in every store any of ``placements`` keeps them in, one report each."""
    refs = [secret_store_ref(spec, scope, name, placement) for placement in placements for name in spec.stored_var_names()]
    return await forget_in(refs, spec.stored_var_names())

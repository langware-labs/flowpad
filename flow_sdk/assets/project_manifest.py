"""The project manifest on disk — read, write, and the read contract.

Pure functions over a project root (``Path``): no DB, no ``Entity``, no
registry. This is the module a DB-less reader imports — the hub, which serves
the Published section straight from the git tree it already holds for a
project, the same way it serves docs. Everything that touches an entity row
lives in ``flow_sdk.builtin.project_manifest``.

Layout::

    <project root>/agentic-assets/project_manifest/
        project_manifest.json          ← the ledger (``ProjectManifestSpec``)
        .flow/capsules/identity.json   ← the manifest's own v4 id (sidecar)

Writes are serialized across processes by a file lock on the manifest path
and land atomically (``capsule_lock`` / ``atomic_write``); a byte-identical
write is skipped, which is what lets a reconcile pass converge without
touching mtime.

**Read contract** — ``GET /api/v1/graph/project/<id>/published`` (desk) and the
hub's equivalent return the same shape::

    {
      "manifest": {"exists": bool, "schema": int, "requires": {…},
                   "rel_path": "agentic-assets/project_manifest/project_manifest.json",
                   "typeid": "project_manifest-<uuid>" | null},
      "rows": [
        {"typeid", "type", "id", "name", "description", "rel_path", "published_at",
         "state": "in_use" | "install" | "stale" | "missing",
         "posix_path": str | null,        # desk only
         "indexed": bool}                 # desk only
      ],
      "unpublished": [ {"typeid", "type", "name", "posix_path", "project_id"} ]   # desk only; [] on the hub
    }

State on the hub is what a tree can tell: ``in_use`` when ``rel_path`` exists
in the tree, ``missing`` when it does not (``state_in_tree``). The desk adds
``install`` (present on disk, no row yet — pulled via git, not indexed) and
``stale`` (row exists, carrier newer than ``published_at``).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Optional

from filelock import FileLock
from pydantic import ValidationError

from flow_sdk.assets.placement import AGENTIC_ASSETS_DIR
from flow_sdk.capsules.atomic import atomic_write, capsule_lock
from flow_sdk.instances.model import utc_now_iso
from flow_sdk.schema.data_spec.project_manifest_spec import (
    DEPS_MAIN,
    PROJECT_MANIFEST_MAIN,
    CloudLinkSpec,
    DependenciesSpec,
    DependencySpec,
    ProjectManifestSpec,
    PublishedAssetSpec,
    normalize_env_file_path,
)
from flow_sdk.schema.data_spec.secret_vault_spec import SecretVaultSpec
from flow_sdk.tags.grammar import namespace_from_name

MANIFEST_TYPE = "project_manifest"
MANIFEST_REL_DIR = f"{AGENTIC_ASSETS_DIR}/{MANIFEST_TYPE}"
MANIFEST_REL_PATH = f"{MANIFEST_REL_DIR}/{PROJECT_MANIFEST_MAIN}"


class ManifestError(ValueError):
    """The file exists but cannot be read as a ledger (malformed JSON, a
    schema this build does not read, a row that fails validation)."""


def manifest_dir(root: Path) -> Path:
    return Path(root) / AGENTIC_ASSETS_DIR / MANIFEST_TYPE


def manifest_path(root: Path) -> Path:
    return manifest_dir(root) / PROJECT_MANIFEST_MAIN


def namespace_for(start: Path) -> str:
    """The ontology namespace the project containing ``start`` declares.

    A project names its namespace once and every asset under it inherits it, so
    an asset that declares none asks its project. ``""`` means ours — the flow
    namespace is the default and it is silent.

    Walking up lives HERE rather than in ``data_spec`` because this module
    already owns where a manifest sits (``manifest_path``) and how it is read
    (``_read`` → ``ProjectManifestSpec``); resolving it next to the kind registry
    meant re-spelling the assets directory, the project root and the manifest's
    own field access, and doing filesystem work in a layer that states it does
    none.
    """
    root = project_root_of(start)
    if root is None:
        return ""
    spec = _read(manifest_path(root), ProjectManifestSpec)
    return spec.ns if spec is not None else ""


def project_root_of(start: Path) -> Optional[Path]:
    """The root of the project containing ``start``: the nearest folder (``start``
    itself included) that holds an assets directory or is a git checkout."""
    here = Path(start).resolve()
    for candidate in [here, *here.parents]:
        if (candidate / AGENTIC_ASSETS_DIR).is_dir() or (candidate / ".git").exists():
            return candidate
    return None


def asset_namespace(folder: Path, declared: "str | None", *, shipped: bool) -> str:
    """Whose ontology the kinds an asset folder mints belong to -- the ONE rule, for every loader.

    What we ship is ours (``""``); otherwise the asset's own declaration, else its project's. An
    external asset that names none answers ``""`` too, and the CALLER refuses it: a loader must
    refuse before minting, or an authored kind lands in ours and collides in silence.
    """
    return "" if shipped else (declared or namespace_for(folder))


def deps_path(root: Path) -> Path:
    return manifest_dir(root) / DEPS_MAIN


# ── the one ledger core: both files are the same shape, read and written the
# same way (a byte-identical write is skipped; dropping an absent row never
# creates the file). ────────────────────────────────────────────────────────


def _parse(text: str, cls: type[ProjectManifestSpec], label: str) -> ProjectManifestSpec:
    """Text → spec. The one place the file's rules are applied, so a hub reader
    holding bytes from git and the desk reader holding a file agree."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ManifestError(f"{label} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ManifestError(f"{label} root must be an object")
    try:
        return cls.model_validate(data)
    except ValidationError as exc:
        raise ManifestError(f"{label} failed validation: {exc}") from exc


def _read(path: Path, cls: type[ProjectManifestSpec]) -> Optional[ProjectManifestSpec]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    return _parse(text, cls, path.name)


def _render(spec: ProjectManifestSpec) -> bytes:
    return (json.dumps(spec.to_document(), indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _write(path: Path, spec: ProjectManifestSpec) -> Path:
    atomic_write(path, _render(spec), new_mode=0o644)
    return path


def _upsert(path: Path, cls: type[ProjectManifestSpec], entry) -> ProjectManifestSpec:
    with capsule_lock(path):
        spec = (_read(path, cls) or cls.empty()).with_entry(entry)
        _write(path, spec)
        return spec


def _drop(path: Path, cls: type[ProjectManifestSpec], typeid: str) -> ProjectManifestSpec:
    with capsule_lock(path):
        current = _read(path, cls)
        if current is None or current.find(typeid) is None:
            return current or cls.empty()
        spec = current.without(typeid)
        _write(path, spec)
        return spec


# ── project_manifest.json — what this project PUBLISHED ─────────────────────


def parse_manifest(text: str) -> ProjectManifestSpec:
    return _parse(text, ProjectManifestSpec, PROJECT_MANIFEST_MAIN)


def read_manifest(root: Path) -> Optional[ProjectManifestSpec]:
    """The manifest under ``root``, or None when the project has none."""
    return _read(manifest_path(root), ProjectManifestSpec)


def load_or_empty(root: Path) -> ProjectManifestSpec:
    return read_manifest(root) or ProjectManifestSpec.empty()


def write_manifest(root: Path, spec: ProjectManifestSpec) -> Path:
    return _write(manifest_path(root), spec)


def locked(root: Path) -> FileLock:
    """The cross-process lock every read-modify-write of the manifest takes."""
    return capsule_lock(manifest_path(root))


def rel_path_for(root: Path, asset_root: Path) -> Optional[str]:
    """``asset_root`` as a POSIX path relative to ``root``, or None when it is
    not inside the project (the root itself is not an asset)."""
    root_r, asset_r = Path(root).resolve(), Path(asset_root).resolve()
    if asset_r == root_r or not asset_r.is_relative_to(root_r):
        return None
    return asset_r.relative_to(root_r).as_posix()


def make_entry(
    *,
    typeid: str,
    rel_path: str,
    name: str = "",
    description: str = "",
    now: Optional[str] = None,
    origin=None,
) -> PublishedAssetSpec:
    return PublishedAssetSpec(
        typeid=typeid,
        rel_path=rel_path,
        name=name,
        description=description,
        published_at=now or utc_now_iso(),
        origin=origin,
    )


def namespace_seed(root: Path) -> str:
    """The namespace a project gets when it has never named one: its folder name,
    folded to what a marker can hold.

    A marker segment is ``[a-z0-9_]`` only (``flow_sdk/tags/grammar.py``), while real
    project folders are full of dashes and capitals — ``ai-course`` is not a legal
    namespace, so the name is folded rather than used raw. ``""`` when nothing usable
    survives: such a project stays OURS, and an authored asset under it is refused by
    name (which is loud) rather than minting into our ontology (which is silent).

    A SEED, not an identity. Two checkouts with the same folder name seed the same
    namespace; that is allowed — a namespace is an unvalidated claim — and a human who
    cares edits the file, which is then never overwritten.
    """
    return namespace_from_name(Path(root).name)


def ensure_namespace(root: Path, ns: str) -> Optional[ProjectManifestSpec]:
    """Record the project's ontology namespace, creating the manifest if it has none.

    A manifest that already names one is returned UNTOUCHED. That is what makes
    "frozen at first publish" a mechanism rather than a convention: re-keying a
    namespace orphans every kind the project's assets have ever written, so a rename
    (or a re-seed with a different rule) must never reach an existing declaration.
    """
    if not ns:
        return None
    path = manifest_path(root)
    # Read BEFORE locking. From the second boot onward every project answers here, and
    # the lock is a cross-process file lock — a resolve(), a sha256 and a flock, three
    # times the cost of the read it was guarding. The re-read inside the lock is what
    # keeps the write correct.
    declared = _read(path, ProjectManifestSpec)
    if declared is not None and declared.ns:
        return declared
    with capsule_lock(path):
        spec = _read(path, ProjectManifestSpec) or ProjectManifestSpec.empty()
        if spec.ns:
            return spec
        spec = spec.model_copy(update={"ns": ns})
        _write(path, spec)   # ``atomic_write`` makes the parent and skips an identical write
        return spec


def publish(root: Path, entry: PublishedAssetSpec) -> ProjectManifestSpec:
    """Add or replace ``entry``; returns the manifest as written."""
    return _upsert(manifest_path(root), ProjectManifestSpec, entry)


def unpublish(root: Path, typeid: str) -> ProjectManifestSpec:
    """Drop the row for ``typeid``. Absent row, absent file: nothing is
    written — unpublishing must never create a manifest."""
    return _drop(manifest_path(root), ProjectManifestSpec, typeid)


def _read_lenient(root: Path) -> Optional[ProjectManifestSpec]:
    """The manifest, or None when there is none OR it cannot be read. For the
    per-field readers below, read on hot paths: an unreadable ledger means "not
    declared", not an error — the ledger's own readers still report it."""
    try:
        return read_manifest(root)
    except ManifestError:
        return None


def _set_field(root: Path, field: str, value: object, *, clears: bool) -> ProjectManifestSpec:
    """Set one manifest field; returns the manifest. ``clears``: the value removes
    the declaration, and clearing never CREATES a manifest — the rule
    ``unpublish`` follows. An identical write is skipped."""
    path = manifest_path(root)
    with capsule_lock(path):
        current = _read(path, ProjectManifestSpec)
        if current is None and clears:
            return ProjectManifestSpec.empty()
        base = current or ProjectManifestSpec.empty()
        spec = ProjectManifestSpec.model_validate({**base.to_document(), field: value})
        if current is None or _render(spec) != _render(current):
            _write(path, spec)
        return spec


def read_home_page(root: Path) -> Optional[str]:
    """The home-page TypeId or project-relative asset path declared, or None. Never raises —
    read on every serialization of the Project and every Home click."""
    spec = _read_lenient(root)
    return spec.home_page if spec is not None else None


def set_home_page(root: Path, typeid: Optional[str]) -> ProjectManifestSpec:
    """Set (or, with None, clear) the project's home page; returns the manifest.

    The value goes through the spec's own validator, so a malformed id writes
    nothing rather than a pointer every reader would discard.
    """
    if typeid is not None and ProjectManifestSpec.model_validate({"home_page": typeid}).home_page is None:
        raise ManifestError(f"home page {typeid!r} must be an asset TypeId or a ./project-relative asset path")
    return _set_field(root, "home_page", typeid, clears=typeid is None)


def read_browser(root: Path) -> str:
    """The project's browser (``agent`` | ``extension``). Never raises — read on every spawn."""
    spec = _read_lenient(root)
    return spec.browser if spec is not None else "agent"


def set_browser(root: Path, browser: str) -> ProjectManifestSpec:
    """Set the browser the project recommends; ``agent`` (the default) clears the declaration."""
    from flow_sdk.schema.data_spec.project_manifest_spec import browser_names  # noqa: PLC0415

    known = browser_names()
    if browser not in known:
        raise ManifestError(f"browser {browser!r} must be one of {', '.join(known)}")
    return _set_field(root, "browser", browser, clears=browser == "agent")


def read_env_files(root: Path) -> list[str]:
    """The env files the manifest declares (project-relative). Never raises —
    read on every credential status and spawn."""
    spec = _read_lenient(root)
    return list(spec.env_files) if spec is not None else []


def set_env_files(root: Path, paths: list[str]) -> ProjectManifestSpec:
    """Replace the project's declared env files; returns the manifest. A path the
    spec would silently drop is refused here instead, so the caller hears why."""
    bad = [p for p in paths if normalize_env_file_path(p) is None]
    if bad:
        raise ManifestError(
            f"{', '.join(repr(p) for p in bad)}: an env file must be a path inside the project, "
            "and not the root .env.local (always read)"
        )
    return _set_field(root, "env_files", list(paths), clears=not paths)


def read_secret_vaults(root: Path) -> dict[str, SecretVaultSpec]:
    """The project's named secret vaults (empty: none). Never raises — read on every share and
    receive of a credential."""
    spec = _read_lenient(root)
    return dict(spec.secret_vaults) if spec is not None else {}


def read_secret_vault_setup(root: Path) -> tuple[dict[str, SecretVaultSpec], str]:
    """The project's vaults and the one its manifest names as default ("" when none), in one read. Never raises."""
    spec = _read_lenient(root)
    return (dict(spec.secret_vaults), spec.default_secret_vault) if spec is not None else ({}, "")


def set_default_secret_vault(root: Path, name: str) -> ProjectManifestSpec:
    """Name the project's default vault ("" clears it); it must be one the project declares."""
    name = (name or "").strip()
    if name and name not in read_secret_vaults(root):
        raise ManifestError(f"secret vault {name!r}: the project declares no vault by that name")
    return _set_field(root, "default_secret_vault", name, clears=not name)


def read_cloud_link(root: Path) -> Optional[CloudLinkSpec]:
    """The cloud project the project is linked to, or None. Never raises."""
    spec = _read_lenient(root)
    return spec.cloud if spec is not None else None


def set_cloud_link(root: Path, link: Optional[Mapping[str, Any]]) -> ProjectManifestSpec:
    """Link the project to a cloud project (``{provider, project_id}``) or, with None, unlink it."""
    value = CloudLinkSpec.model_validate(dict(link)).model_dump() if link is not None else None
    return _set_field(root, "cloud", value, clears=value is None)


def set_secret_vault(root: Path, name: str, spec: Optional[Mapping[str, Any]]) -> ProjectManifestSpec:
    """Add or replace (or, with None, remove) the vault ``name``; returns the manifest. The vault
    must name a known secret manager — a typo is refused here, not discovered by the teammate
    whose fetch then fails."""
    name = (name or "").strip()
    if not name:
        raise ManifestError("secret vault: a name is required")
    vaults = {k: v.model_dump() for k, v in read_secret_vaults(root).items()}
    if spec is None:
        if name not in vaults:
            return _read(manifest_path(root), ProjectManifestSpec) or ProjectManifestSpec.empty()
        vaults.pop(name)
    else:
        from flow_sdk.secrets.managers import get_manager  # noqa: PLC0415  (lazy: managers load assets)

        try:
            vault = SecretVaultSpec.model_validate(dict(spec))
            get_manager(vault.manager)
        except (KeyError, ValueError) as exc:
            raise ManifestError(f"secret vault {name!r}: {exc}") from exc
        vaults[name] = vault.model_dump()
    return _set_field(root, "secret_vaults", vaults, clears=not vaults)


def state_in_tree(root: Path, entry: PublishedAssetSpec) -> str:
    """What a bare tree can say about a row: the carrier is there or it isn't."""
    return "in_use" if (Path(root) / entry.rel_path).exists() else "missing"


# ── deps.json — what this project INSTALLED ─────────────────────────────────


def parse_deps(text: str) -> DependenciesSpec:
    return _parse(text, DependenciesSpec, DEPS_MAIN)  # type: ignore[return-value]


def read_deps(root: Path) -> Optional[DependenciesSpec]:
    return _read(deps_path(root), DependenciesSpec)  # type: ignore[return-value]


def deps_locked(root: Path) -> FileLock:
    """Its own lock — the manifest's lock is per manifest path."""
    return capsule_lock(deps_path(root))


def make_dependency(
    *, entry: PublishedAssetSpec, source_project_id: str, source_project_name: str = "", now: Optional[str] = None
) -> DependencySpec:
    return DependencySpec(
        **entry.model_dump(),
        source_project_id=source_project_id,
        source_project_name=source_project_name,
        installed_at=now or utc_now_iso(),
    )


def record_dependency(root: Path, dep: DependencySpec) -> DependenciesSpec:
    """Add or replace the row for ``dep.typeid``; returns the ledger as written."""
    return _upsert(deps_path(root), DependenciesSpec, dep)  # type: ignore[return-value]


def forget_dependency(root: Path, typeid: str) -> DependenciesSpec:
    return _drop(deps_path(root), DependenciesSpec, typeid)  # type: ignore[return-value]

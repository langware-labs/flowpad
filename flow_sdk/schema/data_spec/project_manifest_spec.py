"""The project manifest — what a project has **published**, as a value.

An asset *publishes*: it declares, to whoever has access to the project, that
it is in the box and meant to be used. The manifest is the ledger of those
declarations. It lives in the repo (``agentic-assets/project_manifest/
project_manifest.json``) so it travels with a clone, and it is the source of
truth: the ``published`` flag on an entity row is a cache reconciled from it.

Publishing grants nothing. A row is information — *what* (a TypeId) and *where
inside this project* (``rel_path``) — never a capability. Access is the
project's roster; reaching the bytes is the origin's business.

This module is deliberately DB-free (pydantic + two pure validators) so a
DB-less reader — the hub serving the page from the git tree it already holds —
can import it against a pinned release. Anything that touches an entity row
lives in ``flow_sdk.builtin.project_manifest``.

**Why a TypeId is enough.** A publish first makes sure the asset carries its id
in its own carrier (frontmatter ``id:`` or the ``.flow/capsules`` sidecar), so
the id in a row is the same id every clone adopts. That is what makes the row
portable; without the stamp it would name a fact only the author's DB knows.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import PurePosixPath
from typing import ClassVar, Literal, Optional

from pydantic import ConfigDict, Field, field_validator

from flow_sdk.api.api_types.identifier import is_valid_entity_id
from flow_sdk.fs_store.origin.field import OriginField
from flow_sdk.fs_store.origin.fs_origin import is_safe_rel_path
from flow_sdk.schema.data_spec.credential_contract import ENV_LOCAL_FILENAME
from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.schema.data_spec.secret_vault_spec import SecretVaultSpec
from flow_sdk.tags.envelope import parse_target

#: The one schema this build reads. Bump only with a migration.
PROJECT_MANIFEST_SCHEMA = 1
#: The dependencies ledger beside it — what this project INSTALLED from others.
DEPS_MAIN = "deps.json"
#: The types a row may name in phase 1: every file-backed type whose carrier can
#: hold an id. ``spec`` is row-only (no carrier, no rel_path) and stays out.
PUBLISHABLE_TYPES: tuple[str, ...] = ("skill", "subagent", "markdown", "mcp")


class ProjectSubkind(StrEnum):
    """What a project is FOR — a closed per-type variant (``docs/ontology.md``); its kind
    ``project.<subkind>`` is derived, never stored.

    ``standard`` opens as itself. ``controller`` is a project used to do work on ANOTHER
    project: launched, the other project (the target) is the one opened, and this one's
    home page is the face acting in it. ``addon`` is attached BY a host — a ``flow.json``
    dependency (a help desk portal) that contributes to the host and is never opened as
    the user's project.
    """

    STANDARD = "standard"
    CONTROLLER = "controller"
    ADDON = "addon"


def _clean_rel_path(value: object) -> str:
    """A project-relative path as the manifest spells it: trimmed, forward slashes, no trailing ``/``."""
    return str(value or "").strip().replace("\\", "/").rstrip("/")


def normalize_env_file_path(value: object) -> Optional[str]:
    """A declared env file as the manifest stores it — a path inside the project — or None
    for one that is not (absolute, ``..``, empty, the root ``.env.local``)."""
    if not isinstance(value, str):
        return None
    path = _clean_rel_path(value).removeprefix("./")
    if not path or path == ENV_LOCAL_FILENAME or not is_safe_rel_path(path):
        return None
    return path


def split_typeid(typeid: str) -> tuple[str, str]:
    """``"<type>-<uuid>"`` → ``(type, uuid)`` through the one wire-form parser
    (``parse_target``); a type name may itself contain ``-``."""
    type_name, entity_id = parse_target(typeid)
    if not type_name or not entity_id:
        raise ValueError(f"malformed typeid {typeid!r}")
    return type_name, entity_id


class PublishedAssetSpec(DataSpec):
    """One published asset. Keyed by ``typeid``; ``rel_path`` is where its
    carrier sits inside the project — the asset ROOT (the folder for a skill or
    an mcp, the file for a subagent or a document)."""

    spec_kind: ClassVar[str] = "project.manifest.entry"

    typeid: str
    rel_path: str
    #: Denormalized so a reader with no entity cache (the hub) can still list.
    name: str = ""
    description: str = ""
    #: ISO-8601 UTC, stamped by the writer.
    published_at: str = ""
    #: WHERE a reader can fetch the bytes — the publisher's git repo (a
    #: ``GitOrigin``: repo, branch, commit, ``rel_path``) or, when the repo has
    #: no remote, the asset's ``LocalOrigin`` (same machine only). A typeid
    #: says WHAT; this says WHERE. A malformed value reads as absent.
    origin: OriginField = None

    @field_validator("typeid")
    @classmethod
    def _publishable_typeid(cls, value: str) -> str:
        value = str(value or "").strip()
        type_name, entity_id = split_typeid(value)
        if type_name not in PUBLISHABLE_TYPES:
            raise ValueError(f"{type_name!r} cannot be published; expected one of {list(PUBLISHABLE_TYPES)}")
        if not is_valid_entity_id(entity_id):
            raise ValueError(f"{entity_id!r} is not an entity id (uuid v4/v5)")
        return value

    @field_validator("rel_path")
    @classmethod
    def _inside_the_project(cls, value: str) -> str:
        """Sender-controlled and joined onto a reader's root: refuse anything
        that could escape (absolute, ``..``, a drive letter, empty)."""
        value = _clean_rel_path(value)
        if not is_safe_rel_path(value):
            raise ValueError(f"rel_path {value!r} must be a relative path inside the project")
        return value

    @property
    def type(self) -> str:
        return split_typeid(self.typeid)[0]

    @property
    def id(self) -> str:
        return split_typeid(self.typeid)[1]


def browser_names() -> tuple[str, ...]:
    """The browsers a project can recommend — the shipped browser drivers' names, the default first."""
    from flow_sdk.core import browser_drivers  # noqa: PLC0415  (lazy: reads asset folders)

    return browser_drivers.names() or (browser_drivers.DEFAULT,)


class CloudLinkSpec(DataSpec):
    """The cloud project a Flowpad project is linked to — a provider and its project id, never a credential.
    Google Cloud Secret Manager takes its project from it; a machine may hold one as its default
    (``credential_service.cloud_link``)."""

    spec_kind: ClassVar[str] = "project.cloud_link"

    provider: Literal["gcp", "aws", "azure"]
    project_id: str = Field(min_length=1)


class ProjectManifestSpec(DataSpec):
    """``project_manifest.json`` — the shape, with every rule as a validator.

    Every helper returns a NEW instance: a spec is a value, and the writer
    replaces the file wholesale.
    """

    main_file: ClassVar[str | None] = "project_manifest.json"

    spec_kind: ClassVar[str] = "project.manifest"

    model_config = ConfigDict(populate_by_name=True)   # extra="forbid" is DataSpec's

    #: The file says ``schema``; the row says ``manifest_schema`` because the
    #: base Entity already owns ``schema_version``.
    manifest_schema: int = Field(default=PROJECT_MANIFEST_SCHEMA, alias="schema", validate_default=True)
    #: Minimum host, informational (``{"flowpad": ">=0.3"}``): lets a reader say
    #: "written by a newer build" rather than fail on an unknown key.
    requires: dict[str, str] = Field(default_factory=dict)
    #: The ontology namespace every asset in this project mints into. Blank is
    #: OURS — the flow namespace is the default and it is silent, so nothing
    #: shipped declares one and its kinds are written bare.
    #:
    #: Declared HERE, once, rather than on each asset: a project is the unit a
    #: publisher owns. An asset may still carry its own ``ns`` to differ, and the
    #: nearest declaration wins (``flow_sdk/schema/data_spec/_namespace.py``).
    ns: str = ""
    entries: list[PublishedAssetSpec] = Field(default_factory=list)
    #: The asset the Home button opens — a TypeId (``<type>-<uuid>``) or a
    #: project-relative asset path (``./agentic-assets/webapp/admin``).
    #: Relative paths keep path-derived read-only assets portable across clones.
    #: Home resumes an agent's last chat or opens a running web app.
    #: ``None`` = the default home. Lives
    #: here, beside ``ns``, because it is a declaration about the whole project
    #: that must travel with a clone — which is exactly what this file is for.
    home_page: Optional[str] = None
    #: What the project is for (``ProjectSubkind``). Declared here, beside ``home_page``,
    #: because a clone must know it before anything is opened: a ``controller`` asks for
    #: a target first.
    subkind: ProjectSubkind = ProjectSubkind.STANDARD
    #: THE rule for declared env files: project-relative paths (``backend/.env``) the
    #: project's credentials read, in order, after the root ``.env.local`` — read-only
    #: (values are written to the root file only), ``development`` values only. Here
    #: beside ``home_page`` because a clone of the project needs it too.
    env_files: list[str] = Field(default_factory=list)
    #: The project's named secret vaults — where its shared values live (``docs/secret_share.md``).
    #: A credential's values travel between people ONLY through them: a sharer's local value goes
    #: in, a receiver fetches it into their own store. Empty: the project has none, and a
    #: credential cannot be shared with its values. A vault names a place, never a value.
    secret_vaults: dict[str, SecretVaultSpec] = Field(default_factory=dict)
    #: The vault this project's agents and shares use when nothing more specific names one
    #: (``flow_sdk/secrets/active.py``). Empty: the first of ``secret_vaults`` by name.
    default_secret_vault: str = ""
    #: The cloud project this project is linked to (``CloudLinkSpec``). None: not linked.
    cloud: Optional[CloudLinkSpec] = None
    #: The browser this project RECOMMENDS for its agent sessions — a browser driver's name
    #: (``agentic-assets/browser_driver/<name>/``). A person's own pick on their computer wins over
    #: it (``browser_choice``); a harness with no extension switch always gets the default.
    browser: str = "agent"

    @field_validator("browser", mode="before")
    @classmethod
    def _known_browser(cls, value: object) -> str:
        """Lenient like ``home_page``: an unknown value is the default, not a broken ledger."""
        known = browser_names()
        return value if value in known else known[0]

    @field_validator("env_files", mode="before")
    @classmethod
    def _env_files_inside_the_project(cls, value: object) -> list[str]:
        """Lenient like ``home_page``: a bad or repeated path declares nothing and the
        rest stand — one hand-edited line must not take the whole ledger down."""
        if not isinstance(value, list):
            return []
        out: list[str] = []
        for raw in value:
            path = normalize_env_file_path(raw)
            if path and path not in out:
                out.append(path)
        return out

    @field_validator("home_page", mode="before")
    @classmethod
    def _home_page_typeid(cls, value: object) -> Optional[str]:
        """A malformed pointer declares nothing — the ONE lenient rule here.

        Every other rule rejects: the ledger is authored by our writer. This
        one is read on every Home click, and a bad value must not take down the
        whole ledger (published rows, the project namespace) with it — the
        feature degrades to the default home instead. Existence and "is it this
        project's" are runtime facts the reader checks, not shape.
        """
        if not isinstance(value, str) or not value.strip():
            return None
        typeid = value.strip()
        if typeid.startswith("./"):
            relative = typeid[2:].replace("\\", "/")
            if not is_safe_rel_path(relative) or PurePosixPath(relative) == PurePosixPath("."):
                return None
            return "./" + PurePosixPath(relative).as_posix()
        try:
            _type_name, entity_id = split_typeid(typeid)
        except ValueError:
            return None
        return typeid if is_valid_entity_id(entity_id) else None

    @field_validator("manifest_schema")
    @classmethod
    def _current_schema(cls, value: int) -> int:
        if value != PROJECT_MANIFEST_SCHEMA:
            raise ValueError(f"unsupported schema {value}; this build reads {PROJECT_MANIFEST_SCHEMA}")
        return value

    @field_validator("entries")
    @classmethod
    def _unique(cls, entries: list[PublishedAssetSpec]) -> list[PublishedAssetSpec]:
        seen_ids: set[str] = set()
        seen_paths: set[str] = set()
        for entry in entries:
            if entry.typeid in seen_ids:
                raise ValueError(f"duplicate entry for {entry.typeid}")
            if entry.rel_path in seen_paths:
                raise ValueError(f"two entries share rel_path {entry.rel_path!r}")
            seen_ids.add(entry.typeid)
            seen_paths.add(entry.rel_path)
        return entries

    # ── pure helpers ────────────────────────────────────────────────────────

    @classmethod
    def empty(cls):
        return cls()

    @property
    def typeids(self) -> frozenset[str]:
        return frozenset(e.typeid for e in self.entries)

    def find(self, typeid: str) -> Optional[PublishedAssetSpec]:
        return next((e for e in self.entries if e.typeid == typeid), None)

    def with_entry(self, entry):
        """Replace the row with this typeid in place, or append. Order is the
        publish order, and a re-publish keeps its slot."""
        entries = [entry if e.typeid == entry.typeid else e for e in self.entries]
        if all(e.typeid != entry.typeid for e in self.entries):
            entries.append(entry)
        return self.model_validate({**self.to_document(), "entries": [e.model_dump() for e in entries]})

    def without(self, typeid: str):
        return self.model_validate(
            {**self.to_document(), "entries": [e.model_dump() for e in self.entries if e.typeid != typeid]}
        )

    def to_document(self) -> dict:
        """The on-disk form: ``by_alias`` so the file says ``schema``."""
        document = self.model_dump(by_alias=True)
        if not document.get("ns"):
            # The default is SILENT. A project in our own ontology writes no
            # ``ns`` at all, so no shipped manifest carries the word and a reader
            # never has to learn it exists to understand the file.
            #
            # Popped per-field rather than via ``exclude_defaults`` — the rule
            # ``flow_sdk/assets/serialization.py`` uses for asset documents
            # ("a default is not authored") — because this ledger DOES write its
            # other defaults: ``schema``, ``requires`` and an empty ``entries``
            # are part of the file format. ``ns`` is the one exception.
            document.pop("ns")
        if document.get("home_page") is None:
            # Silent for the same reason, and one more: an older desk reads this
            # file with ``extra="forbid"``, so a key it does not know fails its
            # whole ledger. Unset, no manifest gains the key — only a project
            # that actually names a home page does. (Also keeps ``deps.json``,
            # which shares this shape, free of a field it has no use for.)
            document.pop("home_page", None)
        if document.get("subkind") == ProjectSubkind.STANDARD:
            # Silent for ``home_page``'s second reason: an older desk would refuse the key.
            document.pop("subkind", None)
        else:
            document["subkind"] = str(document["subkind"])
        if document.get("browser") == "agent":
            # Silent for ``home_page``'s second reason: an older desk would refuse the key.
            document.pop("browser", None)
        if not document.get("env_files"):
            # Silent for ``home_page``'s second reason: an older desk would refuse the key.
            document.pop("env_files", None)
        if not document.get("secret_vaults"):
            # Silent for ``home_page``'s second reason: an older desk would refuse the key.
            document.pop("secret_vaults", None)
        if not document.get("default_secret_vault"):
            # Silent for ``home_page``'s second reason: an older desk would refuse the key.
            document.pop("default_secret_vault", None)
        if document.get("cloud") is None:
            # Silent for ``home_page``'s second reason: an older desk would refuse the key.
            document.pop("cloud", None)
        return document


class DependencySpec(PublishedAssetSpec):
    """One INSTALLED asset: the published row it came from, plus provenance.
    ``rel_path``/``origin`` describe the SOURCE; the local placement is derived
    by the type at install time and never recorded, so a re-placement cannot
    drift the ledger."""

    #: Redeclared on purpose — ``spec_kind`` is an inherited ClassVar and the
    #: registry is last-writer-wins; without this the subclass would silently
    #: take over ``project.manifest.entry``.
    spec_kind: ClassVar[str] = "project.dependency"

    source_project_id: str = ""
    source_project_name: str = ""
    #: ISO-8601 UTC, stamped by the installer.
    installed_at: str = ""

    @field_validator("source_project_id")
    @classmethod
    def _source_is_an_entity_id(cls, value: str) -> str:
        value = str(value or "").strip()
        if not is_valid_entity_id(value):
            raise ValueError(f"source_project_id {value!r} is not an entity id (uuid v4/v5)")
        return value


class DependenciesSpec(ProjectManifestSpec):
    """``deps.json`` — the manifest's shape, holding what this project
    INSTALLED from other projects' manifests. Only the row type and the
    uniqueness rule differ: two dependencies may share a source ``rel_path``
    (two projects can publish an asset at the same relative place)."""

    spec_kind: ClassVar[str] = "project.dependencies"

    entries: list[DependencySpec] = Field(default_factory=list)

    @field_validator("entries")
    @classmethod
    def _unique(cls, entries: list[DependencySpec]) -> list[DependencySpec]:
        seen: set[str] = set()
        for entry in entries:
            if entry.typeid in seen:
                raise ValueError(f"duplicate dependency {entry.typeid}")
            seen.add(entry.typeid)
        return entries


# Compatibility export for readers of the project manifest.
PROJECT_MANIFEST_MAIN = ProjectManifestSpec.main_file

"""Declare, fill and remove credentials — the operations behind every entry point.

The HTTP action (``app/actions/credentials_action.py``) is a thin wrapper; tests
and in-process callers use these directly.

``save_credential`` is the one write: a custom API key, a catalogue template
added to a scope, detected ``.env.local`` keys packed into one credential (no
values), and the quick-create "Secret" tile all go through it. Values are
written BEFORE the credential folder is created, so a refused value (a
committable ``.env.local``, a disabled vault) never leaves an empty declaration
behind. No function here returns a value.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from contextlib import contextmanager
from dataclasses import replace
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Optional

from pydantic import ValidationError

from flow_sdk.builtin.credential import write_setup_choice
from flow_sdk.builtin.credential_files import credential_file, remove_credential_files, write_credential_file
from flow_sdk.builtin.credential_store import (
    CredentialScope,
    Placement,
    forget_values,
    project_scope,
    scope_of,
    secret_store_ref,
    user_scope,
    write_value,
)
from flow_sdk.schema.data_spec.credential_contract import (
    CREDENTIAL_SCOPES,
    DEFAULT_ENVIRONMENT,
    SCOPE_PROJECT,
    SCOPE_USER,
    CredentialKind,
    CredentialVarKind,
)
from flow_sdk.schema.data_spec.credential_status_spec import CredentialDeletedSpec, CredentialFileRefusedSpec
from flow_sdk.schema.data_spec.deployment_secrets_spec import store_ref
from flow_sdk.secrets import SecretStore, VaultNotEnabled
from flow_sdk.secrets import access as vault_state

if TYPE_CHECKING:
    from flow_sdk.builtin.credential import Credential
    from flow_sdk.builtin.credential_resolver import CredentialPairs
    from flow_sdk.builtin.deployment import Deployment
    from flow_sdk.builtin.project import Project
    from flow_sdk.schema.data_spec.credential_spec import CredentialSpec
    from flow_sdk.schema.data_spec.project_manifest_spec import CloudLinkSpec

logger = logging.getLogger(__name__)

_MANIFEST_FIELDS = (
    "title",
    "description",
    "needed_for",
    "justification",
    "icon_name",
    "help_url",
    "setup_wiki",
    "setup",
    "setup_timeout_seconds",
    "lm_provider",
    "kind",
    "vars",
    "ways",
    "signin_methods",
    "recommended",
    "derived",
)


def _manifest_fields(spec: "Credential | CredentialSpec") -> dict[str, Any]:
    return {key: getattr(spec, key) for key in _MANIFEST_FIELDS}


def with_inline_credentials(
    project: Optional["Project"], pairs: "CredentialPairs", inline: Iterable["CredentialSpec"]
) -> "CredentialPairs":
    """Append missing inline declarations for status and loading without installing an asset."""
    from flow_sdk.builtin.credential import Credential  # noqa: PLC0415

    seen = {spec.name for spec, _ in pairs}
    missing = {spec.name: spec for spec in inline if spec.name not in seen}
    if not missing:
        return pairs
    scope = project_scope(project) if project is not None else user_scope()
    result = list(pairs)
    for name, spec in missing.items():
        fields = _manifest_fields(spec)
        fields["derived"] = True
        result.append((Credential(name=name, scope=scope.scope, project_id=scope.project_id, **fields), scope))
    return result


def _manifest_of(spec: "Credential | CredentialSpec") -> dict[str, Any]:
    """``spec`` as the manifest ``save_credential`` takes — what re-saving it would write."""
    from flow_sdk.schema.data_spec.credential_spec import authored  # noqa: PLC0415

    manifest = {"name": spec.name, **_manifest_fields(spec)}
    return authored(manifest)


class CredentialError(ValueError):
    """A refused credential operation. ``code`` names a fixable condition."""

    def __init__(self, message: str, *, code: Optional[str] = None) -> None:
        super().__init__(message)
        self.code = code


async def get_project(project_id: Optional[str]) -> Optional["Project"]:
    from flow_sdk.builtin.project import Project  # noqa: PLC0415

    if not project_id:
        return None
    return await Project.get_by_id(str(project_id))


async def get_credential(typeid_or_id: str) -> Optional["Credential"]:
    from flow_sdk.api.api_types.identifier import is_valid_uuid  # noqa: PLC0415
    from flow_sdk.builtin.credential import Credential  # noqa: PLC0415
    from flow_sdk.fs_store.type_id import TypeId  # noqa: PLC0415

    raw = str(typeid_or_id or "").strip()
    if not raw:
        return None
    if is_valid_uuid(raw):
        return await Credential.get_by_id(raw)
    try:
        return await Credential.get_by_id(TypeId(raw).id)
    except ValueError:
        return None


async def _owned_credential(typeid: str) -> tuple["Credential", CredentialScope, Optional["Project"]]:
    """A user or project credential with a live scope — never a template."""
    spec = await get_credential(typeid)
    if spec is None:
        raise CredentialError("credential not found")
    if spec.is_template:
        raise CredentialError("a catalogue template cannot be changed; add it to a scope instead")
    scope, project = await scope_of(spec)
    if scope is None:
        raise CredentialError("this credential has no scope on this machine")
    return spec, scope, project


async def _deployment(deployment_id: Optional[str]) -> "Deployment":
    """The deployment values are read and written at: ``deployment_id``'s, else this computer."""
    from flow_sdk.builtin.deployment import Deployment  # noqa: PLC0415

    try:
        return await Deployment.resolve(deployment_id or "")
    except LookupError as e:
        raise CredentialError(str(e)) from e


async def _write_values(
    spec: "Credential",
    scope: CredentialScope,
    values: dict[str, Any],
    placement: Placement,
    *,
    read_files: bool = False,
) -> None:
    """Values are written as given. ``read_files``: the CLI's ``VAR=@path`` shortcut for a file variable (read a key
    file on THIS machine) — only the CLI's own input asks for it; no other caller (HTTP, a secured transfer) can make
    the writer read a local file."""
    from flow_sdk.builtin.env_local_store import EnvLocalNotWritable  # noqa: PLC0415

    unknown = sorted(set(values) - set(spec.vars or {}))
    if unknown:
        raise CredentialError(f"{', '.join(unknown)} is not a variable of this credential")
    signed_in = sorted(name for name, v in values.items() if not spec.vars[name].holds_value and v not in (None, ""))
    if signed_in:
        raise CredentialError(f"{', '.join(signed_in)} is a sign-in, not a value: nothing is stored for it")
    if spec.lm_provider and placement.environment != DEFAULT_ENVIRONMENT and any(values.values()):
        raise CredentialError("an LLM provider key has no per-environment value; deployments are hub-funded")
    # A file var's content, read now: the pattern is checked against it, not against an ``@path``.
    values = {
        name: _file_content(str(v))
        if spec.vars[name].kind is CredentialVarKind.FILE and v not in (None, "") and read_files
        else v
        for name, v in values.items()
    }
    for env_var, value in values.items():
        pattern = spec.vars[env_var].pattern
        # ``search``, as the form's ``RegExp.test`` does: a pattern that means the whole value anchors itself.
        if pattern and value not in (None, "") and not re.search(pattern, str(value)):
            raise CredentialError(f"{env_var} does not look right (expected {pattern})", code="pattern")
    try:
        for env_var, value in values.items():
            if value is not None and str(value) != "":
                if spec.vars[env_var].kind is CredentialVarKind.FILE:
                    # The content is kept as a file; the variable holds its path.
                    path = credential_file(spec, scope, env_var, placement.environment)
                    write_credential_file(path, str(value))
                    value = str(path)
                await write_value(spec, scope, env_var, str(value), placement)
    except (EnvLocalNotWritable, VaultNotEnabled) as e:
        raise CredentialError(str(e), code=e.code) from e


def _file_content(value: str) -> str:
    """A ``file`` var's value as given: the content itself, or ``@<path>`` naming a file to read —
    how a ``VAR=VALUE`` line (``flow credentials set --stdin``) carries a key file."""
    if value.startswith("@") and "\n" not in value:
        source = Path(value[1:]).expanduser()
        if not source.is_file():
            raise CredentialError(f"no file at {source}", code="file")
        return source.read_text(encoding="utf-8")
    return value


async def _clash_in_scope(
    scope: CredentialScope, project: Optional["Project"], var_names: list[str], *, ignore_id: Optional[str]
) -> Optional[str]:
    from flow_sdk.builtin.credential_resolver import credentials_in_scope  # noqa: PLC0415

    for other, other_scope in await credentials_in_scope(project):
        if other_scope.key != scope.key or (ignore_id and str(other.id) == ignore_id):
            continue
        clash = sorted(set(other.var_names()) & set(var_names))
        if clash:
            return f"{', '.join(clash)} is already declared by {other.title or other.name} in this scope"
    return None


async def _new_scope(scope_name: str, project_id: Optional[str]) -> tuple[CredentialScope, Optional["Project"]]:
    if scope_name not in CREDENTIAL_SCOPES:
        raise CredentialError(f"scope must be one of {list(CREDENTIAL_SCOPES)}")
    if scope_name == SCOPE_PROJECT:
        project = await get_project(project_id)
        if project is None:
            raise CredentialError("project not found")
        scope = project_scope(project)
    else:
        project, scope = None, user_scope()
    if scope.root is None or not Path(scope.root).is_dir():
        raise CredentialError("this scope has no folder on this machine", code="no-project-dir")
    return scope, project


async def save_credential(
    *,
    manifest: dict[str, Any],
    scope: Optional[str] = None,
    project_id: Optional[str] = None,
    typeid: Optional[str] = None,
    values: Optional[dict[str, Any]] = None,
    deployment_id: Optional[str] = None,
    store: Optional[str] = None,
    require_setup: bool = True,
    auto_declare: bool = False,
) -> "Credential":
    """Create a credential in a scope, or update one; then write any values where ``deployment_id``
    (default: this computer) keeps them. ``store`` (``env`` / ``vault``) first makes that deployment
    keep this credential's variables there — the choice a form offers, never part of the credential.
    ``require_setup=False`` is for a save that only re-files what already exists: ``setup`` is required
    of an author, not of a credential found on disk without it."""
    from flow_sdk.assets.creation import destination_in  # noqa: PLC0415
    from flow_sdk.builtin.asset_placement import resolve_default_harness, resolve_destination  # noqa: PLC0415
    from flow_sdk.builtin.credential import Credential  # noqa: PLC0415
    from flow_sdk.fs_store.schema_registry import SchemaRegistry  # noqa: PLC0415
    from flow_sdk.schema.data_spec.credential_spec import (  # noqa: PLC0415
        CURRENT_SCHEMA,
        CredentialSpec,
    )
    from flow_sdk.schema.types import EntityType  # noqa: PLC0415

    deployment = await _deployment(deployment_id)
    manifest_in = dict(manifest or {})
    existing = None
    if typeid:
        existing, target_scope, project = await _owned_credential(typeid)
        manifest_in["name"] = existing.name
        # A manifest is authored without vault refs (publish records them): a variable that names none keeps the
        # one it has, or declaring the credential again would un-publish it.
        given = {var: dict(spec or {}) if isinstance(spec or {}, dict) else spec for var, spec in (manifest_in.get("vars") or {}).items()}
        for var, held in existing.vars.items():
            if held.secret_ref and isinstance(given.get(var), dict):
                given[var].setdefault("secret_ref", held.secret_ref.model_dump(mode="json"))
        manifest_in["vars"] = given
        if existing.signin_methods and not manifest_in.get("signin_methods"):
            # The form edits variables, never the sign-in methods: they stay as the file has them.
            from flow_sdk.schema.data_spec.credential_spec import authored  # noqa: PLC0415

            kept = _manifest_of(existing)
            manifest_in = authored(
                {**manifest_in, "signin_methods": kept["signin_methods"], "recommended": kept["recommended"]}
            )
    else:
        target_scope, project = await _new_scope(str(scope or "").strip(), project_id)

    if auto_declare:
        manifest_in, existing = await _auto_declaration(manifest_in, target_scope, project)
        require_setup = False

    try:
        parsed = CredentialSpec.model_validate({**manifest_in, "schema": CURRENT_SCHEMA})
    except ValidationError as e:
        raise CredentialError("; ".join(str(err["msg"]).removeprefix("Value error, ") for err in e.errors())) from e
    if require_setup and not parsed.setup.strip():
        raise CredentialError(
            "a credential needs setup instructions: how to obtain its values and store them "
            f"(piped as `VAR=VALUE` lines into `flow credentials set {parsed.name} --stdin`)"
        )
    if parsed.lm_provider and target_scope.scope != SCOPE_USER:
        raise CredentialError("an LLM provider key funds every project, so it can only be added for the user")

    clash = await _clash_in_scope(
        target_scope, project, list(parsed.vars), ignore_id=str(existing.id) if existing else None
    )
    if clash:
        raise CredentialError(clash)

    fields = _manifest_fields(parsed)
    if existing is not None:
        spec = existing
        for name, value in fields.items():
            setattr(spec, name, value)
    else:
        spec = Credential(name=parsed.name, manifest_schema=CURRENT_SCHEMA, **fields)
        family = resolve_destination(
            EntityType.CREDENTIAL,
            target_scope.scope,
            default_worker=await resolve_default_harness(),
            project_mount=target_scope.root if target_scope.scope == SCOPE_PROJECT else None,
        )
        if family is None:
            raise CredentialError("credentials cannot be created in this scope")
        folder = destination_in(family, SchemaRegistry.get(EntityType.CREDENTIAL), parsed.name)
        if folder.exists():
            raise CredentialError(f"a credential named {parsed.name!r} already exists in this scope", code="exists")
        spec.asset_ref = str(folder)
        spec.scope = target_scope.scope
        spec.project_id = target_scope.project_id
        spec.parent_type_id = str(project.typeid) if project is not None else None

    if store and not parsed.lm_provider:
        try:
            ref = store_ref(str(store))
        except ValueError as e:
            raise CredentialError(str(e)) from e
        await deployment.keep_in(list(parsed.vars), ref)
    await _write_values(spec, target_scope, dict(values or {}), await Placement.of(deployment))
    await spec.save()
    return spec


async def _auto_declaration(manifest: dict, scope: CredentialScope, project: Optional["Project"]):
    """Match exact variable names, never guess a provider from a prefix or a secret value."""
    from flow_sdk.builtin.credential_resolver import credentials_in_scope  # noqa: PLC0415

    variables = dict(manifest.get("vars") or {})
    if len(variables) != 1:
        raise CredentialError("auto setup expects one variable at a time")
    key = next(iter(variables))
    name = str(manifest.get("name") or "").strip()
    owned = [spec for spec, location in await credentials_in_scope(project) if location.key == scope.key]
    matches = [spec for spec in owned if key in spec.vars]
    if name and matches and any(spec.name != name for spec in matches):
        raise CredentialError(f"{key} already belongs to {matches[0].name}")
    if not matches and name:
        matches = [spec for spec in owned if spec.name == name]
    if len(matches) > 1:
        raise CredentialError(f"More than one credential declares {key}; edit its credential directly")
    existing = matches[0] if matches else None
    template = None
    if existing is None:
        templates = await shipped_templates()
        matches = (
            [spec for spec in templates if spec.name == name]
            if name
            else [spec for spec in templates if key in spec.vars]
        )
        if len(matches) > 1:
            raise CredentialError(f"More than one credential matches {key}; enter a credential name")
        template = matches[0] if matches else None
    target_name = name or (str(template.name) if template is not None else key.lower().replace("_", "-").strip("-"))
    if existing is None:
        existing = next((spec for spec in owned if spec.name == target_name), None)
    source = existing or template
    if source is not None and source.kind != CredentialKind.ENV:
        raise CredentialError("Choose a credential that stores environment variables")
    resolved = (
        _manifest_of(source)
        if source is not None
        else {
            "name": target_name,
            "vars": {},
        }
    )
    current = resolved["vars"].get(key)
    base = current.model_dump(mode="json") if current is not None else {}
    resolved["vars"] = {**resolved["vars"], key: {**base, **variables[key]}}
    return resolved, existing


async def set_credential_values(
    typeid: str, values: dict[str, Any], deployment_id: Optional[str] = None, *, read_files: bool = False
) -> "Credential":
    """Set or rotate the values ``deployment_id`` (default: this computer) reads. Empty values are
    skipped, never cleared. ``read_files``: see :func:`_write_values`."""
    placement = await Placement.of(await _deployment(deployment_id))
    spec, target_scope, _ = await _owned_credential(typeid)
    await _write_values(spec, target_scope, dict(values or {}), placement, read_files=read_files)
    return spec


async def shipped_templates() -> list["Credential"]:
    """The catalogue: every credential Flowpad ships as a template, by name."""
    from flow_sdk.builtin.credential import Credential  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415
    from flow_sdk.schema.data_spec.credential_contract import SCOPE_SYSTEM  # noqa: PLC0415

    match = ExpressionNode(op=QueryOp.EQ, operands=["scope", SCOPE_SYSTEM])
    rows = [spec for spec in await Credential.get_all(QueryFilter(match=match)) if not spec.is_oauth]
    return sorted(rows, key=lambda spec: str(spec.name))


async def credential_for_need(
    names: Iterable[str],
    project: Optional["Project"],
    *,
    pairs: Optional[list] = None,
    templates: Optional[list["Credential"]] = None,
) -> dict[str, "Credential"]:
    """``{VAR: credential}`` — who answers each needed variable in ``project``: the credential a process there
    reads it from (``credential_resolver.declare``), else the shipped template that says how to ask for it. The
    one "who needs this" lookup: a template is how to ask, never a reason the need exists. ``pairs`` /
    ``templates``: already read by the caller (``credentials_in_scope`` / ``shipped_templates``)."""
    from flow_sdk.builtin.credential_resolver import credentials_in_scope, declare  # noqa: PLC0415

    wanted = set(names)
    declared = declare(pairs if pairs is not None else await credentials_in_scope(project))
    owner = {name: declared[name].spec for name in wanted if name in declared}
    for template in templates if templates is not None else await shipped_templates():
        for var in template.stored_var_names():
            if var in wanted:
                owner.setdefault(var, template)
    return owner


async def template_named(name: str) -> Optional["Credential"]:
    """The shipped catalogue entry named ``name``, or ``None``."""
    return next((spec for spec in await shipped_templates() if spec.name == name), None)


async def credential_named(name: str, project: Optional["Project"], *, declare: bool = False) -> Optional["Credential"]:
    """The credential ``name`` as ``project`` sees it (its own, else the user's).

    With ``declare``, add a missing credential from its inline declaration or shipped template.
    """
    from flow_sdk.builtin.credential import Credential, CredentialAmbiguous, CredentialNotFound  # noqa: PLC0415

    try:
        return await Credential.get(name, project)
    except CredentialAmbiguous as e:
        raise CredentialError(str(e)) from e
    except CredentialNotFound:
        if not declare:
            return None
    inline = await project.inline_credential(name) if project is not None else None
    template = inline or await template_named(name)
    if template is None:
        raise CredentialError(f"no credential or template named {name!r}")
    scope = SCOPE_USER if template.lm_provider or project is None else SCOPE_PROJECT
    return await save_credential(
        manifest={**_manifest_of(template), "derived": scope == SCOPE_PROJECT},  # for a root's need, gone with it
        scope=scope,
        project_id=str(project.id) if project is not None else None,
        require_setup=inline is None,
    )


async def set_credential_by_name(
    name: str,
    values: dict[str, Any],
    *,
    project_id: Optional[str] = None,
    deployment_id: Optional[str] = None,
    choice: str = "",
    read_files: bool = False,
) -> "Credential":
    """``flow credentials set``: fill ``name``'s values, declaring it from its template if needed. ``read_files``: the
    CLI's ``VAR=@path`` shortcut (:func:`_write_values`). ``choice`` names
    the ONE_OF way set up here when it holds no value (a sign-in through Flowpad); a value given for exactly one
    way chooses that way by itself."""
    project = await get_project(project_id)
    if project_id and project is None:
        raise CredentialError("project not found")
    has_values = any(str(v or "") for v in (values or {}).values())
    if not has_values and not choice:
        raise CredentialError("no value given")
    spec = await credential_named(name, project, declare=True)
    stored = (
        await set_credential_values(str(spec.typeid), values, deployment_id, read_files=read_files)
        if has_values
        else spec
    )
    # The way the values were given for: every ONE_OF value given names its way — one way, and it is the choice.
    ways = sorted({way for var, value in (values or {}).items() if str(value or "") and (way := spec.way_of(var))})
    if way := choice or (ways[0] if len(ways) == 1 else ""):
        try:
            await write_setup_choice(spec, way)
        except ValueError as e:
            raise CredentialError(str(e)) from e
    await _reverify_waiting_sources(spec.name, project)
    return stored


#: Who checks again once a Credential is set: data sources waiting on it register (``data_source``). A layer
#: below never calls up to them.
_on_set: list = []


def on_credential_set(listener) -> None:
    """Register ``async listener(name, project)``, told after credential ``name``'s values are stored."""
    _on_set.append(listener)


async def _reverify_waiting_sources(name: str, project: Any) -> None:
    for listener in _on_set:
        await listener(name, project)


def shipped_provider_title(provider: str) -> str:
    """A provider's display name from the registry this build ships, in-process; ``""`` when it ships none —
    the synchronous half of ``_provider_title``, for a caller that cannot await (a computed field)."""
    from flow_sdk.core.oauth.provider_registry import get_local_provider  # noqa: PLC0415

    known = get_local_provider(provider)
    return known.display_name if known is not None and known.display_name else ""


async def _provider_title(provider: str) -> str:
    """A provider's display name, as the Connections screen shows it; else its name.

    A provider this build ships answers from the registry, in-process. Only one the hub alone
    defines asks the connection service — which borrows a running backend or STARTS one, far
    too much for a title when the registry already knows it.
    """
    if known := shipped_provider_title(provider):
        return known
    try:
        from flow_sdk.core.connections.specs import resolve_connection_spec  # noqa: PLC0415

        spec = await resolve_connection_spec(provider)
        if spec is not None and spec.display_name:
            return spec.display_name
    except Exception:  # noqa: BLE001 — a title is cosmetic; the name serves
        pass
    return provider.title()


async def _credential_folders(scope: CredentialScope) -> Optional[Path]:
    """Where ``scope`` keeps its Credentials' folders — the place a new one is created in."""
    from flow_sdk.builtin.asset_placement import resolve_default_harness, resolve_destination  # noqa: PLC0415
    from flow_sdk.schema.types import EntityType  # noqa: PLC0415

    return resolve_destination(
        EntityType.CREDENTIAL,
        scope.scope,
        default_worker=await resolve_default_harness(),
        project_mount=scope.root if scope.scope == SCOPE_PROJECT else None,
    )


async def _older_files(scope: CredentialScope) -> dict[str, tuple[Path, dict]]:
    """``scope``'s ``credential.json`` files written an older way, by folder name, each with what it holds."""
    from flow_sdk.schema.data_spec.credential_spec import refusal_of  # noqa: PLC0415

    folders = await _credential_folders(scope)

    def read() -> dict[str, tuple[Path, dict]]:
        found: dict[str, tuple[Path, dict]] = {}
        for file in sorted(folders.glob("*/credential.json")) if folders is not None else ():
            try:
                held = json.loads(file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue  # not readable at all: the indexer reports it
            if refusal_of(held):
                found[file.parent.name] = (file, held)
        return found

    return await asyncio.to_thread(read)


def _scopes(project: Optional["Project"]) -> list[CredentialScope]:
    return ([project_scope(project)] if project is not None else []) + [user_scope()]


async def _move_signin_out(file: Path, held: dict, scope: CredentialScope) -> None:
    """A sign-in kept as a Credential goes. One the project declared itself becomes an entry of its ``flow.json``
    naming the connection; one a source installed (``derived``), or a person's own, is only removed — the source
    that needs the connection says so itself."""

    from flow_sdk.assets import flow_json  # noqa: PLC0415
    from flow_sdk.assets.materialize import remove_path  # noqa: PLC0415
    from flow_sdk.fs_store.reindex import reindex_paths  # noqa: PLC0415
    from flow_sdk.schema.data_spec.connection_need_spec import ConnectionNeedSpec  # noqa: PLC0415
    from flow_sdk.schema.data_spec.dependency_spec import DependencySpec  # noqa: PLC0415

    if scope.scope == SCOPE_PROJECT and not held.get("derived"):
        need = DependencySpec(
            connection=ConnectionNeedSpec(provider=str(held.get("provider") or ""), scopes=list(held.get("scopes") or [])),
            why=str(held.get("needed_for") or ""),
        )
        try:
            await asyncio.to_thread(flow_json.write_need, Path(scope.root), file.parent.name, need)
        except (ValueError, OSError) as exc:
            raise CredentialError(str(exc)) from exc
    await asyncio.to_thread(remove_path, file.parent)
    await reindex_paths([str(file)])


async def _rewrite_one(file: Path, held: dict, scope: CredentialScope) -> None:
    """Write one older ``credential.json`` as it is written today and read it again. Variables, labels and
    values are untouched. A file that keeps a sign-in as a Credential is moved out instead (``_move_signin_out``)."""
    from flow_sdk.fs_store.reindex import reindex_paths  # noqa: PLC0415
    from flow_sdk.schema.data_spec.credential_spec import CredentialSpec, is_signin_kind, rewritten  # noqa: PLC0415

    if is_signin_kind(held):
        await _move_signin_out(file, held, scope)
        return
    new = rewritten(held)
    try:
        CredentialSpec.model_validate(new)
    except ValidationError as e:
        raise CredentialError("; ".join(str(err["msg"]).removeprefix("Value error, ") for err in e.errors())) from e
    await asyncio.to_thread(file.write_text, json.dumps(new, indent=2) + "\n", "utf-8")
    await reindex_paths([str(file)])


async def rewrite_file(name: str, project_id: Optional[str] = None) -> CredentialFileRefusedSpec:
    """``flow credentials rewrite``: ``name``'s older file (the project's first, else the user's), rewritten."""
    for scope in _scopes(await get_project(project_id)):
        if (found := (await _older_files(scope)).get(name)) is None:
            continue
        await _rewrite_one(*found, scope)
        return CredentialFileRefusedSpec(name=name, path=str(found[0]), scope=scope.scope)
    raise CredentialError(f"no credential named {name!r} is written the older way here")


#: Two readers of one project's credentials never rewrite the same file at once.
_REWRITE_LOCK = asyncio.Lock()


async def rewrite_older_files(project: Optional["Project"]) -> list[CredentialFileRefusedSpec]:
    """Every Credential file in scope that is written an older way is rewritten, with nobody asked: an older
    file is not read, so leaving it is leaving a credential out. Answers the files that could NOT be
    rewritten, each with why — the only ones a person is shown."""
    from flow_sdk.schema.data_spec.credential_spec import is_signin_kind  # noqa: PLC0415

    left: list[CredentialFileRefusedSpec] = []
    for scope in _scopes(project):
        if not await _older_files(scope):
            continue  # the usual read: one look at the folder, no lock held
        async with _REWRITE_LOCK:
            for name, (file, held) in (await _older_files(scope)).items():  # again: another reader may have won
                try:
                    await _rewrite_one(file, held, scope)
                except (CredentialError, OSError) as exc:
                    left.append(
                        CredentialFileRefusedSpec(
                            name=name, path=str(file), scope=scope.scope, reason=str(exc), signin=is_signin_kind(held)
                        )
                    )
    return left


async def declare_credential(manifest: dict[str, Any], *, project_id: str, require_setup: bool = True) -> "Credential":
    """``flow credentials declare``: save ``manifest`` in the project — updating the project's own
    credential of that name in place, so declaring twice is declaring once. (``save_credential``
    stays create-or-refuse: a dialog creating a second ``telegram`` must not overwrite the first.)"""
    project = await get_project(project_id)
    if project is None:
        raise CredentialError("project not found")
    own = await credential_named(str(manifest.get("name") or ""), project)
    if own is not None and own.scope == SCOPE_PROJECT:
        return await save_credential(manifest=manifest, typeid=str(own.typeid), require_setup=require_setup)
    return await save_credential(
        manifest=manifest, scope=SCOPE_PROJECT, project_id=project_id, require_setup=require_setup
    )


async def _release_orphaned_bindings(env_vars: list[str]) -> None:
    """After a credential is gone: drop this computer's store exception for each of its variables no
    remaining credential declares. Saving a credential with a store pins its variables there on this
    computer (``save_credential`` → ``keep_in``); left behind, that pin silently routes the NEXT
    credential of the same variable — another project's, declared from the shipped template — into
    the deleted one's store instead of the default. A variable another credential still declares
    keeps its pin (its values are read through it), and a named deployment's exceptions are a
    person's deployment config, never touched here."""
    from flow_sdk.builtin.credential import Credential  # noqa: PLC0415
    from flow_sdk.builtin.deployment import Deployment  # noqa: PLC0415
    from flow_sdk.db.drivers.query import ExpressionNode, QueryFilter, QueryOp  # noqa: PLC0415

    if not env_vars:
        return
    # Only AUTHORED credentials count: a shipped template (system scope) holds no values and is
    # read through no binding.
    authored = ExpressionNode(
        op=QueryOp.OR,
        operands=[
            ExpressionNode(op=QueryOp.EQ, operands=["scope", SCOPE_USER]),
            ExpressionNode(op=QueryOp.EQ, operands=["scope", SCOPE_PROJECT]),
        ],
    )
    declared = {name for other in await Credential.get_all(QueryFilter(match=authored)) for name in other.var_names()}
    orphaned = [name for name in env_vars if name not in declared]
    if orphaned:
        await (await Deployment.this_computer()).release(orphaned)


async def delete_credential(typeid: str) -> CredentialDeletedSpec:
    """Remove a credential and every value it owns, in every store a known deployment keeps it in.

    Vault entries and ``.env*`` lines alike (a scope never lets two credentials declare one
    variable, so every value found is this credential's). The credential itself is removed only
    when no store still holds one of its values — otherwise it stays, the handle to retry, and the report
    names each store that kept something or could not be reached.
    """
    from flow_sdk.assets.asset import Asset  # noqa: PLC0415
    from flow_sdk.builtin.credential_resolver import known_placements  # noqa: PLC0415

    spec, target_scope, _ = await _owned_credential(typeid)
    stores = await forget_values(spec, target_scope, await known_placements())
    kept = {name for store in stores for name in store.kept}
    deleted = {name for store in stores for name in store.deleted} - kept
    names = spec.var_names()
    removed = not kept
    if removed:
        remove_credential_files(spec)
        if spec.asset_ref and Path(spec.asset_ref).is_dir():
            Asset.from_path(spec.asset_ref).remove()
        await spec.delete()
        await _release_orphaned_bindings(names)
    return CredentialDeletedSpec(
        removed=removed,
        deleted=[n for n in names if n in deleted],
        kept=[n for n in names if n in kept],
        stores=stores,
    )


# ── on a deployment's machine: the values the hub places ──────────────────────
#
# The hub places a deployment's stored values on its machine when it starts, and wipes them before a
# pause (hub ``app/services/deployment_secrets.py``). Values arrive in a file the hub writes into the drop
# folder handed out here — never in a request body, which the hub's transport passes on a command line —
# and are written exactly where this machine's own lookup reads them (``write_value`` at the
# deployment's placement), so every process here sees them like any local value.


def drop_folder() -> Path:
    """The private (0700) folder the hub drops a values file into."""
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    folder = Path(get_instance_settings().instance_dir) / "credential-drop"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.chmod(0o700)
    return folder


def _take_dropped(file: str, key: str = "values") -> dict[str, str]:
    """Read and delete a dropped file's ``key`` map; only a file inside the drop folder is ever read."""
    import json  # noqa: PLC0415

    path = Path(file).resolve()
    if path.parent != drop_folder().resolve() or not path.is_file():
        raise CredentialError("not a dropped values file")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    finally:
        path.unlink(missing_ok=True)
    values = raw.get(key) if isinstance(raw, dict) else None
    if not isinstance(values, dict):
        raise CredentialError(f"the dropped file holds no {key}")
    return {str(k): str(v) for k, v in values.items() if v}


async def place_connections(file: str) -> dict[str, Any]:
    """The hub pushed this deployment's authorized connections (``{"connections": {provider: access token}}``):
    each becomes this machine's own sign-in for that provider (``record_credential``), so every reader here —
    data sources, ``flow connections``, ``connections.require`` — finds it locally and never asks the hub for a
    token. ``{placed, failed}`` by provider; names only."""
    from flow_sdk.app.actions.desktop_oauth import record_credential  # noqa: PLC0415
    from flow_sdk.builtin.user import User  # noqa: PLC0415

    tokens = _take_dropped(file, "connections")
    user = await User.get_local()
    placed: list[str] = []
    failed: dict[str, str] = {}
    for provider, token in tokens.items():
        try:
            if await record_credential(user, provider, token):
                placed.append(provider)
            else:
                failed[provider] = "not recorded"
        except Exception as e:  # noqa: BLE001 — reported per provider, names only
            failed[provider] = type(e).__name__
    return {"placed": sorted(placed), "failed": failed}


async def declare_vars(
    credential: str, env_vars: list[str], project: Optional["Project"] = None, *, setup: str = ""
) -> "Credential":
    """``credential`` as ``project`` sees it (default: the user scope), declaring ``env_vars``: its own
    declaration, else its shipped template (with the template's labels, patterns and provider), else a
    bare one (``setup`` says where it came from); an existing declaration keeps every field and only
    gains the variables it lacks."""
    try:
        existing = await credential_named(credential, project, declare=True)
    except CredentialError:  # neither declared nor a template by that name
        existing = None
    new = [v for v in env_vars if existing is None or v not in existing.var_names()]
    if existing is None:
        manifest = {"name": credential, "vars": {v: {} for v in new}, "setup": setup or "Declared for its values."}
        if project is not None:
            return await save_credential(manifest=manifest, scope=SCOPE_PROJECT, project_id=str(project.id))
        return await save_credential(manifest=manifest, scope=SCOPE_USER)
    if not new:
        return existing
    manifest = {**_manifest_of(existing), "vars": {**(existing.vars or {}), **{v: {} for v in new}}}
    return await save_credential(manifest=manifest, typeid=str(existing.typeid))


async def _declaring(names: list[str], project: Optional["Project"], deployment: "Deployment") -> dict:
    """``{VAR: DeclaredVar}`` for ``names``, declaring on this machine any name nothing here declares —
    a user-scope credential on the laptop does not travel with the repo. Grouped by the credential the
    agent's requirements name for it; the rest in one ``deployment-secrets`` credential."""
    from flow_sdk.builtin.credential_resolver import declared_vars  # noqa: PLC0415

    declared = await declared_vars(project)
    missing = [n for n in names if n not in declared]
    if not missing:
        return declared
    agent = await deployment.main_agent()
    owner = {v: r.name for r in (getattr(agent, "requirements", None) or []) if r.kind == "credential" for v in r.vars}
    groups: dict[str, list[str]] = {}
    for name in missing:
        groups.setdefault(owner.get(name, "deployment-secrets"), []).append(name)
    for credential, env_vars in groups.items():
        await declare_vars(credential, env_vars, setup="Placed on this machine by the hub for its deployment.")
    return await declared_vars(project)


async def _on_this_machine(deployment_id: str, environment: str) -> tuple["Deployment", Placement]:
    """Where a deployment's machine reads its values: the row this machine keeps for ``deployment_id``
    (``deployment/<id>/adopt`` re-keys it; ``expose-endpoints`` keys a serving one), else this
    machine's own — the machine IS that deployment, and the hub places before, or without, a successful
    adopt. The environment is the one the hub sends, never the row's (a serving row carries the
    instance default); it becomes this instance's default, so the agent and every terminal read it."""
    from flow_sdk.builtin.deployment import Deployment  # noqa: PLC0415
    from flow_sdk.instance_settings.environment import set_default_environment  # noqa: PLC0415

    if environment:
        environment = set_default_environment(environment)
    row = (await Deployment.get_by_id(deployment_id) if deployment_id else None) or await Deployment.this_computer()
    placement = await Placement.of(row)
    return row, replace(placement, environment=environment) if environment else placement


async def _placed_project(project_id: str, deployment: "Deployment", names: Iterable[str] = ()) -> Optional["Project"]:
    """The project the placed values belong to, on THIS machine. The hub names its own project id; a machine that
    cloned the project keeps it under a local id, so when that id is unknown here the deployment's main agent says
    which project it runs in. Without it the project's own Credentials are never seen and every value lands in the
    catch-all ``deployment-secrets``, where the project's declaration then hides it."""
    project = await get_project(project_id) if project_id else None
    if project is not None:
        return project
    agent = await deployment.main_agent() if deployment is not None else None
    local_id = str(getattr(agent, "project_id", "") or "")
    if local_id and (project := await get_project(local_id)) is not None:
        return project
    return await _project_declaring(names)


async def _project_declaring(names: Iterable[str]) -> Optional["Project"]:
    """The one project on this machine whose own Credentials declare ``names`` -- an invite box's deployment is
    this computer, with no main agent, while the box holds exactly the project it was opened for. ``None`` when
    no project, or more than one, declares them: never a guess."""
    from flow_sdk.builtin.credential_resolver import declared_vars  # noqa: PLC0415
    from flow_sdk.schema.data_spec.credential_contract import SCOPE_PROJECT  # noqa: PLC0415

    wanted = set(names)
    if not wanted:
        return None
    found = []
    from flow_sdk.fs_store.operations.all_projects import get_cached_projects  # noqa: PLC0415

    for project in await get_cached_projects() or []:
        declared = await declared_vars(project)
        if any(n in declared and declared[n].scope.scope == SCOPE_PROJECT for n in wanted):
            found.append(project)
    return found[0] if len(found) == 1 else None


async def place_values(deployment_id: str, project_id: str, file: str, environment: str = "") -> dict[str, Any]:
    """Write the values the hub dropped where this machine reads them for ``deployment_id``:
    ``{placed, failed}`` names, and ``verified``: the sources here that read them, verified now."""

    values = _take_dropped(file)
    deployment, placement = await _on_this_machine(deployment_id, environment)
    project = await _placed_project(project_id, deployment, values)
    # A variable the deploy points at a vault comes with no value, only its name in the vault choices: it is declared
    # here too, or nothing on this machine would read it from its vault.
    from flow_sdk.secrets.active import VAULT_REFS_VAR, parse_vault_refs  # noqa: PLC0415

    from_vaults = [n for n in parse_vault_refs(values.get(VAULT_REFS_VAR) or "") if n not in values]
    declared = await _declaring([*values, *from_vaults], project, deployment)
    failed: dict[str, str] = {name: "not declared here" for name in values if name not in declared}
    # One write per store: an env file is rewritten, a vault re-encrypted, once — not once per value.
    stores: dict = {}
    for name, value in values.items():
        if name in declared:
            ref = secret_store_ref(declared[name].spec, declared[name].scope, name, placement)
            stores.setdefault(ref.key, (ref, {}))[1][name] = value
    placed: list[str] = []
    for ref, batch in stores.values():
        try:
            await SecretStore.from_ref(ref).save(batch, description="placed by the hub for its deployment")
            placed += batch
        except Exception as e:  # noqa: BLE001 — reported per name, names only
            failed.update({name: type(e).__name__ for name in batch})
    return {"placed": sorted(placed), "failed": failed, "verified": await _verify_readers(placed)}


#: Who answers "which sources read these names, and are they ready now" after values are placed: the data source
#: layer registers itself (``data_source.verify_readers``). A layer below never calls up to it.
_readers_verifiers: list = []


def on_values_placed(verify) -> None:
    """Register ``async verify(names) -> {source: verdict}``, asked after ``place_values``."""
    _readers_verifiers.append(verify)


async def _verify_readers(names: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for verify in _readers_verifiers:
        out.update(await verify(names))
    return out


async def unplace_values(
    deployment_id: str, project_id: str, names: list[str], environment: str = ""
) -> dict[str, Any]:
    """Remove ``names`` from wherever this machine reads them for ``deployment_id``: ``{removed}``."""
    from flow_sdk.builtin.credential_resolver import declared_vars  # noqa: PLC0415
    from flow_sdk.builtin.credential_store import forget_in, secret_store_ref  # noqa: PLC0415

    _, placement = await _on_this_machine(deployment_id, environment)
    project = await get_project(project_id) if project_id else None
    declared = await declared_vars(project)
    refs = [secret_store_ref(declared[n].spec, declared[n].scope, n, placement) for n in names if n in declared]
    reports = await forget_in(refs, names)
    return {"removed": sorted({n for r in reports for n in r.deleted})}


# ── "use mine": this computer's values into a deployment's store ──────────────


async def copy_mine(deployment_id: str, names: list[str], project: Any) -> dict[str, Any]:
    """Copy this computer's values for ``names`` (default: what the deployment's agent needs and its
    store lacks) into the store ``deployment_id`` keeps them in — for a cloud deployment, the hub, which
    places them on its machine. A value is read and written here, never shown or logged:
    ``{copied, not_here, hub_funded}`` names. An LLM provider key is never copied: a deployment is
    hub-funded (the rule ``_write_values`` enforces). A protected deployment refuses: its values are
    entered directly.
    """
    from flow_sdk.builtin.credential_resolver import declared_vars, resolve_project_secrets  # noqa: PLC0415

    deployment = await _deployment(deployment_id)
    placement = await Placement.of(deployment)
    if placement.secrets.protected:
        raise CredentialError("a protected deployment's values are entered directly, never copied in", code="protected")
    declared = await declared_vars(project)
    funded = sorted(n for n in names if n in declared and declared[n].spec.lm_provider)
    names = [n for n in names if n not in funded]
    mine = await resolve_project_secrets(project, only=names, placement=await Placement.of(None))
    stores: dict = {}
    for name, value in mine.items():
        ref = secret_store_ref(declared[name].spec, declared[name].scope, name, placement)
        stores.setdefault(ref.key, (ref, {}))[1][name] = value
    for ref, values in stores.values():
        await SecretStore.from_ref(ref).save(values, description="copied from the owner's computer")
    return {"copied": sorted(mine), "not_here": sorted(set(names) - set(mine)), "hub_funded": funded}


# ── the project's vaults: values between people ───────────────────────────────
#
# A value travels from one person to another ONLY through one of the project's vaults (``secret_vaults``
# in ``project_manifest.json``, each a group of secrets in one secret manager): the sharer PUBLISHES
# their local value into a vault, the credential spec travels with the project carrying each variable's
# ``secret_ref`` ``{vault, key}``, and the receiver FETCHES into their own store. Every verb answers
# names only; a value is never shown or logged.


def _store_refusal(e: Exception) -> Optional[CredentialError]:
    """A store's own refusal as a fixable CredentialError, or None for anything else."""
    from flow_sdk.builtin.credential_store import UnknownVault  # noqa: PLC0415
    from flow_sdk.secrets import StoreAccessDenied, StoreNeedsConnection  # noqa: PLC0415
    from flow_sdk.secrets.managers import UnknownSecretManager  # noqa: PLC0415

    if isinstance(e, UnknownVault):
        return CredentialError(str(e), code="unknown_vault")
    if isinstance(e, UnknownSecretManager):
        return CredentialError(str(e), code="unknown_secret_manager")
    from flow_sdk.secrets.errors import StoreToolMissing  # noqa: PLC0415

    if isinstance(e, StoreToolMissing):
        return CredentialError(f"the secret manager is not installed here: {e}", code="manager_missing")
    from flow_sdk.secrets.active import VaultSealed  # noqa: PLC0415

    if isinstance(e, VaultSealed):
        return CredentialError(str(e), code=VaultSealed.code)
    if isinstance(e, StoreNeedsConnection):
        return CredentialError(f"the secret manager needs a sign-in: {e}", code="needs_connection")
    if isinstance(e, StoreAccessDenied):
        return CredentialError(f"no access to the vault: {e}", code="denied")
    return None


@contextmanager
def store_errors():
    """Inside it, a store's own refusal surfaces as a fixable :class:`CredentialError`; anything else as it is."""
    try:
        yield
    except Exception as e:
        refusal = _store_refusal(e)
        if refusal is None:
            raise
        raise refusal from e


async def _project_of(project_id: str) -> "Project":
    project = await get_project(project_id)
    if project is None:
        raise CredentialError("project not found")
    return project


def _vault_specs(project: "Project") -> dict[str, Any]:
    from flow_sdk.builtin.credential_store import vaults_of  # noqa: PLC0415

    return vaults_of(project)


def _vault_spec(vaults: Mapping[str, Any], vault: str) -> Any:
    """``vault`` out of the project's ``vaults`` (:func:`_vault_specs`); a CredentialError when it has none by that name."""
    if not vaults:
        raise CredentialError("this project has no vault — set up a secret manager to share values", code="no_vault")
    if vault not in vaults:
        raise CredentialError(f"this project has no vault named {vault!r}", code="unknown_vault")
    return vaults[vault]


def _vault_store(vaults: Mapping[str, Any], vault: str):
    """The store ``vault`` names, from the manifest already read into ``vaults``."""
    from flow_sdk.secrets import managers  # noqa: PLC0415  (lazy: managers load assets)

    spec = _vault_spec(vaults, vault)
    with store_errors():
        return managers.store_for(spec)


async def _shared_credential(name: str, project_id: str) -> tuple["Project", "Credential", list[str]]:
    """The project, its credential ``name`` and the names of its stored vars."""
    project = await _project_of(project_id)
    spec = await credential_named(name, project)
    if spec is None:
        raise CredentialError(f"no credential named {name!r} in this project")
    stored = list(spec.stored_var_names())
    if not stored:
        raise CredentialError(f"{name} holds no values to share (a sign-in or a grant lives elsewhere)")
    return project, spec, stored


async def _write_refs(spec: "Credential", refs: dict[str, Any]) -> None:
    """Record ``{ENV_VAR: SecretRefSpec}`` in credential.json through the one save path."""
    manifest = _manifest_of(spec)
    manifest["vars"] = {
        var: {
            **v.model_dump(mode="json", exclude_defaults=True),
            **({"secret_ref": refs[var].model_dump(mode="json")} if var in refs else {}),
        }
        for var, v in spec.vars.items()
    }
    await save_credential(manifest=manifest, typeid=str(spec.typeid), require_setup=False)


async def publish(name: str, project_id: str, vault: str) -> dict[str, Any]:
    """Copy this computer's values of credential ``name`` into ``vault``: a variable lacking a
    ``secret_ref`` gets ``{vault, key: ENV_VAR}`` written into credential.json; one that has a ref is
    published to the vault its ref names. ``{published, not_here, vault}`` — names only. A variable
    with no value here is reported, never cleared in the vault."""
    from flow_sdk.builtin.credential_resolver import resolve_project_secrets  # noqa: PLC0415
    from flow_sdk.schema.data_spec.secret_vault_spec import SecretRefSpec  # noqa: PLC0415

    project, spec, stored = await _shared_credential(name, project_id)
    vaults = _vault_specs(project)
    _vault_spec(vaults, vault)
    new_refs = {var: SecretRefSpec(vault=vault, key=var) for var in stored if spec.vars[var].secret_ref is None}
    refs = {var: spec.vars[var].secret_ref or new_refs[var] for var in stored}
    mine = await resolve_project_secrets(project, only=stored, placement=await Placement.of(None))
    by_vault: dict[str, dict[str, Any]] = {}
    for var, value in mine.items():
        by_vault.setdefault(refs[var].vault, {})[refs[var].key] = value
    with store_errors():
        for vault_name, values in by_vault.items():
            async with vault_state.using(_vault_spec(vaults, vault_name)):
                await _vault_store(vaults, vault_name).save(
                    values, description=f"{spec.name} · {', '.join(sorted(values))}"
                )
    if new_refs:
        await _write_refs(spec, new_refs)
    return {"published": sorted(mine), "not_here": sorted(set(stored) - set(mine)), "vault": vault}


async def fetch(name: str, project_id: str) -> dict[str, Any]:
    """Fetch credential ``name``'s values from the vaults its variables' refs name into this computer's
    store (``.env.local`` by default — the same writer as ``flow credentials set``):
    ``{fetched, missing, denied: [vault], vaults}`` — names only. ``missing``: no ref, or the vault
    holds no value; ``denied``: vaults this person may not read (the rest are still fetched). A person asked for it
    (a page, a project's setup), so a locked vault's manager may ask them to unlock it."""
    project, spec, stored = await _shared_credential(name, project_id)
    groups: dict[str, dict[str, str]] = {}
    for var in stored:
        ref = spec.vars[var].secret_ref
        if ref is not None:
            groups.setdefault(ref.vault, {})[var] = ref.key
    if not groups:
        raise CredentialError(f"{name} names no vault for its values — publish them first", code="no_vault")
    vaults = _vault_specs(project)
    values: dict[str, str] = {}
    denied: list[str] = []
    for vault_name, keys in groups.items():
        try:
            async with vault_state.using(place := _vault_spec(vaults, vault_name)):
                held = await vault_state.read(place, list(keys.values()))
        except Exception as e:
            refusal = e if isinstance(e, CredentialError) else _store_refusal(e)
            if refusal is None:
                raise
            if refusal.code == "denied":
                denied.append(vault_name)
                continue
            raise refusal from e
        values.update({var: held[key].get_secret_value() for var, key in keys.items() if key in held})
    if values:
        await set_credential_values(str(spec.typeid), values, None)
        await _reverify_waiting_sources(spec.name, project)
    return {
        "fetched": sorted(values),
        "missing": sorted(set(stored) - set(values)),
        "denied": sorted(denied),
        "vaults": sorted(groups),
    }


async def vault_check(project_id: str, vault: str) -> dict[str, Any]:
    """Can this computer reach ``vault`` now (manager installed, signed in)? ``{vault, ready, reason}``."""
    from flow_sdk.secrets import managers  # noqa: PLC0415

    spec = _vault_spec(_vault_specs(await _project_of(project_id)), vault)
    try:
        async with vault_state.using(spec):
            ready = bool(await managers.run_check(spec))
        reason = "" if ready else f"the {spec.manager} secret manager is not installed or not signed in"
    except Exception as e:
        ready, reason = False, str(_store_refusal(e) or e)
    return {"vault": vault, "ready": ready, "reason": reason}


class VaultKeyAnswer(StrEnum):
    """Why :func:`vault_has` answers no (``""``: it holds the key)."""

    HELD = ""
    #: The vault is reachable and has no such key.
    NOT_FOUND = "not_found"
    #: The manager cannot be read from here: signed out, or the vault is sealed on this machine (opening it is the fix).
    NOT_SIGNED_IN = "not_signed_in"
    #: The project declares no vault by that name.
    UNKNOWN_VAULT = "unknown_vault"
    #: No key was named.
    NO_KEY = "no_key"


async def vault_has(project_id: str, vault: str, key: str) -> dict[str, Any]:
    """Does ``vault`` hold ``key``? ``{vault, key, found, reason}`` — ``reason`` (:class:`VaultKeyAnswer`) says why
    the answer is no. A sealed vault is refused before its manager is asked, which would prompt. Never a value."""
    from flow_sdk.secrets.active import read_open  # noqa: PLC0415

    def no(reason: VaultKeyAnswer, detail: str = "") -> dict[str, Any]:
        return {"vault": vault, "key": key, "found": False, "reason": reason.value, "detail": detail}

    if not key.strip():
        return no(VaultKeyAnswer.NO_KEY, "name the key to look for")
    vaults = _vault_specs(await _project_of(project_id))
    if vault not in vaults:
        return no(VaultKeyAnswer.UNKNOWN_VAULT, f"this project has no vault named {vault!r}")
    try:
        held = await read_open(vaults[vault], vault, [key])
    except Exception as e:
        refusal = e if isinstance(e, CredentialError) else _store_refusal(e)
        if refusal is None:
            raise
        return no(VaultKeyAnswer.NOT_SIGNED_IN, str(refusal))
    found = key in held
    return {
        "vault": vault,
        "key": key,
        "found": found,
        "reason": (VaultKeyAnswer.HELD if found else VaultKeyAnswer.NOT_FOUND).value,
    }


async def grant(project_id: str, vault: str, email: str) -> dict[str, Any]:
    """Give ``email`` read access to ``vault`` through its manager's own sharing: ``{vault, email}``."""
    from flow_sdk.secrets import managers  # noqa: PLC0415

    if not email.strip():
        raise CredentialError("grant needs the email of the person to give access")
    spec = _vault_spec(_vault_specs(await _project_of(project_id)), vault)
    with store_errors():
        async with vault_state.using(spec):
            await managers.run_grant(spec, email.strip())
    return {"vault": vault, "email": email.strip()}


def list_managers() -> list[dict[str, Any]]:
    """Every installed secret manager, as its ``secret_manager.json``."""
    from flow_sdk.secrets import managers  # noqa: PLC0415

    return [m.model_dump(mode="json") for m in managers.list_managers()]


async def list_vaults(project_id: str) -> dict[str, Any]:
    """The project's vaults: ``{vaults: {name: {manager, config}}, rows, global, active}`` — places, never values.
    ``rows``: each vault described (``ActiveVaultSpec``: title, usable here, default), the default first;
    ``global``: this instance's vault; ``active``: the one in use for the project. Runs no manager."""
    from flow_sdk.secrets import active  # noqa: PLC0415

    rows = active.project_vaults(await _project_of(project_id))
    shared, used = active.global_vault(), active.active_among(rows, pick=active.vault_pick(project_id))
    return {
        "vaults": {row.name: row.vault.model_dump(mode="json") for row in rows},
        "rows": [row.model_dump(mode="json") for row in rows],
        "global": shared.model_dump(mode="json") if shared is not None else None,
        "active": used.model_dump(mode="json") if used is not None else None,
    }


async def set_default_vault(project_id: str, name: str) -> dict[str, Any]:
    """Name the project's default vault ("" clears it: the first by name is the default again); answers :func:`list_vaults`."""
    from flow_sdk.assets.project_manifest import ManifestError, set_default_secret_vault  # noqa: PLC0415

    project = await _project_of(project_id)
    try:
        set_default_secret_vault(Path(project.fs_storage_mount_path), name)
    except ManifestError as e:
        raise CredentialError(str(e), code="unknown_vault") from e
    await project._reindex_manifest()
    vault_state.announce_changed()
    return await list_vaults(project_id)


async def set_vault_pick(project_id: str, name: str) -> dict[str, Any]:
    """The person's own vault for the project on this computer — a project vault's name, ``global``, or ""
    to go back to the project's default. Saved on this instance, never in the project; answers :func:`list_vaults`."""
    from flow_sdk.secrets import active  # noqa: PLC0415

    project = await _project_of(project_id)
    known = {row.name for row in active.project_vaults(project)} | {active.PICK_GLOBAL, ""}
    if name not in known:
        raise CredentialError(f"no vault named {name!r} in this project", code="unknown_vault")
    active.set_vault_pick(project.id, name)
    vault_state.announce_changed()
    return await list_vaults(project_id)


def set_global_vault(vault: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """Name (``{manager, config}``) or clear (None) this instance's vault — the one used where a project names
    none: ``{global}``."""
    from flow_sdk.schema.data_spec.secret_vault_spec import SecretVaultSpec  # noqa: PLC0415
    from flow_sdk.secrets import active  # noqa: PLC0415

    try:
        with store_errors():
            active.set_global_vault(SecretVaultSpec.model_validate(dict(vault)) if vault is not None else None)
    except ValidationError as e:
        raise CredentialError(str(e)) from e
    vault_state.announce_changed()
    shared = active.global_vault()
    return {"global": shared.model_dump(mode="json") if shared is not None else None}


async def active_vault(project_id: str = "", target: str = "") -> dict[str, Any]:
    """The vault ``target`` (a typeid; default: the project) uses — the most specific of entity, project and
    this instance: ``{active: ActiveVaultSpec | None, instructions}``. ``instructions``: that manager's own,
    for an agent. Runs no manager: places and names only."""
    from flow_sdk.secrets import managers  # noqa: PLC0415
    from flow_sdk.secrets.active import active_vault_of  # noqa: PLC0415

    if target:
        from flow_sdk.db.db_entity import DBEntity  # noqa: PLC0415

        entity = await DBEntity.get_by_typeid(target)
        if entity is None:
            raise CredentialError(f"{target} not found")
    else:
        entity = await get_project(project_id)
    used = await active_vault_of(entity)
    if used is None:
        return {"active": None, "instructions": ""}
    try:
        instructions = managers.instructions_for(used.vault, name=used.name)
    except managers.UnknownSecretManager:
        instructions = ""
    return {"active": used.model_dump(mode="json"), "instructions": instructions}


async def vault_read(project_id: str, names: list[str], given: Optional[Mapping[str, str]] = None) -> dict[str, Any]:
    """``names`` through :func:`load`: stored here for the project, else from the vault it is read from — the
    deployment's vault choice, else the person's pick here, else its credential's ``secret_ref``, else the
    project's active vault (``secrets.active``):
    ``{values: {NAME: value}}``. THE ONE verb that answers values — for `flow secrets run` alone, which hands them to one command's environment and saves nothing.
    ``given``: the values the command already has, compared with the vault's (``conflicts``, see :func:`load`).
    It is asked of the backend so that every read uses the backend's own access to the manager: 1Password
    grants its command line a sign-in per process session, and each agent command is a session of its own."""
    from flow_sdk.secrets.active import read_from_vault  # noqa: PLC0415
    from flow_sdk.secrets.errors import SecretStoreError  # noqa: PLC0415

    return await load(project_id, names, read=read_from_vault, error=SecretStoreError, compare=given or {})


_BY_ID: Any = object()


async def load(
    project_id: str,
    names: list[str],
    *,
    read: Any = None,
    error: Any = None,
    project: Any = _BY_ID,
    placement: Any = None,
    credential: str = "",
    strict: bool = True,
    pairs: Optional["CredentialPairs"] = None,
    compare: Optional[Mapping[str, str]] = None,
) -> dict[str, Any]:
    """``names``' values — THE one read of a Credential's values, for a command, a process and a data source
    alike: a connection's variable from its sign-in (the token, refreshed — ``token_for``); the rest from where
    they are stored for the reader (``placement``: its deployment's store, default this computer's), then the
    vault for what is still missing. ``{values, missing: [{name, why}]}`` — what is not there is named with its
    reason, never dropped in silence. ``project``: the reader's, already read (else by ``project_id``);
    ``pairs``: declarations already resolved by the caller, including inline ones.
    ``credential``: only that Credential's declarations; ``strict=False``: a vault that cannot answer names its
    variables missing instead of raising (a poll must not fail on it). ``compare``: values the caller already
    holds; also answers ``conflicts``, those of them and of the ones stored here that are not the vault's
    (:func:`_conflicts`). None: nothing is compared."""
    from flow_sdk.builtin.credential_resolver import (  # noqa: PLC0415
        credentials_in_scope,
        declare,
        resolve_project_secrets,
    )
    from flow_sdk.core.oauth import provider_registry  # noqa: PLC0415

    if read is None:
        from flow_sdk.secrets.active import read_from_vault as read  # noqa: PLC0415
    if error is None:
        from flow_sdk.secrets.errors import SecretStoreError as error  # noqa: PLC0415

    project = await get_project(project_id) if project is _BY_ID else project
    pairs = pairs if pairs is not None else await credentials_in_scope(project)
    if credential:
        pairs = [pair for pair in pairs if pair[0].name == credential]
    # A sign-in's variable is no stored one (``stored_var_names`` leaves it out): found on its Credential.
    signins = {n: v for spec, _ in pairs for n, v in (spec.vars or {}).items() if v.is_oauth}
    values: dict[str, str] = {}
    missing: list[dict[str, str]] = []
    stored = []
    for name in names:
        var = signins.get(name)
        if var is None:
            stored.append(name)
        elif token := await provider_registry.token_for(var.provider, group=var.group or ""):
            values[name] = token
        else:
            group = f" --group {var.group}" if var.group else ""
            missing.append({"name": name, "why": f"not connected: flow connections connect {var.provider}{group}"})
    used = dict(compare or {})
    declared = declare(pairs)
    if stored and pairs:
        # As a spawn reads them (``resolve_attached_secrets``): a variable the deployment points at a vault
        # comes from that vault, the rest from where they are stored.
        from flow_sdk.secrets.active import read_deployment_refs  # noqa: PLC0415

        here = await resolve_project_secrets(project, only=stored, declared=declared, placement=placement)
        chosen = await read_deployment_refs(project, stored, placement=placement, declared=declared)
        texts = {n: text for n, v in (here | chosen).items() if (text := v.get_secret_value().strip())}
        values.update(texts)
        used.update({n: text for n, text in texts.items() if n not in chosen})
        stored = [n for n in stored if n not in values]
    if stored:
        try:
            with store_errors():
                held = await read(stored, project)
        except (error, CredentialError) as e:
            if strict:
                raise e if isinstance(e, CredentialError) else CredentialError(str(e), code=e.code) from e
            return {"values": values, "missing": missing + [{"name": n, "why": str(e)} for n in stored]}
        values.update({name: value.get_secret_value() for name, value in held.items()})
        missing += [{"name": n, "why": "no value in the vault"} for n in stored if n not in held]
    out = {"values": values, "missing": missing}
    if compare is not None:
        out["conflicts"] = await _conflicts(used, project, declared)
    return out


async def _conflicts(used: Mapping[str, str], project: Any, declared: Mapping[str, Any]) -> list[dict[str, str]]:
    """Of ``used`` (``{NAME: the value here}``), those whose vault holds ANOTHER value: ``{name, vault, credential}``,
    never a value. ``credential``: the one pointing the variable at that vault, which `flow secrets fetch` and
    `publish` bring back in step; "" when none does. The same value in both places is no conflict."""
    from flow_sdk.secrets.active import held_in_vault  # noqa: PLC0415

    out = []
    for name, (vault, value) in (await held_in_vault(used, project, declared=declared)).items():
        if value.get_secret_value().strip() != used[name].strip():
            ref = declared[name].spec.vars[name].secret_ref if name in declared else None
            credential = declared[name].spec.name if ref is not None and ref.vault == vault else ""
            out.append({"name": name, "vault": vault, "credential": credential})
    return out


async def load_credential(name: str, project_id: str = "") -> dict[str, Any]:
    """``flow credentials load``: read, now, every variable Credential ``name`` gives a process here, and answer
    their NAMES — ``{name, loaded, missing: [{name, why}], conflicts, run}``, never a value. Nothing is kept: a command gets
    the values by running through ``run`` (``flow secrets run``), which reads them again, a token refreshed.
    Of several sign-in methods: the one status names (``satisfied_method``); none met, what that one lacks."""
    from flow_sdk.builtin.credential_status import _grant_key, oauth_states  # noqa: PLC0415
    from flow_sdk.schema.data_spec.credential_spec import satisfied_method  # noqa: PLC0415
    from flow_sdk.schema.data_spec.credential_status_spec import (  # noqa: PLC0415
        active_way,
        other_method_vars,
        way_order,
        ways,
    )

    project = await get_project(project_id)
    spec = await credential_named(name, project)
    if spec is None:
        raise CredentialError(f"no credential named {name!r} here")
    vars = spec.vars or {}
    grouped = ways(vars)
    got = await load(project_id, [n for n, var in vars.items() if not var.is_cli], project=project, compare={})
    held = set(got["values"])
    uncovered = None
    if spec.signin_methods:
        grants = await oauth_states([spec])

        def covered(need) -> bool:
            return grants.get(_grant_key(need.provider, need.scopes, need.group), ("missing", []))[0] == "connected"

        verdict = satisfied_method(spec, held, covered, spec.chosen)
        method, uncovered = verdict.method, verdict.connection
    else:  # a row from before sign-in methods: the either-or is on its variables
        method = active_way(vars, spec.chosen, held.__contains__, grouped) or next(iter(way_order(vars, grouped=grouped)), "")
    other = other_method_vars(grouped, method)
    # Another method's variable is not asked for, nor an optional one nobody gave.
    missing = [
        m for m in got["missing"]
        if m["name"] not in other and (vars[m["name"]].is_must or vars[m["name"]].is_one_of)
    ]
    if uncovered is not None:
        # Signed in without every scope the method needs: a token that the provider will refuse is not loaded.
        short = {n for n in grouped.get(method, []) if vars[n].is_oauth and n in held}
        group = f" --group {uncovered.group}" if uncovered.group else ""
        missing += [
            {"name": n, "why": f"signed in without every permission: flow connections connect {uncovered.provider}{group}"}
            for n in sorted(short)
        ]
        other |= short
    loaded = sorted(held - other)
    return {
        "name": name,
        "loaded": loaded,
        "missing": missing,
        "conflicts": [c for c in got["conflicts"] if c["name"] in loaded],
        "run": f"flow secrets run {','.join(loaded)} -- <command>" if loaded else "",
    }


async def _scoped_vault(project_id: str, vault: str, scope: str) -> tuple[str, Any]:
    """``(name, vault)`` for a vault named by where it was declared: this instance's for ``global``, the
    project's ``vault``, or — no name — the one in use for the project."""
    from flow_sdk.secrets import active  # noqa: PLC0415

    try:
        where = active.SecretScope(scope) if scope else active.SecretScope.PROJECT
    except ValueError:
        raise CredentialError(f"unknown scope {scope!r}; one of {', '.join(active.SecretScope)}") from None
    if where == active.SecretScope.GLOBAL or not vault:
        used = (
            active.global_vault()
            if where == active.SecretScope.GLOBAL
            else await active.active_vault_of(await get_project(project_id))
        )
        if used is None:
            raise CredentialError("no secret vault is set here or on this instance", code="no_vault")
        return used.name, used.vault
    return vault, _vault_spec(_vault_specs(await _project_of(project_id)), vault)


async def vault_link(project_id: str, vault: str, scope: str = "") -> dict[str, Any]:
    """Where ``vault`` opens in its manager's own screen: ``{vault, url}`` ("" when the manager has none)."""
    from flow_sdk.secrets import managers  # noqa: PLC0415

    name, spec = await _scoped_vault(project_id, vault, scope)
    with store_errors():
        return {"vault": name, "url": await managers.store_for(spec).open_url()}


async def vault_access(project_id: str, vault: str = "", scope: str = "", change: str = "") -> dict[str, Any]:
    """Is ``vault`` (default: the one in use) open on this computer — after ``change`` (``open`` / ``close`` /
    ``cancel``, which stops an open that runs) when one is asked: ``{vault, **VaultAccessSpec}``. A status runs
    nothing that prompts; an open may ask the person in the manager's own app or browser."""
    from flow_sdk.schema.data_spec.secret_vault_spec import AccessChange  # noqa: PLC0415

    name, spec = await _scoped_vault(project_id, vault, scope)
    try:
        asked = AccessChange(change) if change else None
    except ValueError:
        raise CredentialError(f"unknown access change {change!r}; one of {', '.join(AccessChange)}") from None
    with store_errors():
        access = await (vault_state.change_access(spec, asked) if asked else vault_state.access_of(spec))
    return {"vault": name, **access.model_dump(mode="json")}


async def set_vault(project_id: str, name: str, vault: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """Add/replace (``vault``) or remove (None) the project's vault ``name``; answers :func:`list_vaults`."""
    from flow_sdk.assets.project_manifest import ManifestError, set_secret_vault  # noqa: PLC0415

    if not name.strip():
        raise CredentialError("a vault needs a name")
    project = await _project_of(project_id)
    if vault is not None:
        await prepare_vault(vault)
    try:
        set_secret_vault(Path(project.fs_storage_mount_path), name.strip(), vault)
    except (ManifestError, KeyError, ValueError, LookupError) as e:
        raise CredentialError(str(e)) from e
    await project._reindex_manifest()
    vault_state.announce_changed()
    return await list_vaults(project_id)


# ── a vault that sets itself up, and the project's cloud project ────────────

#: This machine's default cloud project (``CloudLinkSpec``), used by a project that is not linked.
CLOUD_DEFAULT_PREF = "secrets.cloud_default"


async def prepare_vault(vault: Mapping[str, Any]) -> None:
    """Make the place ``vault`` names exist (its manager's ``prepare``) — before it is saved."""
    from flow_sdk.secrets import managers  # noqa: PLC0415

    with store_errors():
        async with vault_state.using(managers.vault_parts(vault)[0]):  # looking for the place can sign in
            await managers.prepare(vault)


async def cloud_link(project_id: str) -> dict[str, Any]:
    """``{link, default, effective}``: the project's cloud project, this machine's default, and the one in use."""
    from flow_sdk.assets.project_manifest import read_cloud_link  # noqa: PLC0415

    link = read_cloud_link(Path((await _project_of(project_id)).fs_storage_mount_path)) if project_id else None
    default = _cloud_default()
    used = link or default
    return {
        key: v.model_dump(mode="json") if v is not None else None
        for key, v in (("link", link), ("default", default), ("effective", used))
    }


def _cloud_default() -> Optional["CloudLinkSpec"]:
    from flow_sdk.preferences import read_instance_pref  # noqa: PLC0415
    from flow_sdk.schema.data_spec.project_manifest_spec import CloudLinkSpec  # noqa: PLC0415

    raw = read_instance_pref(CLOUD_DEFAULT_PREF, None)
    try:
        return CloudLinkSpec.model_validate(raw) if isinstance(raw, dict) else None
    except ValidationError:
        return None


async def set_cloud_link(
    project_id: str, link: Optional[Mapping[str, Any]], *, as_default: bool = False
) -> dict[str, Any]:
    """Link the project to a cloud project (None unlinks); ``as_default`` also makes it this machine's default."""
    from flow_sdk.assets.project_manifest import ManifestError  # noqa: PLC0415
    from flow_sdk.assets.project_manifest import set_cloud_link as write_link  # noqa: PLC0415
    from flow_sdk.preferences import write_instance_pref  # noqa: PLC0415

    project = await _project_of(project_id)
    try:
        spec = write_link(Path(project.fs_storage_mount_path), link)
    except (ManifestError, ValidationError, ValueError) as e:
        raise CredentialError(str(e)) from e
    if as_default and spec.cloud is not None:
        write_instance_pref(CLOUD_DEFAULT_PREF, spec.cloud.model_dump(mode="json"))
    await project._reindex_manifest()
    return await cloud_link(project_id)


async def discover_manager(manager: str, project_id: str = "") -> dict[str, Any]:
    """What ``manager`` finds on this machine and the vault it proposes for the project ("": the global vault).
    ``{discovery}``; null when the manager cannot set itself up (its config form is shown)."""
    from flow_sdk.secrets import managers  # noqa: PLC0415

    project = await _project_of(project_id) if project_id else None
    used = None
    if project is not None:
        from flow_sdk.assets.project_manifest import read_cloud_link  # noqa: PLC0415

        used = read_cloud_link(Path(project.fs_storage_mount_path)) or _cloud_default()
    with store_errors():
        async with vault_state.using(manager):
            found = await managers.discover(manager, project_name=project.name if project else "", cloud=used)
    return {"discovery": found.model_dump(mode="json") if found is not None else None}


async def sign_in_manager(manager: str) -> dict[str, Any]:
    """Sign this machine in to ``manager`` (it may ask in its app or browser): ``{ok, detail}``."""
    from flow_sdk.core import cloud_drivers  # noqa: PLC0415
    from flow_sdk.schema.data_spec.cloud_driver_spec import CloudAccess  # noqa: PLC0415
    from flow_sdk.secrets import managers  # noqa: PLC0415

    if cloud_drivers.known(cloud := managers.get_manager(manager).cloud_provider):  # one sign-in, the cloud's
        signed = await cloud_drivers.change_access(cloud, cloud_drivers.AccessChange.LOGIN)
        return {"ok": signed.state == CloudAccess.SIGNED_IN and not signed.detail, "detail": signed.detail}
    ok, detail = await vault_state.sign_in(manager)
    return {"ok": ok, "detail": detail}


async def install_manager(manager: str) -> dict[str, Any]:
    """Install ``manager``'s command line here: ``{ok, detail}``."""
    from flow_sdk.secrets.setup_wizard import install_manager as install  # noqa: PLC0415

    async with vault_state.using(manager):
        ok, detail = await install(manager)
    return {"ok": ok, "detail": detail}


async def cloud_projects(provider: str) -> dict[str, Any]:
    """``{discovery}`` — ``provider``'s projects, checked the way adding its vault is (CLI, sign-in, then the
    projects as ``choices``); None when no manager lists ``provider``."""
    from flow_sdk.secrets import managers  # noqa: PLC0415

    spec = managers.cloud_manager(provider)
    if spec is None:
        return {"discovery": None}
    with store_errors():
        # No project and no link: the store lists the projects instead of proposing one.
        async with vault_state.using(spec.name):
            found = await managers.discover(spec.name, project_name="", cloud=None)
    return {"discovery": found.model_dump(mode="json") if found else None}


# ── test: are the values GOOD, not only present ─────────────────────────────


def _scrubbed(text: str, values: list[str]) -> str:
    """``text`` with every value replaced — a provider's error may echo the key it refused."""
    for value in sorted((v for v in values if v), key=len, reverse=True):
        text = text.replace(value, "•••")
    return text


async def test_credential(name: str, project_id: str = "") -> dict[str, Any]:
    """Run credential ``name``'s ``test`` with this computer's values in its environment and its own folder as
    the working folder, record the answer on the row (``Credential.test_result``, this machine only) and
    return ``{name, has_test, state, detail, at}`` — ``state`` ``ok`` / ``invalid`` / ``error``, or
    ``untested`` when the credential declares no test. Values never leave: the detail is scrubbed."""
    project = await get_project(project_id) if project_id else None
    spec = await credential_named(name, project)
    if spec is None:
        raise CredentialError(f"no credential named {name!r} in this project or the user scope")
    return await test_credential_spec(spec, project)


def _vault_why(spec: "Credential", project: Optional["Project"]) -> str:
    """Why the first vault this credential points into cannot be read here, ending in the setup command; "" when
    none is known. Asks no manager (no unlock prompt): only whether its CLI is on this machine."""
    from flow_sdk.builtin.credential_store import vaults_of  # noqa: PLC0415
    from flow_sdk.secrets.setup_wizard import manager_missing_why  # noqa: PLC0415

    vaults = vaults_of(project)
    return next(
        (why for name in spec.vault_names() if name in vaults and (why := manager_missing_why(name, vaults[name]))), ""
    )


async def test_credential_spec(spec: "Credential", project: Optional["Project"]) -> dict[str, Any]:
    """:func:`test_credential` for a credential already in hand — what a secured transfer or a vault fetch runs
    right after the values land, so the sender learns they work there."""
    from datetime import datetime, timezone  # noqa: PLC0415

    from flow_sdk.builtin.credential_resolver import resolve_project_secrets  # noqa: PLC0415
    from flow_sdk.builtin.credential_status import run_check  # noqa: PLC0415
    from flow_sdk.schema.data_spec.credential_status_spec import CredentialTestResultSpec  # noqa: PLC0415

    test = spec.declared_test()
    if test is None:
        return {"name": spec.name, "has_test": False, "state": "untested", "detail": "", "at": ""}
    stored = set(spec.stored_var_names())
    values = await resolve_project_secrets(project, only=stored, placement=await Placement.of(None))
    plain = {k: v.get_secret_value() for k, v in values.items()}
    absent = stored - plain.keys()
    missing = [v for v in spec.required_var_names() if v in absent]
    if not missing and stored and not plain:
        # Not one stored value here (an optional key the vault could not hand over): the provider would only
        # answer "unauthorized" — say what is missing, and the vault fix when there is one.
        missing = sorted(absent)
    if missing:
        why = _vault_why(spec, project)
        state, detail = "error", f"no value here for {', '.join(missing)}" + (f" — {why}" if why else "")
    else:
        outcome, reason = await run_check(test, workdir=spec.folder or Path.home(), extra_env=plain)
        state, detail = {
            "ok": ("ok", ""),
            "no_command": ("error", "the test has no command for this computer"),
            "timeout": ("error", "the provider did not answer in time"),
            "not_installed": ("error", reason),
        }.get(outcome) or ("invalid", _scrubbed(reason, list(plain.values()))[:200] or "rejected")
    result = CredentialTestResultSpec(
        state=state, detail=detail, at=datetime.now(timezone.utc).isoformat(timespec="seconds")
    )
    await spec.record_test(result)
    return {"name": spec.name, "has_test": True, **result.model_dump(mode="json")}

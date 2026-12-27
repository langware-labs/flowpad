"""What a data source, and any list of dependencies, needs — as the requirements a person acts on. Names only,
never a value. The data-source layer's own: readiness (above it) asks here, and so does a source's Verify."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from flow_sdk.schema.data_spec.requirement_spec import (
    REQUIREMENT_CONNECTION,
    REQUIREMENT_CREDENTIAL,
    REQUIREMENT_FUNDING,
    REQUIREMENT_PERMISSION,
    REQUIREMENT_TOOL,
    REQUIREMENT_VARIABLE,
    RequirementSpec,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

    from flow_sdk.builtin.data_source import DataSource
    from flow_sdk.schema.data_spec.dependency_spec import DependencySpec


async def driver_of(provider: str) -> Any:
    """The loaded driver ``provider`` names (an authored driver's folder loads on first use); ``None`` when
    it cannot load: it needs nothing we can name."""
    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415

    try:
        return await DataDriver.find(provider or "")
    except Exception:  # noqa: BLE001
        return None


async def auth_of(source: "DataSource") -> Any:
    """``source``'s driver ``auth`` — its driver loaded first; ``None`` when the driver cannot load."""
    return source._auth() if await driver_of(source.provider or "") is not None else None


async def credential_sign_in(source: "DataSource") -> Optional[tuple[str, str, list[str]]]:
    """``(provider, group, scopes)`` of the connection sign-in offered by the Credential ``source``'s driver names
    (Gmail) — the declared one, else the shipped one (a source saved for Me of a driver that ships declared
    nothing). ``None`` when its driver names no Credential, or the Credential has no connection sign-in."""
    name = getattr(await auth_of(source), "credential", None)
    if not name or not isinstance(name, str):
        return None
    from flow_sdk.builtin.credential_resolver import credentials_in_scope  # noqa: PLC0415
    from flow_sdk.builtin.credential_service import template_named  # noqa: PLC0415
    from flow_sdk.ingest.credentials import credentials_project  # noqa: PLC0415

    declared = [spec for spec, _ in await credentials_in_scope(await credentials_project(source)) if spec.name == name]
    spec = declared[-1] if declared else await template_named(name)
    way = next((v for v in (getattr(spec, "vars", None) or {}).values() if v.is_oauth), None)
    return (str(way.provider).lower(), str(way.group or ""), list(way.scopes or [])) if way is not None else None


def connection_of(req: RequirementSpec) -> Optional[tuple[str, list[str]]]:
    """``(connection provider, scopes)`` a requirement is granted through, or ``None`` when no
    connection grants it (a credential, a variable, an API-key or IAM permission)."""
    from flow_sdk import permissions  # noqa: PLC0415

    if req.kind == REQUIREMENT_CONNECTION:
        return req.name, list(req.scopes)
    if req.kind == REQUIREMENT_PERMISSION:
        return permissions.oauth_grant(req.name)
    return None


async def requirements_of_dependencies(
    dependencies: "Iterable[DependencySpec]", project: Any = None, *, used_by: list[str], writes: bool = True,
    holds_rows: bool = False, derived: bool = True, known: Any = None,
) -> list[RequirementSpec]:
    """``dependencies`` as the requirements a person acts on: permissions, connections, credentials, variables,
    tools. ``writes``: whether the asset writes (a write-only permission or scope is asked only then).
    ``known``: ``(credentials in scope, shipped templates)`` the caller already read (either may be ``None``)."""
    from flow_sdk import permissions  # noqa: PLC0415
    from flow_sdk.schema.data_spec.credential_spec import CredentialSpec  # noqa: PLC0415

    out: list[RequirementSpec] = []
    names: list[str] = []
    for dep in dependencies:
        common = {"why": dep.why, "derived": derived, "used_by": used_by, "optional": dep.optional}
        conn = dep.connection
        group = conn.group if conn else ""
        asked = []
        for name in dep.permissions:
            mapping = permissions.mapping(name)
            if mapping and ((mapping.writes and not writes) or (mapping.rows and not holds_rows)):
                continue
            asked.append(mapping)
            out.append(RequirementSpec(
                kind=REQUIREMENT_PERMISSION, name=name, group=group,
                **{**common, "why": mapping.why if mapping else dep.why},
            ))
        if conn:
            # Named permissions account for their own scopes. Keep any other scopes the connection declares.
            covered = {s for mapping in asked if mapping for s in mapping.oauth_scopes}
            scopes = [*conn.scopes, *(conn.write_scopes if writes else []), *(conn.row_scopes if holds_rows else [])]
            extra = [s for s in dict.fromkeys(scopes) if s not in covered]
            if extra or not asked:
                out.append(RequirementSpec(
                    kind=REQUIREMENT_CONNECTION, name=conn.provider, group=group, scopes=extra, **common
                ))
        elif asked:
            continue
        elif isinstance(dep.credential, str):
            out.append(RequirementSpec(
                kind=REQUIREMENT_CREDENTIAL, name=dep.credential, vars=list(dep.vars.values()), hub_made=dep.hub_made,
                **common,
            ))
        elif isinstance(dep.credential, CredentialSpec):
            names += list(dep.vars) or list(dep.credential.vars)
        elif dep.kind in (REQUIREMENT_TOOL, REQUIREMENT_FUNDING) and isinstance(dep.match, str):
            out.append(RequirementSpec(kind=dep.kind, name=dep.match, **common))
    if names:
        from flow_sdk.builtin.credential_service import credential_for_need  # noqa: PLC0415

        pairs, templates = known or (None, None)
        owner = {
            var: str(spec.name)
            for var, spec in (await credential_for_need(names, project, pairs=pairs, templates=templates)).items()
        }
        by_credential: dict[str, list[str]] = {}
        for name in names:
            if name in owner:
                by_credential.setdefault(owner[name], []).append(name)
            else:
                out.append(RequirementSpec(kind=REQUIREMENT_VARIABLE, name=name, derived=derived, used_by=used_by))
        out += [
            RequirementSpec(kind=REQUIREMENT_CREDENTIAL, name=cred, vars=vars_, derived=derived, used_by=used_by)
            for cred, vars_ in by_credential.items()
        ]
    return out


async def requirements_of_source(
    source: "DataSource", project: Any = None, *, known: Any = None
) -> list[RequirementSpec]:
    """What one data source needs: its one dependency shape (``declared_dependencies``: the driver's needs,
    then the source's own) as requirements."""
    from flow_sdk.dependencies.declared import declared_dependencies  # noqa: PLC0415

    driver = await driver_of(source.provider or "")
    if driver is None:
        return []
    deps = declared_dependencies(source, driver=driver).values()
    writes = not getattr(source, "read_only", False)
    has_row_scopes = any(d.connection and d.connection.row_scopes for d in deps)
    rows = writes and has_row_scopes and bool(await source.datasets())
    return await requirements_of_dependencies(
        deps, project, known=known, used_by=[str(source.name or source.id)], writes=writes, holds_rows=rows,
    )


async def required_grants(source: "DataSource", provider: str, group: str) -> list[tuple[RequirementSpec, list[str]]]:
    """What this source's sign-in must cover, with the reason for each set of scopes."""
    grants = []
    for req in await requirements_of_source(source):
        if req.optional or req.group != group:
            continue
        if (grant := connection_of(req)) and grant[0] == provider:
            grants.append((req, grant[1]))
    return grants


async def source_sign_in(source: "DataSource") -> Optional[RequirementSpec]:
    """The connection used to read this source, for setup and consent alike."""
    auth = await auth_of(source)
    if auth and auth.connector:
        provider, group = auth.connector, auth.group
        grants = await required_grants(source, provider, group)
        if not grants:
            return None
        scopes = list(dict.fromkeys(s for _, wanted in grants for s in wanted))
    elif auth and auth.credential and (way := await credential_sign_in(source)):
        provider, group, scopes = way
    else:
        return None
    return RequirementSpec(kind=REQUIREMENT_CONNECTION, name=provider, group=group, scopes=scopes)

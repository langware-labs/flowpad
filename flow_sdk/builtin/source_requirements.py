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

    from flow_sdk.builtin.credential import Credential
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


async def credential_of(source: "DataSource", driver: Any) -> Optional["Credential"]:
    """The effective sign-in declaration, including a shipped template before anything is saved."""
    from flow_sdk.dependencies.declared import sign_in_of  # noqa: PLC0415
    from flow_sdk.ingest.credentials import source_credential  # noqa: PLC0415

    dep = sign_in_of(driver, source)
    if dep is None or not (isinstance(dep.credential, str) or dep.inline_credential):
        return None
    _, spec, _ = await source_credential(dep, source)
    return spec


async def credential_sign_in(source: "DataSource") -> Optional[tuple[str, str, list[str]]]:
    """The connection the source asks consent for, if its method uses one."""
    spec = await credential_of(source, await driver_of(source.provider or ""))
    if spec is None:
        return None
    chosen = spec.chosen
    way = next((v for v in spec.vars.values() if v.is_oauth and (not chosen or v.way == chosen)), None)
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
    plain: list[RequirementSpec] = []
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
        elif dep.credential is not None:
            inline = dep.credential if isinstance(dep.credential, CredentialSpec) else None
            names = list(dep.vars.values())
            if inline and not names:
                names = [name for name, var in inline.vars.items() if var.holds_value]
            req = RequirementSpec(
                kind=REQUIREMENT_CREDENTIAL, name=inline.name if inline else dep.credential, vars=names,
                inline=inline, hub_made=dep.hub_made, **common,
            )
            if inline and not dep.inline_credential:  # Plain env and machine keys can belong to an existing Credential.
                plain.append(req)
            else:
                out.append(req)
        elif dep.kind in (REQUIREMENT_TOOL, REQUIREMENT_FUNDING) and isinstance(dep.match, str):
            out.append(RequirementSpec(kind=dep.kind, name=dep.match, **common))
    if plain:
        from flow_sdk.builtin.credential_service import credential_for_need  # noqa: PLC0415

        pairs, templates = known or (None, None)
        owner = await credential_for_need(
            (var for req in plain for var in req.vars), project, pairs=pairs, templates=templates
        )
        for req in plain:
            if req.optional and not any(name in owner for name in req.vars):
                out.append(req)
                continue
            by_credential: dict[str, list[str]] = {}
            for name in req.vars:
                if name in owner:
                    by_credential.setdefault(owner[name].name, []).append(name)
                else:
                    out.append(req.model_copy(update={
                        "kind": REQUIREMENT_VARIABLE, "name": name, "vars": [], "inline": None,
                    }))
            out += [
                req.model_copy(update={"name": cred, "vars": vars_, "inline": None})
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

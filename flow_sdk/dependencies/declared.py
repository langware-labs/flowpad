"""What an asset needs, read into the one shape (:class:`DependencySpec`) whatever it was written as.

The older shape still in driver files — ``auth`` and ``permissions`` — is read here, once, so every
reader asks one function (:func:`declared_dependencies`) and gets one shape back. Pure: no DB, no
network; which asset satisfies an entry is the resolver's question.
"""

from __future__ import annotations

from typing import Any, Iterable

from flow_sdk.schema.data_spec.connection_need_spec import ConnectionNeedSpec
from flow_sdk.schema.data_spec.credential_contract import is_valid_env_var
from flow_sdk.schema.data_spec.credential_spec import CURRENT_SCHEMA, CredentialSpec, env_name
from flow_sdk.schema.data_spec.dependency_spec import DependencySpec, DependentSpec
from flow_sdk.schema.data_spec.permission_spec import (
    MECHANISM_API_KEY,
    MECHANISM_IAM,
    MECHANISM_OAUTH,
    provider_of,
)

#: The vault a machine secret is read from (``ingest/credentials._machine_secret``).
MACHINE_VAULT = "machine"


def _env_name(name: str) -> str:
    return name if is_valid_env_var(name) else env_name(name)


def _values(name: str, names: Iterable[str], why: str = "") -> CredentialSpec:
    """An inline Credential of plain values, one variable per name (a secret name keeps its own as label)."""
    names = [n for n in dict.fromkeys(names) if n]
    return CredentialSpec(
        name=name, needed_for=why, schema=CURRENT_SCHEMA,
        vars={_env_name(n): ({"label": n} if _env_name(n) != n else {}) for n in names},
    )


def _secrets(name: str, secrets: dict[str, str]) -> CredentialSpec:
    """An inline Credential of machine secrets: each variable names the machine secret it falls back to."""
    return CredentialSpec(name=name, schema=CURRENT_SCHEMA, vars={
        _env_name(secret or key): (
            {"label": secret, "secret_ref": {"vault": MACHINE_VAULT, "key": secret}} if secret else {"label": key}
        )
        for key, secret in secrets.items()
    })


def sign_in_of(driver: Any, source: Any = None) -> DependencySpec | None:
    """The entry a source of ``driver`` signs in with — what its code is handed (``ingest/credentials``): the
    driver's first, or ``source``'s own entry of the same name (another Credential, or other variable names for
    the same keys)."""
    if getattr(driver, "auth", None) is None:
        return None
    key, dep = next(iter(of_driver(driver).items()), ("", None))
    own = getattr(source, "dependencies", None)
    if dep is not None and isinstance(own, dict) and key in own:
        return DependencySpec.of(own[key])
    return dep


def _merge_connection(
    out: dict, provider: str, *, group: str = "", scopes=(), write_scopes=(), row_scopes=(), permission: str = ""
) -> None:
    key = next(  # the entry the driver declared for this connection, else a new one
        (k for k, d in out.items() if d.connection is not None and (d.connection.provider, d.connection.group) == (provider, group)),
        f"connection.{provider}" + (f".{group}" if group else ""),
    )
    have = out.get(key)
    if have is None:
        have = DependencySpec(connection=ConnectionNeedSpec(provider=provider, group=group))
    conn = have.connection
    out[key] = have.model_copy(update={
        "connection": conn.model_copy(update={
            "scopes": list(dict.fromkeys([*conn.scopes, *scopes])),
            "write_scopes": list(dict.fromkeys([*conn.write_scopes, *write_scopes])),
            "row_scopes": list(dict.fromkeys([*conn.row_scopes, *row_scopes])),
        }),
        "permissions": list(dict.fromkeys([*have.permissions, *([permission] if permission else [])])),
    })


def dependencies_of_auth(auth: Any, *, name: str = "driver") -> dict[str, dict]:
    """An older ``auth`` (an ``AuthSpec`` or its dict) as the ``dependencies`` a driver now declares, as written
    in ``data_driver.json`` — what the refusal of an ``auth`` names, and what to write instead."""
    from types import SimpleNamespace  # noqa: PLC0415

    from flow_sdk.schema.data_spec.data_driver_spec import AuthSpec  # noqa: PLC0415

    deps = of_driver(SimpleNamespace(name=name, auth=AuthSpec.model_validate(auth), permissions={}))
    return {key: dep.model_dump(mode="json", by_alias=True, exclude_defaults=True) for key, dep in deps.items()}


def of_driver(driver: Any) -> dict[str, DependencySpec]:
    """A ``DataDriverSpec``: every entry of its ``dependencies`` as written (each with its optional mark; the
    first is the one its sources sign in with), else its older ``auth``; then its ``permissions``."""
    out: dict[str, DependencySpec] = {}
    auth, name = getattr(driver, "auth", None), getattr(driver, "name", "") or "driver"
    own = getattr(driver, "dependencies", None)
    if isinstance(own, dict) and own:
        out.update({key: DependencySpec.of(dep) for key, dep in own.items()})
    elif auth is not None:  # FIRST: the entry the source signs in with (``sign_in_of``)
        if auth.connector:
            _merge_connection(out, auth.connector, group=auth.group, scopes=auth.scopes)
        elif auth.credential:
            out[auth.credential] = DependencySpec(credential=auth.credential, vars=dict(auth.vars))
        elif auth.env:
            out[f"{name}-env"] = DependencySpec(
                credential=_values(f"{name}-env", auth.env), vars={n: n for n in auth.env}
            )
        elif auth.secrets:
            out[f"{name}-secrets"] = DependencySpec(credential=_secrets(f"{name}-secrets", auth.secrets), vars={
                key: _env_name(secret or key) for key, secret in auth.secrets.items()
            })
    keys: list[str] = []
    for permission, mapping in (getattr(driver, "permissions", None) or {}).items():
        if mapping.mechanism == MECHANISM_OAUTH:
            provider = mapping.connector or (auth.connector if auth and auth.connector else provider_of(permission))
            group = auth.group if auth and auth.connector == provider else ""
            scopes = list(mapping.oauth_scopes)
            if mapping.rows:  # asked only for a dataset's rows: never a permission a source itself is asked
                _merge_connection(out, provider, group=group, row_scopes=scopes)
                continue
            _merge_connection(
                out, provider, group=group, permission=permission,
                scopes=[] if mapping.writes else scopes, write_scopes=scopes if mapping.writes else [],
            )
        elif mapping.mechanism == MECHANISM_API_KEY and mapping.api_key:
            keys.append((permission, mapping.api_key))
        elif mapping.mechanism == MECHANISM_IAM:
            raise ValueError(f"{permission}: an IAM grant has no dependency form yet — declare it as a credential")
    for key, dep in out.items():  # a scope only a write permission names is asked only for writing
        if (conn := dep.connection) is not None and dep.permissions:
            read = {s for p in dep.permissions if (m := driver.permissions.get(p)) and not m.writes for s in m.oauth_scopes}
            out[key] = dep.model_copy(update={"connection": conn.model_copy(update={
                "scopes": [s for s in conn.scopes if s in read or s not in conn.write_scopes],
            })})
    declared = {v for d in out.values() if isinstance(d.credential, CredentialSpec) for v in d.credential.vars}
    if auth is not None and auth.credential:
        declared |= set(auth.vars.values())
    if keys:
        out[f"{name}-keys"] = DependencySpec(
            credential=_values(f"{name}-keys", [k for _, k in keys if k not in declared] or [k for _, k in keys]),
            permissions=[p for p, _ in keys],
        )
    return out


def declared_dependencies(spec: Any, *, driver: Any = None) -> dict[str, DependencySpec]:
    """Everything ``spec`` needs, in the one shape: what it declares in ``dependencies`` (a flow.json
    or a :class:`DependentSpec` document), plus what its older fields say. A data source also takes
    its ``driver``'s. A name declared in ``dependencies`` wins over one read from an older field."""
    out: dict[str, DependencySpec] = {}
    if driver is not None:
        out.update(of_driver(driver))
    if hasattr(spec, "permissions"):
        out.update(of_driver(spec))
    if hasattr(spec, "declared"):
        out.update(spec.declared())
    elif isinstance(spec, DependentSpec) or isinstance(getattr(spec, "dependencies", None), dict):
        out.update(spec.dependencies or {})
    return out


__all__ = ["MACHINE_VAULT", "declared_dependencies", "dependencies_of_auth", "of_driver", "sign_in_of"]

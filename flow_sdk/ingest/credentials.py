"""The one credential resolver: a driver's sign-in dependency and a ``DataSource`` row → ``ResolvedSecrets``.

A source never reads the environment, the secret store or the connection store itself; it declares
in its manifest which of three shapes it reads with, and the application resolves that shape here.
A row may BIND where it reads from (``DataSource.set_secret_store`` / ``set_connection``); what is
bound is what it uses, and the binding is saved on the row so every background path sees it.

* ``connector`` — the bound connection's provider, else the manifest's. Its APP token first when
  the provider issues one (Slack's bot). The app is who a message source should be: it posts as
  whoever the token is, and an inbound message from the human reads as a stranger's — the thing
  that makes a reply addressable — only when we are NOT that human. The user token is the fallback,
  so an instance connected before the app half existed keeps working, degraded rather than broken.
* ``env`` — variable names, loaded from the bound store; unbound, from the row's own project, then the
  default store (the current project's ``.env.local``), then the process environment for any still missing.
* ``secrets`` — ``{value key: machine secret name}``, loaded by value key from the bound (or
  default) store; otherwise the named machine secret. A config is value-free: never read here.
* ``credential`` + ``vars`` — ``{value key: env var}`` of a named Credential, resolved for the
  row's owner the way a worker process resolves its secrets (the owning agent's project over the
  user scope), where the deployment that answers the row keeps them.
"""
from __future__ import annotations

import hashlib
import logging
import os
from typing import Any, Optional

from pydantic import SecretStr

from flow_sdk.sources.credentials import AuthShape, ResolvedSecrets

logger = logging.getLogger(__name__)


async def resolve_credentials(driver: Any, row: Any) -> ResolvedSecrets:
    """What a source of ``driver`` (its manifest) reads with: the entry it signs in with, from its one
    dependency shape (``declared_dependencies.sign_in_of``)."""
    from flow_sdk.dependencies.declared import sign_in_of  # noqa: PLC0415

    dep = sign_in_of(driver, row) if driver is not None else None
    if dep is None:
        return ResolvedSecrets()
    if (conn := dep.connection) is not None:
        from flow_sdk.core.oauth.provider_registry import app_credentials_name  # noqa: PLC0415

        provider = str(getattr(row, "connection", "") or "") or conn.provider
        # A connector source acts as the app when its provider issues one beside the person (Slack's bot).
        return await _connector(provider, conn.group, _account(row), first=app_credentials_name(provider))
    if isinstance(dep.credential, str):
        return await _declared(dep.credential, dep.vars, row)
    variables = dep.credential.vars
    stored = await _stored_values(row, list(dep.vars))
    machine = {key: ref.key for key, env in dep.vars.items() if (ref := variables[env].secret_ref) is not None}
    if all(key == env for key, env in dep.vars.items()) and not machine:  # plain variables, by name
        values = {
            name: SecretStr(value)
            for name in dep.vars
            if (value := stored.get(name) or str(os.environ.get(name) or "").strip())
        }
        return ResolvedSecrets(shape=AuthShape.ENV, values=values) if values else ResolvedSecrets()
    values = {}
    for key in dep.vars:
        if value := stored.get(key) or (_machine_secret(machine[key]) if key in machine else ""):
            values[key] = SecretStr(value)
    return ResolvedSecrets(shape=AuthShape.SECRETS, values=values) if values else ResolvedSecrets()


async def _declared(credential: str, keys: dict[str, str], row: Any) -> ResolvedSecrets:
    from flow_sdk.builtin.credential_resolver import credentials_in_scope, placement_for_source  # noqa: PLC0415
    from flow_sdk.builtin.credential_service import load, template_named  # noqa: PLC0415
    from flow_sdk.schema.data_spec.credential_status_spec import other_method_vars, ways  # noqa: PLC0415

    project = await credentials_project(row)
    # User first, then project. The shipped template supplies the methods when neither declared it.
    specs = [spec for spec, _ in await credentials_in_scope(project) if spec.name == credential]
    spec = specs[-1] if specs else await template_named(credential)
    grouped = ways(spec.vars or {}) if spec else {}
    chosen = spec.chosen if spec else ""
    # With an explicit choice we can exclude other methods before asking any store.
    excluded = other_method_vars(grouped, chosen) if chosen else set()
    wanted = [var for var in keys.values() if var not in excluded]
    # A store the row is bound to answers first (``DataSource.set_secret_store``): what is bound is what it uses.
    bound = await _stored_values(row, wanted) if getattr(row, "secret_store", None) else {}
    # Resolve grants separately in _way, with the source's account and required scopes.
    signins = {n for declaration in specs for n, v in (declaration.vars or {}).items() if v.is_oauth}
    rest = [var for var in wanted if var not in bound and var not in signins]
    loaded = (await load(
        "", rest, project=project, placement=await placement_for_source(row), credential=credential, strict=False
    ))["values"] if specs and rest else {}
    held = loaded | bound
    choice, grant = await _way(spec, grouped, set(held), _account(row)) if grouped else ("", None)
    if grouped and not chosen:
        excluded = other_method_vars(grouped, choice)
    values = {key: SecretStr(held[var]) for key, var in keys.items() if var not in excluded and held.get(var)}
    if not values and grant is None:
        return ResolvedSecrets()
    return ResolvedSecrets(
        shape=AuthShape.SECRETS, values=values, choice=choice,
        token=grant.token if grant else None, identity=grant.identity if grant else "",
        connection=grant.connection if grant else None,
    )


def _account(row: Any) -> str:
    """The account the source was bound to (``DataSource.set_connection_account``); "" — the first signed in."""
    return str(getattr(row, "connection_account", "") or "")


async def _way(
    spec: Any, grouped: dict[str, list[str]], held: set[str], account: str
) -> tuple[str, Optional[ResolvedSecrets]]:
    """Which way of ``spec``'s ONE_OF group the source is handed (``way_order``: the chosen one, else the first
    whose every member is there), and the grant when that way is a sign-in — resolved through the connection
    exactly as a ``connector`` source's is (its token, and who signed in). ``""`` when none is there."""
    from flow_sdk.schema.data_spec.credential_status_spec import way_order  # noqa: PLC0415

    vars = spec.vars or {}
    chosen = spec.chosen
    for way in way_order(vars, chosen, grouped):
        oauth = next((vars[m] for m in grouped[way] if vars[m].is_oauth), None)
        if oauth is not None:
            # A token held for the provider is not enough: it must carry this way's scopes (a Drive grant
            # cannot read mail). Unknown grants (never recorded) are taken as covering, as before.
            grant = await _connector(oauth.provider, oauth.group, account)
            if grant.token is not None and await _covers(oauth, account):
                identity = await _identity(oauth.provider, grant.token.get_secret_value(), oauth.group, account)
                return way, grant.model_copy(update={"identity": identity})
        elif way == chosen or all(m in held for m in grouped[way]):
            return way, None
    return chosen, None


async def owner_project(row: Any) -> Any:
    """The owning agent's project, else the row's own; None (the user scope alone) for a row with neither, or for an agent
    shipped in a system project: that project is the SDK's own read-only content (its credential
    folders ARE the shipped templates), so a setup step declaring there collided with the template
    ("a credential named 'whatsapp' already exists") and nothing it learned could be kept."""
    from flow_sdk.builtin.project import Project  # noqa: PLC0415
    from flow_sdk.stream_inbox.projection import owning_agent  # noqa: PLC0415

    # No owning agent (a source a person added): the project the row was created in — where its setup stores values.
    project_id = str(getattr(await owning_agent(row), "project_id", "") or getattr(row, "project_id", "") or "")
    project = await Project.get_by_id(project_id) if project_id else None
    return None if project is not None and getattr(project, "system", False) else project


async def credentials_project(row: Any) -> Any:
    """The project ``row`` reads its values from: whose it is (``owner_project``), else the one its driver is installed
    in. A channel saved for Me is nobody's project's, but the Credential its driver brought is that project's."""
    from flow_sdk.builtin.asset_publishing import owning_project  # noqa: PLC0415
    from flow_sdk.builtin.data_driver import DataDriver  # noqa: PLC0415

    if (project := await owner_project(row)) is not None:
        return project
    name = str(getattr(row, "provider", "") or "")
    if (driver := DataDriver.loaded(name)) is not None and driver.shipped:
        return None
    installed = await DataDriver.get_one({"name": name}) if name else None
    return await owning_project(installed) if installed is not None else None


async def _stored_values(row: Any, names: list[str]) -> dict[str, str]:
    """``names`` from the row's bound store; unbound, each from the project it reads from (``credentials_project``), else
    from the default store. A store that cannot answer (no current project, an unreadable file) holds
    nothing; only its type is logged."""
    from flow_sdk.builtin.credential_store import project_scope  # noqa: PLC0415
    from flow_sdk.secrets import NoCurrentProject, SecretStore, load_all  # noqa: PLC0415

    if not names:
        return {}
    if ref := getattr(row, "secret_store", None):
        stores = [SecretStore.from_ref(ref)]
    else:
        own = await credentials_project(row)
        stores = [SecretStore.from_ref(project_scope(own).env_file_ref())] if own is not None else []
        try:
            stores.append(await SecretStore.get())
        except NoCurrentProject:
            pass
    held: dict[str, str] = {}
    for loaded in reversed(await load_all([(store, names) for store in stores])):  # the first store wins
        held |= {name: text for name, value in loaded.items() if (text := value.get_secret_value().strip())}
    return held


async def _covers(oauth: Any, account: str = "") -> bool:
    """Whether the provider's held grant carries every scope ``oauth`` (a credential's sign-in way) needs."""
    from flow_sdk.core.oauth.provider_registry import missing_granted  # noqa: PLC0415

    scopes = list(getattr(oauth, "scopes", None) or [])
    return not await missing_granted(oauth.provider, scopes, group=oauth.group, account=account)


async def _connector(
    provider: str, group: str = "", account: str = "", *, first: Optional[str] = None
) -> ResolvedSecrets:
    """The provider's grant: a scope group's token (of ``account``, when the source is bound to one), else
    ``first`` when it is held (a named token the caller wants before the person's — a connector source's app
    token), else the person's own."""
    from flow_sdk.core.oauth.provider_registry import token_for  # noqa: PLC0415
    from flow_sdk.schema.data_spec.connection_need_spec import ConnectionRef  # noqa: PLC0415

    app = await token_for(provider, name=first) if first and not (group or account) else None
    token = app or await token_for(provider, group=group, account=account)
    if not token:
        return ResolvedSecrets()
    # The person's own token says which connection it is; the provider's app token is nobody's account.
    ref = None if app else ConnectionRef(provider=provider, group=group, account=account)
    return ResolvedSecrets(shape=AuthShape.CONNECTOR, token=SecretStr(token), connection=ref)


async def _identity(provider: str, token: str, group: str = "", account: str = "") -> str:
    """Who ``provider``'s grant (``group``: that scope group's own) acts as: what the stored grant says, else
    what its test answers. ``""`` when neither can tell."""
    from flow_sdk.core.oauth.provider_probe import identity_from_credential  # noqa: PLC0415
    from flow_sdk.core.oauth.provider_registry import credential_for  # noqa: PLC0415

    try:
        stored = identity_from_credential(await credential_for(provider, group=group, account=account))
    except Exception:  # noqa: BLE001 — no identity is a missing nicety, never a failed resolve
        stored = None
    return stored or await _probed_identity(provider, token, group, account)


#: Who each grant acts as, by ``(provider, group, account)`` — ``(token digest, identity, until)``, the latest token only.
#: The test is a network call and a poll resolves credentials every round; a failed one is kept for
#: ``_FAILED_PROBE_TTL_S`` too, so an unreachable provider costs one timeout per window, not one per round.
_IDENTITIES: dict[tuple[str, str, str], tuple[str, str, float]] = {}
_FAILED_PROBE_TTL_S = 300.0


async def _probed_identity(provider: str, token: str, group: str = "", account: str = "") -> str:
    import time  # noqa: PLC0415

    from flow_sdk.core.oauth.provider_probe import connection_answer  # noqa: PLC0415

    key = (provider, group, account)
    digest = hashlib.sha256(token.encode()).hexdigest()
    cached = _IDENTITIES.get(key)
    if cached is not None and cached[0] == digest and time.monotonic() < cached[2]:
        return cached[1]
    try:
        answer = await connection_answer(provider, group=group, account=account)
    except Exception:  # noqa: BLE001 — no identity is a missing nicety, never a failed resolve
        answer = {}
    if answer.get("ok") is True:
        identity = str(answer.get("identity") or "")
        _IDENTITIES[key] = (digest, identity, float("inf"))
        return identity
    # Not reached (or refused): asked again after the window — the provider may answer then.
    _IDENTITIES[key] = (digest, "", time.monotonic() + _FAILED_PROBE_TTL_S)
    return ""


def _machine_secret(name: str) -> str:
    try:
        from flow_sdk.cli.auth.secrets import read_secret  # noqa: PLC0415

        return str(read_secret(name) or "").strip()
    except Exception:  # noqa: BLE001 — a locked or absent store is "no key", not a crash
        return ""


__all__ = ["resolve_credentials"]

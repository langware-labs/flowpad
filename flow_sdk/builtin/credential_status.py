"""The value-free status of every credential a project (and the user) declares,
at one deployment (default: this computer).

Reads each store once: one env-file listing and one git probe per scope root,
one vault listing, and one name listing per remote store a variable lives in.
Values are never read.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Optional, Sequence

from flow_sdk.builtin.credential_files import credential_file
from flow_sdk.builtin.credential_resolver import (
    credentials_in_scope,
    declare,
    known_deployments,
    placement_for_deployment,
)
from flow_sdk.builtin.credential_store import CredentialScope, project_scope, secret_store_ref, user_scope
from flow_sdk.schema.data_spec.credential_contract import (
    VALUE_STORE_ENV,
    VALUE_STORE_VAULT,
    CredentialRequirement,
    CredentialVarKind,
    vault_name,
)
from flow_sdk.schema.data_spec.credential_status_spec import (
    CredentialMethodSpec,
    CredentialsStatusSpec,
    CredentialStatusRowSpec,
    CredentialVarStatusSpec,
    DeploymentChoiceSpec,
    DetectedKeySpec,
    EnvFallbackStatusSpec,
    ScopeFileStatusSpec,
    group_held,
)
from flow_sdk.schema.data_spec.deployment_secrets_spec import LOCAL_STORE_TYPES, store_word

if TYPE_CHECKING:
    from flow_sdk.builtin.credential import Credential
    from flow_sdk.builtin.project import Project
    from flow_sdk.schema.data_spec.credential_spec import CredentialSpec
    from flow_sdk.secrets import SecretStoreRef


def _vault_names() -> tuple[bool, set[str]]:
    from flow_sdk.cli.auth.secrets import get_secrets, is_secrets_enabled  # noqa: PLC0415

    try:
        enabled = is_secrets_enabled()
    except Exception:  # noqa: BLE001
        enabled = False
    try:
        names = {str(row.get("name") or "") for row in get_secrets()}
    except Exception:  # noqa: BLE001
        names = set()
    return enabled, names


def _file_status(scope: CredentialScope, environment: str) -> tuple[ScopeFileStatusSpec, set[str]]:
    """The scope's written env file — with the files it falls back to, as ``fallbacks`` — and every
    key any of them holds: the store reads them all, so a variable in any one is present."""
    from flow_sdk.builtin.env_local_store import env_local_block, gitignore_status, list_env_file  # noqa: PLC0415

    def detected(rows: list[dict]) -> list[DetectedKeySpec]:
        return [DetectedKeySpec(key=row["key"], line=row["line"]) for row in rows]

    (path, _), *declared = scope.env_files(environment)
    rows = list_env_file(path)
    keys = {row["key"] for row in rows}
    fallbacks = []
    for extra, rel in declared:
        extra_rows = list_env_file(extra)
        keys.update(row["key"] for row in extra_rows)
        fallbacks.append(
            EnvFallbackStatusSpec(
                path=str(extra), extra_path=rel, exists=extra.is_file(), detected=detected(extra_rows)
            )
        )
    block = env_local_block(gitignore_status(scope.root, environment))
    head = ScopeFileStatusSpec(
        scope=scope.scope,
        project_id=scope.project_id,
        environment=environment,
        path=str(path) if path is not None else None,
        exists=bool(path is not None and path.is_file()),
        blocked=block is not None,
        block_code=block["code"] if block else None,
        block_reason=block["reason"] if block else None,
        detected=detected(rows),
        fallbacks=fallbacks,
    )
    return head, keys


def _in_vault(spec, scope: CredentialScope, env_var: str, environment: str, names: set[str]) -> bool:
    """Whether the vault holds this variable at this environment — asked for either local store, so a
    value kept in the store the deployment does not read shows as ``wrong-store``."""
    try:
        name = vault_name(
            scope=scope.scope,
            project_id=scope.project_id,
            env_var=env_var,
            lm_provider=spec.lm_provider or "",
            environment=environment,
        )
    except ValueError:  # a provider key outside its rules has no vault name
        return False
    return name in names


async def _remote_names(refs: list["SecretStoreRef"]) -> dict[tuple[str, str], "set[str] | Exception"]:
    """``{ref.key: names}`` for each remote store; the error for one that could not be asked."""
    from flow_sdk.secrets import SecretStore  # noqa: PLC0415

    async def names(ref: "SecretStoreRef") -> "set[str] | Exception":
        try:
            return set(await SecretStore.from_ref(ref).names())
        except Exception as e:  # noqa: BLE001 — reported per variable as unreachable, with its reason
            return e

    unique = list({ref.key: ref for ref in refs}.values())
    return dict(zip((ref.key for ref in unique), await asyncio.gather(*(names(ref) for ref in unique))))


async def run_check(op, *, workdir: Path, extra_env: Optional[dict] = None) -> tuple[str, str]:
    """Run a check op (a sign-in's ``check``, a credential's test) on this computer: ``(outcome, reason)``.
    ``outcome``: ``ok`` / ``no_command`` (none for this OS) / ``timeout`` / ``not_installed`` / ``failed``.
    ``reason``: the tool's first line, minus a leading ``ERROR: (tool.verb)`` that names the tool, not the problem."""
    from flow_sdk.core.compute.exec import run_shell  # noqa: PLC0415
    from flow_sdk.schema.data_spec.compute_op_spec import CHECK_TIMEOUT  # noqa: PLC0415

    command = op.command_for() if op is not None else None
    if not command:
        return "no_command", ""
    said = await run_shell(command, timeout_seconds=op.timeout(CHECK_TIMEOUT), workdir=workdir, extra_env=extra_env)
    if said.timed_out:
        return "timeout", ""
    if said.returncode == 0:
        return "ok", ""
    if said.returncode == 127:
        return "not_installed", f"{command.split()[0]} is not installed"
    first = next((line.strip() for line in (said.stderr or said.stdout or "").splitlines() if line.strip()), "")
    return "failed", re.sub(r"^(?:error:\s*)?(?:\([^)]*\)\s*)?", "", first, flags=re.IGNORECASE).strip()


#: How long a sign-in check's answer holds. A check is a process (``gcloud`` takes ~0.9 s), and a sign-in is
#: this computer's, not a project's: one answer serves every project until it ages out or is forgotten.
SIGNIN_TTL_S = 600.0
_SIGNINS: dict[str, tuple[float, tuple[str, str]]] = {}
#: A check running now, by key: a second asker awaits it instead of starting the command again.
_RUNNING: dict[str, "asyncio.Future[tuple[str, str]]"] = {}


def forget_signins() -> None:
    """Drop every remembered sign-in answer: the next check runs its command again (a setup run ended, a
    person asked to check again)."""
    _SIGNINS.clear()


async def _check_signin(check) -> tuple[str, str]:
    import json  # noqa: PLC0415
    import time  # noqa: PLC0415

    key = json.dumps(
        check.model_dump(mode="json") if hasattr(check, "model_dump") else check, sort_keys=True, default=str
    )
    kept = _SIGNINS.get(key)
    if kept is not None and time.time() - kept[0] < SIGNIN_TTL_S:
        return kept[1]
    running = _RUNNING.get(key)
    if running is not None:
        return await asyncio.shield(running)
    task = asyncio.ensure_future(run_check(check, workdir=Path.home()))
    _RUNNING[key] = task
    try:
        answer = await asyncio.shield(task)
    finally:
        _RUNNING.pop(key, None)
    _SIGNINS[key] = (time.time(), answer)
    return answer


async def _signed_in(var) -> str:
    """A ``cli`` variable's own check, run on this computer: ``""`` when signed in, else WHY not, in a
    person's words. A tool that is not installed, a check with no command for this OS, and a sign-in that
    lapsed (an expired token: the tool is there, its check fails) are three different things to do."""
    outcome, reason = await _check_signin(var.check)
    if outcome == "ok":
        return ""
    if outcome == "no_command":
        return "no sign-in check for this computer"
    if outcome == "timeout":
        return "the sign-in check did not answer"
    if outcome == "not_installed":
        return reason
    return "not signed in, or the sign-in expired — sign in again" + (f" ({reason[:200]})" if reason else "")


def why_not_ready(row: Optional[dict]) -> str:
    """Why a credential status row is not ready, in a person's words: the reason of its first missing sign-in
    ("not signed in, or the sign-in expired — sign in again (…)"), else empty. The step already names it."""
    if not row or row.get("state") == "connected":
        return ""
    from flow_sdk.schema.data_spec.credential_status_spec import CredentialStatusRowSpec  # noqa: PLC0415

    spec = CredentialStatusRowSpec.model_validate(row)
    missing = set(spec.missing)
    return next((v.why for v in spec.vars if v.env_var in missing and v.why), "") or next(
        (v.why for v in spec.vars if not v.present and v.why), ""
    )


def _vault_whys(project: Optional["Project"]):
    """``vault name → why this machine cannot read it`` ("" when it can, as far as a check that runs nothing
    knows), each vault worked out once per status read."""
    import functools  # noqa: PLC0415

    from flow_sdk.builtin.credential_store import vaults_of  # noqa: PLC0415
    from flow_sdk.secrets.setup_wizard import manager_missing_why  # noqa: PLC0415

    vaults = vaults_of(project) if project is not None else {}

    @functools.cache
    def why(name: str) -> str:
        return manager_missing_why(name, vaults[name]) if name in vaults else ""

    return why


def _grant_key(provider: str, scopes, group: str = "") -> "GrantKey":
    return str(provider or "").lower(), tuple(scopes or ()), str(group or "")


GrantKey = tuple[str, tuple[str, ...], str]


async def oauth_states(specs: list["Credential"]) -> dict[GrantKey, tuple[str, list[str]]]:
    """:func:`grant_states` for every connection a sign-in method of ``specs`` names."""
    return await grant_states(
        [
            _grant_key(var.provider, var.scopes, var.group)
            for spec in specs
            for var in (spec.vars or {}).values()
            if var.is_oauth
        ]
    )


async def grant_states(keys: list[GrantKey]) -> dict[GrantKey, tuple[str, list[str]]]:
    """``{(provider, scopes, group): (state, missing scopes)}`` for every grant asked for — read from the ONE
    truth about grants (the connection list, ``core/connections/specs``), and the SDK's own scope check for
    what a held grant covers, by group (``coverage``). Never a store read: a grant is no variable."""
    from flow_sdk.core.connections.specs import _list_connection_specs_local, coverage  # noqa: PLC0415

    wanted = list(dict.fromkeys(keys))
    if not wanted:
        return {}
    try:
        grants = await _list_connection_specs_local()
    except Exception:  # noqa: BLE001 — no answer about grants reads as not connected, never an error page
        grants = []
    return {key: coverage(grants, key[0], key[1], key[2]) for key in wanted}


def _requirement(var, must_here: bool) -> CredentialRequirement:
    """What this deployment needs of ``var``: its own word, raised to MUST when the deployment requires it."""
    if must_here:
        return CredentialRequirement.MUST
    return CredentialRequirement.ONE_OF if var.is_one_of else CredentialRequirement.OPTIONAL


@dataclass
class _Draft:
    """An ``env`` credential's row while its sign-ins are still being asked."""

    spec: "Credential"
    vars: list[CredentialVarStatusSpec]
    required: set[str]
    fields: dict
    grants: dict

    def settle(self) -> CredentialStatusRowSpec:
        signin = None
        if self.spec.signin_methods:
            from flow_sdk.schema.data_spec.credential_spec import satisfied_method  # noqa: PLC0415

            held = {v.env_var for v in self.vars if v.present}
            signin = satisfied_method(self.spec, held, self._covered, self.spec.chosen)
            met = signin.met
        else:
            met = group_held(self.vars, self.spec.chosen)
        has_group = any(v.is_one_of for v in self.vars)
        needed = self.required or (set() if has_group else {v.env_var for v in self.vars})
        state = self._state(met, needed)
        return CredentialStatusRowSpec(
            **self.fields, state=state, vars=self.vars, signin=signin, methods=_methods(self.spec)
        )

    def _covered(self, need) -> bool:
        key = _grant_key(need.provider, need.scopes, need.group)
        return self.grants.get(key, ("missing", []))[0] == "connected"

    def _state(self, met: bool, needed: set[str]) -> str:
        if all(v.present for v in self.vars if v.env_var in needed) and met:
            state = "connected"
        elif any(v.present for v in self.vars):
            state = "partial"
        else:
            state = "missing"
        return state


async def credentials_status(
    project: Optional["Project"],
    deployment_id: str = "",
    *,
    sign_ins: bool = True,
    pairs: Optional[list] = None,
    inline: Sequence["CredentialSpec"] = (),
) -> CredentialsStatusSpec:
    """``sign_ins=False``: a ``cli`` variable's check (a process) is not run and it reads as not signed
    in — for a reader that lists what a store can hand over, which a sign-in never is. ``pairs``: the
    project's ``credentials_in_scope``, when the caller read it already."""
    from flow_sdk.builtin.credential_service import rewrite_older_files, with_inline_credentials  # noqa: PLC0415

    # Before anything is read: a file written an older way is rewritten here, so it is read below.
    refused = await rewrite_older_files(project)
    placement = await placement_for_deployment(deployment_id)
    environment = placement.environment
    pairs = pairs if pairs is not None else await credentials_in_scope(project)
    declared_count = len(pairs)
    if inline:
        pairs = with_inline_credentials(project, pairs, inline)
    declared = declare(pairs)
    (vault_enabled, vault_names), deployments = await asyncio.gather(
        asyncio.to_thread(_vault_names), known_deployments()
    )

    # The pairs' own project scope when it declares anything: its declared env files are then read once.
    own = next((s for _, s in pairs if s.project_id), None) or (project_scope(project) if project is not None else None)
    scopes = [user_scope()] + ([own] if own is not None else [])
    files = await asyncio.gather(*(asyncio.to_thread(_file_status, s, environment) for s in scopes))
    env_keys = {s.key: keys for s, (_, keys) in zip(scopes, files)}

    refs = {
        (str(spec.id), name): secret_store_ref(spec, scope, name, placement)
        for spec, scope in pairs
        for name in spec.stored_var_names()
    }
    remote = await _remote_names([ref for ref in refs.values() if ref.type not in LOCAL_STORE_TYPES])

    grants = await oauth_states([spec for spec, _ in pairs])
    vault_why = _vault_whys(project)
    rows: list["CredentialStatusRowSpec | _Draft"] = []
    for index, (spec, scope) in enumerate(pairs):
        common = dict(
            # Inline entries follow the stored rows and have no record of their own.
            typeid=str(spec.typeid) if index < declared_count else "",
            name=str(spec.name or ""),
            title=spec.title or str(spec.name or ""),
            description=spec.description or "",
            needed_for=spec.needed_for,
            justification=spec.justification,
            icon_name=spec.icon_name or "",
            help_url=spec.help_url or "",
            scope=scope.scope,
            project_id=scope.project_id,
            environment=environment,
            setup_skipped=spec.setup_skipped,
            asset_ref=str(spec.asset_ref or ""),
            derived=spec.derived,
        )
        keys = env_keys.get(scope.key, set())
        var_rows: list[CredentialVarStatusSpec] = []
        required = set(placement.required(spec))
        stores: set[str] = set()
        for env_var, var in (spec.vars or {}).items():
            shown = dict(
                env_var=env_var,
                label=var.label,
                hint=var.hint,
                help_url=var.help_url,
                required=_requirement(var, env_var in required),
                kind=var.kind,
                way=var.way,
            )
            if var.is_cli:
                # Not signed in until its check says so, below — once the stored values are known.
                var_rows.append(
                    CredentialVarStatusSpec(
                        **shown,
                        secret=False,
                        store="cli",
                        warning="missing",
                        login=var.login_command,
                        login_spec=var.login,
                        check_spec=var.check,
                    )
                )
                continue
            if var.is_oauth:
                # A way that is a sign-in through Flowpad: held when the provider's grant covers its scopes.
                granted, lacks = grants.get(_grant_key(var.provider, var.scopes, var.group), ("missing", []))
                held = granted == "connected"
                if lacks and var.way == spec.chosen:
                    shown["why"] = (
                        f"the sign-in is missing permissions — sign in again to allow them ({', '.join(lacks)})"
                    )
                var_rows.append(
                    CredentialVarStatusSpec(
                        **shown,
                        secret=False,
                        store="connection",
                        present=held,
                        warning=None if held else "missing",
                        provider=var.provider,
                        scopes=list(var.scopes),
                        group=var.group,
                    )
                )
                continue
            ref = refs[(str(spec.id), env_var)]
            store = store_word(ref)
            stores.add(store)
            if ref.type in LOCAL_STORE_TYPES:
                in_env = env_var in keys
                in_vault = _in_vault(spec, scope, env_var, environment, vault_names)
                present = in_vault if ref.type == "vault" else in_env
                if present and var.kind is CredentialVarKind.FILE:
                    # The store holds the file's path; the value is only there if the file is.
                    present = credential_file(spec, scope, env_var, environment).is_file()
                found_in = VALUE_STORE_VAULT if in_vault else (VALUE_STORE_ENV if in_env else None)
                warning = None if present else ("wrong-store" if found_in else "missing")
                if not present and var.secret_ref is not None and (why := vault_why(var.secret_ref.vault)):
                    shown["why"] = why  # fetched from a project vault this machine cannot reach: the fix
            else:
                held = remote.get(ref.key, RuntimeError("not reachable"))
                unreachable = isinstance(held, Exception)
                present = not unreachable and env_var in held
                found_in = store if present else None
                warning = None if present else ("unreachable" if unreachable else "missing")
                if unreachable and var.secret_ref is not None:
                    from flow_sdk.secrets.setup_wizard import store_why  # noqa: PLC0415

                    shown["why"] = store_why(held, var.secret_ref.vault)
            winner = declared.get(env_var)
            shadowed_by = str(winner.spec.typeid) if winner is not None and winner.spec.id != spec.id else None
            var_rows.append(
                CredentialVarStatusSpec(
                    **shown,
                    placeholder=var.placeholder,
                    pattern=var.pattern,
                    secret=var.secret,
                    store=store,
                    present=present,
                    found_in=found_in,
                    warning=warning,
                    shadowed_by=shadowed_by,
                    secret_ref=var.secret_ref,
                )
            )
        rows.append(
            _Draft(
                spec,
                var_rows,
                required,
                grants=grants,
                fields=dict(
                    **common,
                    setup_wiki=getattr(spec, "setup_wiki", "") or "",
                    setup=getattr(spec, "setup", "") or "",
                    setup_timeout_seconds=getattr(spec, "setup_timeout_seconds", None),
                    value_store=next(iter(stores)) if len(stores) == 1 else "mixed",
                    lm_provider=spec.lm_provider or "",
                    setup_choice=spec.chosen,
                    ways=dict(spec.ways or {}),
                    has_test=spec.has_test,
                    test_result=getattr(spec, "test_result", None),
                ),
            )
        )

    # A sign-in lives on this computer: it is asked only for the deployment that IS this computer, and a
    # ONE_OF one only while no stored member already settles its group. Each check is a process, so they
    # run together, after every store has answered.
    drafts = [row for row in rows if isinstance(row, _Draft)]
    if sign_ins and (not deployment_id or any(str(d.id) == deployment_id and d.is_this_computer for d in deployments)):
        asked = [
            (draft, i)
            for draft in drafts
            for i, v in enumerate(draft.vars)
            if v.kind is CredentialVarKind.CLI
            and not (v.is_one_of and any(o.is_one_of and o.present for o in draft.vars))
        ]
        answers = await asyncio.gather(*(_signed_in(draft.spec.vars[draft.vars[i].env_var]) for draft, i in asked))
        for (draft, i), why in zip(asked, answers):
            update = {"present": True, "warning": None} if not why else {"why": why}
            draft.vars[i] = draft.vars[i].model_copy(update=update)
    rows = [row.settle() if isinstance(row, _Draft) else row for row in rows]

    return CredentialsStatusSpec(
        project_id=str(project.id) if project is not None else None,
        deployment_id=placement.deployment_id,
        environment=environment,
        deployments=[
            DeploymentChoiceSpec(
                id=str(row.id),
                name=row.name or "",
                environment=row.environment or environment,
                this_computer=row.is_this_computer,
            )
            for row in deployments
        ],
        vault_enabled=vault_enabled,
        credentials=rows,
        refused=refused,
        files=[head for head, _ in files],
    )


def _methods(spec: "Credential") -> list[CredentialMethodSpec]:
    """The Credential's sign-in methods as cards, the recommended one first."""
    methods = getattr(spec, "signin_methods", None) or {}
    order = sorted(methods, key=lambda name: name != spec.recommended)
    return [
        CredentialMethodSpec(
            name=name,
            label=methods[name].label or name,
            hint=methods[name].hint,
            vars=list(methods[name].vars),
            connection=methods[name].connection,
            recommended=name == spec.recommended,
        )
        for name in order
    ]

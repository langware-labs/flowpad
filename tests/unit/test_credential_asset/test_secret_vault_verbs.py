"""The vault verbs (``credential_service.publish/fetch/vault_check/grant/set_vault``) over a fake
in-memory secret manager ``memvault``: the store is a ``SecretStore`` registered under that name,
its vaults are dicts keyed by the config's ``vault``. Names travel, values never print."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Mapping

import pytest
from pydantic import SecretStr

from flow_sdk.builtin import credential_service as svc
from flow_sdk.schema.data_spec.secret_vault_spec import SecretVaultSpec
from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.secrets import StoreAccessDenied
from flow_sdk.secrets.store import SecretStore, plain_values, register_store

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval

VAULTS: dict[str, dict[str, str]] = {}
DENIED: set[str] = set()
GRANTS: list[tuple[str, str]] = []
READY: set[str] = set()


class _MemConfig(DataSpec):
    vault: str


@register_store
class MemVaultStore(SecretStore):
    type_name = "memvault"
    config_spec = _MemConfig

    @property
    def _name(self) -> str:
        return self.config.vault

    def _check(self) -> dict[str, str]:
        if self._name in DENIED:
            raise StoreAccessDenied("memvault", "memvault", [self._name])
        return VAULTS.setdefault(self._name, {})

    async def load(self, names: Iterable[str]) -> dict[str, SecretStr]:
        held = self._check()
        return {n: SecretStr(held[n]) for n in names if n in held}

    async def save(self, values: Mapping[str, Any], *, description: str = "") -> None:
        self._check().update({k: v for k, v in plain_values(values).items() if v})


@pytest.fixture(autouse=True)
def memvault(monkeypatch):
    from flow_sdk.secrets import managers

    VAULTS.clear(), DENIED.clear(), GRANTS.clear(), READY.clear()
    real_get, real_list = managers.get_manager, managers.list_managers
    fake = managers.SecretManagerSpec.model_validate(
        {"name": "memvault", "title": "Mem vault", "check": "true", "grant": "true"}
    )

    def store_for(vault):
        return SecretStore.from_ref({"type": "memvault", "config": {"vault": vault.config["vault"]}})

    async def run_check(vault):
        return vault.config["vault"] in READY

    async def run_grant(vault, email):
        GRANTS.append((vault.config["vault"], email))

    monkeypatch.setattr(managers, "get_manager", lambda n: fake if n == "memvault" else real_get(n))
    monkeypatch.setattr(managers, "list_managers", lambda: [*real_list(), fake])
    monkeypatch.setattr(managers, "store_for", store_for)
    monkeypatch.setattr(managers, "run_check", run_check)
    monkeypatch.setattr(managers, "run_grant", run_grant)


@pytest.fixture
def pid(project) -> str:
    (Path(project.fs_storage_mount_path) / ".gitignore").write_text(".env.local\n")
    return str(project.id)


async def _vault(pid: str, name: str) -> None:
    await svc.set_vault(pid, name, {"manager": "memvault", "config": {"vault": f"v-{name}"}})


async def _cred(pid: str, values: dict[str, str]):
    spec = await svc.save_credential(
        manifest={
            "name": "acme",
            "vars": {v: {"required": "OPTIONAL"} for v in ("ACME_KEY", "ACME_TOKEN")},
            "setup": "ask",
        },
        scope="project",
        project_id=pid,
    )
    if values:
        await svc.set_credential_values(str(spec.typeid), values, None)
    return spec


async def test_vaults_add_list_remove(home, project, pid):
    await _vault(pid, "team")
    listed = await svc.list_vaults(pid)
    assert listed["vaults"] == {"team": {"manager": "memvault", "config": {"vault": "v-team"}}}
    row = listed["rows"][0]
    assert (row["name"], row["manager_title"], row["usable"], row["is_default"]) == ("team", "Mem vault", True, True)
    assert listed["active"]["name"] == "team" and listed["global"] is None
    assert (await svc.set_vault(pid, "team", None))["vaults"] == {}


async def test_an_unknown_manager_is_refused(home, project, pid):
    with pytest.raises(svc.CredentialError):
        await svc.set_vault(pid, "x", {"manager": "no-such-manager"})


async def test_managers_lists_the_test_manager():
    assert "memvault" in {m["name"] for m in svc.list_managers()}


async def test_publish_writes_refs_and_fetch_reads_them_back(home, project, pid):
    await _vault(pid, "team")
    await _cred(pid, {"ACME_KEY": "k-secret", "ACME_TOKEN": "t-secret"})
    published = await svc.publish("acme", pid, "team")
    assert published == {"published": ["ACME_KEY", "ACME_TOKEN"], "not_here": [], "vault": "team"}
    assert "secret" not in json.dumps(published)
    assert VAULTS["v-team"] == {"ACME_KEY": "k-secret", "ACME_TOKEN": "t-secret"}
    spec = await svc.credential_named("acme", project)
    assert {v: spec.vars[v].secret_ref.model_dump() for v in spec.vars} == {
        "ACME_KEY": {"vault": "team", "key": "ACME_KEY"},
        "ACME_TOKEN": {"vault": "team", "key": "ACME_TOKEN"},
    }
    fetched = await svc.fetch("acme", pid)
    assert fetched == {"fetched": ["ACME_KEY", "ACME_TOKEN"], "missing": [], "denied": [], "vaults": ["team"]}


async def test_declaring_again_keeps_what_publish_recorded(home, project, pid):
    """`flow credentials declare` from a manifest that names no vault (the authored form) must not un-publish:
    the next fetch said "names no vault for its values — publish them first"."""
    await _vault(pid, "team")
    await _cred(pid, {"ACME_KEY": "k-secret"})
    await svc.publish("acme", pid, "team")

    again = await svc.declare_credential(
        {"name": "acme", "vars": {"ACME_KEY": {}, "ACME_NEW": {}}, "setup": "x"}, project_id=pid
    )

    assert again.vars["ACME_KEY"].secret_ref.model_dump() == {"vault": "team", "key": "ACME_KEY"}
    assert again.vars["ACME_NEW"].secret_ref is None
    assert (await svc.fetch("acme", pid))["fetched"] == ["ACME_KEY"]


async def test_an_existing_ref_keeps_its_vault(home, project, pid):
    await _vault(pid, "team"), await _vault(pid, "ops")
    await _cred(pid, {"ACME_KEY": "k1"})
    await svc.publish("acme", pid, "team")
    await svc.set_credential_values(
        str((await svc.credential_named("acme", project)).typeid), {"ACME_TOKEN": "t1"}, None
    )
    await svc.publish("acme", pid, "ops")
    assert VAULTS["v-team"]["ACME_KEY"] == "k1"
    assert VAULTS["v-team"].get("ACME_TOKEN") == "t1", "ACME_TOKEN got its ref to team on the first publish"
    assert "v-ops" not in VAULTS or not VAULTS["v-ops"]


async def test_a_denied_vault_is_named_and_the_rest_still_fetch(home, project, pid):
    await _vault(pid, "team")
    await _cred(pid, {"ACME_KEY": "k"})
    await svc.publish("acme", pid, "team")
    DENIED.add("v-team")
    fetched = await svc.fetch("acme", pid)
    assert fetched["denied"] == ["team"] and fetched["fetched"] == []


async def test_codes_no_vault_and_unknown_vault(home, project, pid):
    await _cred(pid, {"ACME_KEY": "k"})
    with pytest.raises(svc.CredentialError) as e:
        await svc.publish("acme", pid, "team")
    assert e.value.code == "no_vault"
    await _vault(pid, "team")
    with pytest.raises(svc.CredentialError) as e:
        await svc.publish("acme", pid, "nope")
    assert e.value.code == "unknown_vault"
    with pytest.raises(svc.CredentialError) as e:
        await svc.fetch("acme", pid)
    assert e.value.code == "no_vault", "no ref yet: nothing to fetch from"


async def test_a_denied_publish_is_code_denied(home, project, pid):
    await _vault(pid, "team")
    await _cred(pid, {"ACME_KEY": "k"})
    DENIED.add("v-team")
    with pytest.raises(svc.CredentialError) as e:
        await svc.publish("acme", pid, "team")
    assert e.value.code == "denied"
    spec = await svc.credential_named("acme", project)
    assert spec.vars["ACME_KEY"].secret_ref is None, "a refused publish records no ref"


async def test_check_and_grant(home, project, pid):
    await _vault(pid, "team")
    assert (await svc.vault_check(pid, "team"))["ready"] is False
    READY.add("v-team")
    assert await svc.vault_check(pid, "team") == {"vault": "team", "ready": True, "reason": ""}
    assert await svc.grant(pid, "team", "bob@x.test") == {"vault": "team", "email": "bob@x.test"}
    assert GRANTS == [("v-team", "bob@x.test")]


async def test_active_vault_most_specific_scope_wins(home, project, pid, monkeypatch):
    """entity > project default > first by name > this instance's vault (flow_sdk/secrets/active.py)."""
    from flow_sdk.secrets import active

    shared = active.describe(
        active.SecretScope.GLOBAL, "global", SecretVaultSpec(manager="memvault", config={"vault": "v-mine"})
    )
    monkeypatch.setattr(active, "global_vault", lambda: shared)
    assert (await active.active_vault_of(project)).scope == active.SecretScope.GLOBAL
    await _vault(pid, "team")
    await _vault(pid, "infra")
    assert (await active.active_vault_of(project)).name == "infra", "no default named: the first by name"
    assert (await svc.set_default_vault(pid, "team"))["rows"][0]["name"] == "team"
    found = await active.active_vault_of(project)
    assert (found.scope, found.name, found.usable) == (active.SecretScope.PROJECT, "team", True)
    await _cred(pid, {"ACME_KEY": "k"})
    await svc.publish("acme", pid, "infra")
    own = await active.active_vault_of(await svc.credential_named("acme", project))
    assert (own.scope, own.name) == (active.SecretScope.ENTITY, "infra"), "the credential's own vault beats the default"
    with pytest.raises(svc.CredentialError):
        await svc.set_default_vault(pid, "nope")
    with pytest.raises(svc.CredentialError):
        svc.set_global_vault({"manager": "no-such-manager"})


async def test_the_persons_pick_wins_and_never_touches_the_project(home, project, pid, monkeypatch):
    """A pick is this computer's: it beats the project default and an entity's own vault, and the manifest keeps its default."""
    from flow_sdk.assets.project_manifest import read_secret_vault_setup
    from flow_sdk.secrets import active

    shared = active.describe(
        active.SecretScope.GLOBAL, "global", SecretVaultSpec(manager="memvault", config={"vault": "v-mine"})
    )
    monkeypatch.setattr(active, "global_vault", lambda: shared)
    await _vault(pid, "team")
    await _vault(pid, "infra")
    await svc.set_default_vault(pid, "team")
    listed = await svc.set_vault_pick(pid, "infra")
    assert (listed["active"]["name"], listed["active"]["picked"]) == ("infra", True)
    await _cred(pid, {"ACME_KEY": "k"})
    await svc.publish("acme", pid, "team")
    assert (await active.active_vault_of(await svc.credential_named("acme", project))).name == "infra"
    assert read_secret_vault_setup(Path(project.fs_storage_mount_path))[1] == "team"
    assert (await svc.set_vault_pick(pid, "global"))["active"]["scope"] == "global"
    cleared = (await svc.set_vault_pick(pid, ""))["active"]
    assert (cleared["name"], cleared["picked"]) == ("team", False)
    with pytest.raises(svc.CredentialError):
        await svc.set_vault_pick(pid, "nope")


async def test_a_vault_read_answers_values_refuses_a_sealed_vault_and_saves_nothing(home, project, pid, monkeypatch):
    from flow_sdk.secrets import active, managers
    from flow_sdk.secrets.errors import MissingSecrets

    with pytest.raises(active.NoActiveVault):
        await active.read_from_vault(["STRIPE_API_KEY"], project)
    await _vault(pid, "team")
    VAULTS["v-team"] = {"STRIPE_API_KEY": "from-vault"}
    assert (await svc.vault_read(pid, ["STRIPE_API_KEY"]))["values"] == {"STRIPE_API_KEY": "from-vault"}
    with pytest.raises(MissingSecrets):
        await active.read_from_vault(["NOPE"], project)
    sealed = managers.SecretManagerSpec.model_validate({"name": "memvault", "check": "true", "status": "false"})
    monkeypatch.setattr(managers, "get_manager", lambda n: sealed)
    with pytest.raises(svc.CredentialError) as refused:
        await svc.vault_read(pid, ["STRIPE_API_KEY"])
    assert refused.value.code == "sealed", "refused before the manager is asked: asked while sealed, it prompts"
    assert not (Path(project.fs_storage_mount_path) / ".env.local").exists()


async def test_vault_access_status_open_close(home, project, pid, monkeypatch, tmp_path):
    """A manager's ``status`` / ``login`` / ``close`` are its access API: sealed → open → sealed, by its own commands."""
    from flow_sdk.secrets import managers

    flag = tmp_path / "open"
    sh = lambda body: f"sh -c '{body}'"  # noqa: E731
    fake = managers.SecretManagerSpec.model_validate(
        {
            "name": "memvault",
            "check": "true",
            "status": sh(f"test -f {flag}"),
            "close": sh(f"rm -f {flag}"),
            "login": {os_name: sh(f"touch {flag}") for os_name in managers.OSES},
        }
    )
    monkeypatch.setattr(managers, "get_manager", lambda n: fake)
    await _vault(pid, "team")
    sealed = await svc.vault_access(pid, "team")
    assert (sealed["state"], sealed["can_open"], sealed["can_close"]) == ("sealed", True, False)
    opened = await svc.vault_access(pid, "team", change="open")
    assert (opened["state"], opened["can_open"], opened["can_close"]) == ("open", False, True)
    assert (await svc.vault_access(pid)) == {**opened, "vault": "team"}, "no name: the vault in use"
    assert (await svc.vault_access(pid, "team", change="close"))["state"] == "sealed"
    monkeypatch.setattr(managers, "get_manager", lambda n: fake.model_copy(update={"status": "", "close": ""}))
    unknown = await svc.vault_access(pid, "team", change="close")
    assert (unknown["state"], unknown["can_close"]) == ("unknown", False) and "no close" in unknown["detail"]
    for bad in ({"scope": "global"}, {"scope": "nope"}, {"change": "nope"}):
        with pytest.raises(svc.CredentialError):
            await svc.vault_access(pid, "team", **bad)


async def test_a_vault_read_follows_the_vault_a_variable_is_referenced_to(home, project, pid):
    """The deploy dialog points a variable at one of the project's vaults (its ``secret_ref``); `flow secrets run`
    reads it from THAT vault, not from the project's default — the first vault by name here holds nothing."""
    await _vault(pid, "a-first")
    await _vault(pid, "z-chosen")
    await _cred(pid, {"ACME_KEY": "k-secret"})
    await svc.publish("acme", pid, "z-chosen")
    from flow_sdk.secrets.active import read_from_vault

    assert (await read_from_vault(["ACME_KEY"], project))["ACME_KEY"].get_secret_value() == "k-secret"
    await svc.set_vault_pick(pid, "a-first")
    with pytest.raises(Exception, match="a-first"):
        await read_from_vault(["ACME_KEY"], project)  # the person's pick has the final word over the credential's pointer
    # `flow secrets run` reads what is stored here first, so it still answers.
    assert (await svc.vault_read(pid, ["ACME_KEY"]))["values"] == {"ACME_KEY": "k-secret"}


async def test_a_deploys_vault_choice_travels_on_the_deployment_and_leaves_the_project_alone(
    home, project, pid, monkeypatch
):
    """The dialog's pick is a plain value of the deployment (placed on its machine, where it is read), a typed value
    takes it off, and nothing is written into the project."""
    from types import SimpleNamespace

    from flow_sdk.builtin.agent_cloud_deploy import _store_vault_refs
    from flow_sdk.cloud_client.hub_proxy import HubProxy
    from flow_sdk.schema.data_spec.secret_vault_spec import SecretRefSpec

    rows: dict[str, str] = {}

    async def call(method, _type, _id, _action, *name, payload=None):
        if method == "GET":
            return [{"name": k, "visible_value": v} for k, v in rows.items()]
        rows[name[0] if name else payload["name"]] = payload["value"]

    monkeypatch.setattr(HubProxy, "call", call)
    await _vault(pid, "a-first")
    await _vault(pid, "z-chosen")
    await _cred(pid, {})
    saved = Path(project.fs_storage_mount_path) / "agentic-assets/credential/acme/credential.json"
    declared = saved.read_text()
    deployment = SimpleNamespace(id="d")
    ref = SecretRefSpec(vault="z-chosen", key="ACME_KEY")

    await _store_vault_refs(SimpleNamespace(deployment=deployment, values={}, references={"acme": {"ACME_KEY": ref}}))
    assert saved.read_text() == declared

    # On the machine the hub has placed it; the read follows it over the project's first vault.
    await svc.declare_vars("deployment-secrets", ["FLOWPAD_VAULT_REFS"], setup="placed")
    spec = await svc.credential_named("deployment-secrets", None)
    await svc.set_credential_values(str(spec.typeid), dict(rows), None)
    VAULTS["v-z-chosen"] = {"ACME_KEY": "k-secret"}
    await svc.set_vault_pick(pid, "a-first")  # the deploy's own choice wins over a pick on the machine
    assert (await svc.vault_read(pid, ["ACME_KEY"]))["values"] == {"ACME_KEY": "k-secret"}
    # ... and reaches the agent's own process environment, not only `flow secrets run`.
    from flow_sdk.builtin.credential_resolver import resolve_attached_secrets

    assert (await resolve_attached_secrets(project))["ACME_KEY"].get_secret_value() == "k-secret"
    await svc.set_credential_values(str(spec.typeid), {"FLOWPAD_VAULT_REFS": '{"ACME_KEY": {"vault": 1}}'}, None)
    assert "ACME_KEY" not in await resolve_attached_secrets(project), "a malformed choice is ignored, never raised"

    typed = SimpleNamespace(deployment=deployment, values={"acme": {"ACME_KEY": "mine"}}, references={})
    await _store_vault_refs(typed)
    assert json.loads(rows["FLOWPAD_VAULT_REFS"]) == {}


async def test_the_machines_answer_names_each_vault_variable_it_cannot_read_and_why(
    home, project, pid, monkeypatch, caplog
):
    """The hub's health sweep asks the machine ``tool_problems``; the same answer names each variable the deploy's
    vault choice points at a vault this machine cannot read — names and reasons, never a value or a prompt."""
    from flow_sdk.builtin.credential_resolver import resolve_attached_secrets
    from flow_sdk.builtin.deployment import Deployment
    from flow_sdk.secrets import managers

    await _vault(pid, "team")
    VAULTS["v-team"] = {"HELD": "x"}
    refs = {"A_KEY": ("team", "HELD"), "B_KEY": ("team", "GONE"), "C_KEY": ("nope", "K")}
    await svc.declare_vars("deployment-secrets", ["FLOWPAD_VAULT_REFS", *refs], setup="placed")
    spec = await svc.credential_named("deployment-secrets", None)
    value = json.dumps({name: {"vault": vault, "key": key} for name, (vault, key) in refs.items()})
    await svc.set_credential_values(str(spec.typeid), {"FLOWPAD_VAULT_REFS": value}, None)
    machine = await Deployment.this_computer()
    machine.project_id = pid

    async def problems() -> dict:
        return (await machine.tool_problems_action()).data

    assert await problems() == {"tool_problems": {}, "vault_problems": {"B_KEY": "not_found", "C_KEY": "unknown_vault"}}
    sealed = managers.SecretManagerSpec.model_validate({"name": "memvault", "check": "true", "status": "false"})
    monkeypatch.setattr(managers, "get_manager", lambda n: sealed)
    assert (await problems())["vault_problems"] == {"A_KEY": "sealed", "B_KEY": "sealed", "C_KEY": "unknown_vault"}
    assert "A_KEY" not in await resolve_attached_secrets(project)
    assert "A_KEY, B_KEY not read from vault team: sealed (VaultSealed)" in caplog.text


async def test_a_connection_variable_loads_its_sign_in_token_and_a_missing_one_says_why(home, project, pid, monkeypatch):
    from flow_sdk.core.oauth import provider_registry

    await svc.save_credential(
        manifest={
            "name": "mail", "setup": "Sign in to Gmail.",
            "signin_methods": {"google": {"connection": {"provider": "google", "group": "gmail"}, "vars": ["MAIL_TOKEN"]}},
        },
        scope="project",
        project_id=pid,
    )
    asked = []

    async def token_for(provider, *, group="", **_kw):
        asked.append((provider, group))
        return "tok" if held else None

    monkeypatch.setattr(provider_registry, "token_for", token_for)
    held = True
    assert await svc.load(pid, ["MAIL_TOKEN"]) == {"values": {"MAIL_TOKEN": "tok"}, "missing": []}
    held = False
    assert (await svc.load(pid, ["MAIL_TOKEN"]))["missing"] == [
        {"name": "MAIL_TOKEN", "why": "not connected: flow connections connect google --group gmail"}
    ]
    assert asked == [("google", "gmail")] * 2, "the group's own token, never Drive's"


async def test_loading_a_credential_answers_names_and_the_run_command_never_a_value(home, project, pid, monkeypatch):
    from flow_sdk.core.oauth import provider_registry

    await svc.save_credential(
        manifest={
            "name": "mail", "setup": "Sign in to Gmail, or give an app password.",
            "vars": {"MAIL_ADDRESS": {"secret": False}, "MAIL_PASSWORD": {}},
            "signin_methods": {
                "google": {"connection": {"provider": "google", "group": "gmail"}, "vars": ["MAIL_TOKEN"]},
                "password": {"vars": ["MAIL_PASSWORD"]},
            },
        },
        scope="project",
        project_id=pid,
    )

    async def token_for(_provider, **_kw):
        return "tok" if held else None

    async def read(names, _project):
        return {n: SecretStr("v") for n in names if n == "MAIL_ADDRESS"}

    async def grants(keys):
        return {key: (state, []) for key in keys}

    monkeypatch.setattr(provider_registry, "token_for", token_for)
    monkeypatch.setattr("flow_sdk.secrets.active.read_from_vault", read)
    monkeypatch.setattr("flow_sdk.builtin.credential_status.grant_states", grants)
    held, state = True, "connected"
    got = await svc.load_credential("mail", pid)
    assert got == {
        "name": "mail", "loaded": ["MAIL_ADDRESS", "MAIL_TOKEN"], "missing": [],
        "run": "flow secrets run MAIL_ADDRESS,MAIL_TOKEN -- <command>",
    }
    state = "partial"  # signed in, short of a scope: the same verdict the Credentials screen shows
    got = await svc.load_credential("mail", pid)
    assert got["loaded"] == ["MAIL_ADDRESS"] and [m["name"] for m in got["missing"]] == ["MAIL_TOKEN"]
    held, state = False, "missing"
    got = await svc.load_credential("mail", pid)
    assert [m["name"] for m in got["missing"]] == ["MAIL_TOKEN"] and "tok" not in str(got)
    with pytest.raises(svc.CredentialError, match="no credential named 'nope'"):
        await svc.load_credential("nope", pid)


async def test_a_process_the_project_runs_gets_the_projects_credentials_never_a_persons(home, project, pid):
    from flow_sdk.builtin.credential_resolver import project_own_env

    for scope, var in (("project", "SHOP_KEY"), ("user", "MY_KEY")):
        await svc.save_credential(
            manifest={"name": var.lower(), "setup": "Paste the key.", "vars": {var: {}}},
            scope=scope, project_id=pid if scope == "project" else None, values={var: f"value-of-{var}"},
        )

    assert await project_own_env(pid) == {"SHOP_KEY": "value-of-SHOP_KEY"}
    assert await project_own_env("") == {}

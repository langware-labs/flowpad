"""Several accounts at one provider: each has its own token, and a use names which one it reads with."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from flow_sdk.core.connections import specs
from flow_sdk.core.entity.entity_env.env_types import EnvVar
from flow_sdk.core.oauth import hub_oauth
from flow_sdk.ingest import credentials
from flow_sdk.schema.data_spec.connection_spec import ConnectionSpec, ConnectionState, ConnectionTestResult

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(5)]  # do not increase timeout without approval

GMAIL = "GOOGLE_GMAIL_OAUTH_USER_TOKEN"
HOME = f"{GMAIL}__ACCT_0A1B2C3D4E5F"


def _account(address: str, name: str) -> dict:
    return {"group": "gmail", "account_key": f"id-{address}", "identity": address, "credentials_name": name}


def _hub_lists(monkeypatch, *accounts: dict) -> EnvVar:
    row = EnvVar(
        name="google",
        ref_name="GOOGLE_OAUTH_USER_TOKEN",
        oauth_groups=[
            {"name": "drive", "credentials_name": "GOOGLE_OAUTH_USER_TOKEN", "default": True},
            {"name": "gmail", "credentials_name": GMAIL},
        ],
        oauth_accounts=list(accounts),
    )

    async def listed(_provider):
        return row

    monkeypatch.setattr(hub_oauth, "hub_provider_row", listed)
    return row


async def test_an_account_is_read_by_its_own_token_and_an_unknown_one_by_none(monkeypatch):
    _hub_lists(monkeypatch, _account("work@example.com", GMAIL), _account("home@example.com", HOME))

    first = await hub_oauth.resolve_group("google", "gmail")
    assert (first.hub_name, first.local_name, first.identity) == (GMAIL, "google_gmail_credentials", "work@example.com")
    for named in ("id-home@example.com", "Home@Example.com"):  # by its key, or as a person writes it
        home = await hub_oauth.resolve_group("google", "gmail", named)
        assert (home.hub_name, home.local_name) == (HOME, "google_gmail_credentials__acct_0a1b2c3d4e5f")
        assert home.further and home.account == "id-home@example.com"
    assert (await hub_oauth.resolve_group("google", "gmail", "nobody@example.com")).refusal


async def test_with_no_account_named_the_one_that_is_left_is_read(monkeypatch):
    _hub_lists(monkeypatch, _account("home@example.com", HOME))
    left = await hub_oauth.resolve_group("google", "gmail")
    assert left.hub_name == HOME and left.identity == "home@example.com"


async def test_the_connections_list_has_a_row_per_account(monkeypatch):
    row = _hub_lists(monkeypatch, _account("work@example.com", GMAIL), _account("home@example.com", HOME))
    base = ConnectionSpec(
        provider="google", group="gmail", display_name="Google — Gmail", state=ConnectionState.CONNECTED, connected=True
    )

    work, home = await specs._account_rows(row, None, base)
    assert (work.identity, work.account_key, work.connected) == ("work@example.com", "id-work@example.com", True)
    assert (home.identity, home.connected) == ("home@example.com", False), "its copy is not on this machine"
    assert specs.match_provider([work, home], "google", "gmail", "home@example.com") is home
    assert specs.match_provider([work, home], "google", "gmail") is work
    assert specs.match_provider([work, home], "google", "gmail", "nobody@example.com") is None

    row.oauth_accounts[1]["needs_reauth"] = True
    work, home = await specs._account_rows(row, None, base)
    assert work.connected and not home.connected and home.state is ConnectionState.NEEDS_REAUTH


async def test_cli_probe_uses_the_account_selected_from_the_catalogue():
    work, home = _account("work@example.com", GMAIL), _account("home@example.com", HOME)
    provider = EnvVar(name="google", ref_name="GOOGLE_OAUTH_USER_TOKEN", oauth_accounts=[work, home])
    gmail = ConnectionSpec(
        provider="google", group="gmail", display_name="Gmail", state=ConnectionState.CONNECTED, connected=True
    )
    catalogue = [
        gmail.model_copy(update={"identity": a["identity"], "account_key": a["account_key"]})
        for a in provider.oauth_accounts
    ]
    rows = [ConnectionSpec.from_wire(row.model_dump(mode="json")) for row in catalogue]
    selected = specs.match_provider(rows, "google", "gmail", home["identity"])
    probe = hub_oauth._of_account(hub_oauth.ScopeGroup(name="gmail"), "google", provider, selected.account_key)
    assert probe.identity == home["identity"]


async def test_scope_check_follows_the_tested_account_across_a_fresh_list():
    work = ConnectionSpec(
        provider="google", group="gmail", display_name="Gmail", state=ConnectionState.CONNECTED, connected=True,
        account_key="work", identity="work@example.com", granted_scopes=("read", "send"),
    )
    home = work.model_copy(update={"account_key": "home", "identity": "home@example.com", "granted_scopes": ("read",)})
    tested = ConnectionTestResult(ok=True, account_key=home.account_key, identity=home.identity)
    assert specs.coverage([work, home], "google", ["send"], "gmail", tested=tested) == ("partial", ["send"])
    assert specs.coverage([work, home], "google", ["read"], "gmail", home.identity, tested=tested) == ("connected", [])
    replaced = work.model_copy(update={"identity": home.identity})
    assert specs.coverage([replaced], "google", ["send"], "gmail", home.identity, tested=tested) == ("missing", [])
    stale = home.model_copy(update={"state": ConnectionState.NEEDS_REAUTH, "connected": False})
    assert specs.coverage([work, stale], "google", ["send"], "gmail", tested=tested) == ("needs_reauth", [])


async def test_a_source_reads_with_the_account_it_was_bound_to(monkeypatch):
    asked = []

    async def token_for(provider, **named):
        asked.append((provider, named.get("group", ""), named.get("account", "")))
        return "the-token"

    monkeypatch.setattr("flow_sdk.core.oauth.provider_registry.token_for", token_for)
    row = SimpleNamespace(connection_account="home@example.com")
    grant = await credentials._connector("google", "gmail", credentials._account(row))
    assert grant.token.get_secret_value() == "the-token" and asked == [("google", "gmail", "home@example.com")]


@pytest.mark.parametrize(
    "tied, signed_in, asked",
    [("", ["work@example.com", "home@example.com"], True), ("", ["work@example.com"], False),
     ("home@example.com", ["work@example.com", "home@example.com"], False)],
)
async def test_setup_asks_which_account_only_when_several_match(monkeypatch, tied, signed_in, asked):
    from flow_sdk.builtin.data_driver import DataDriver
    from flow_sdk.builtin.data_source import DataSource
    from flow_sdk.schema.data_spec.connection_need_spec import ConnectionRef
    from flow_sdk.sources.credentials import ResolvedSecrets

    async def credentials_for(_source):
        return ResolvedSecrets(connection=ConnectionRef(provider="google", group="gmail"))

    async def find(_provider):
        return SimpleNamespace(credentials_for=credentials_for)

    async def accounts(_provider, _group=""):
        return signed_in

    monkeypatch.setattr(DataDriver, "find", staticmethod(find))
    monkeypatch.setattr(hub_oauth, "signed_in_accounts", accounts)
    source = SimpleNamespace(provider="gmail", name="Mail", connection_account=tied)

    need = await DataSource._which_account(source)
    assert (need is not None) is asked
    if asked:
        assert (need.state, need.group, need.accounts) == ("choose_account", "gmail", signed_in)


async def test_a_copy_of_a_token_the_hub_renamed_reads_needs_reconnect(monkeypatch):
    """A connection made before the hub renamed its connector is still held here, but can never be refreshed."""
    from flow_sdk.core import oauth
    from flow_sdk.core.entity.entity_env.env_types import EntityEnvVars, EnvStatusEnum, EnvVarStatus
    from flow_sdk.core.oauth import hub_mirror

    old = {"access_token": "t", hub_mirror._MARKER: {"credential_name": "OLDNAME_OAUTH_USER_TOKEN"}}
    stored = {"google_credentials": old}

    async def read(_user, name, _key=None):
        return stored[name]

    monkeypatch.setattr("flow_sdk.request_context.methods.stored_user_credentials", read)
    hub = EntityEnvVars(values=[EnvVar(name="google", ref_name="GOOGLE_OAUTH_USER_TOKEN")])
    row = EnvVarStatus(name="google", ref_name="google_credentials", var_status=EnvStatusEnum.AVAILABLE)
    user = SimpleNamespace(id="u-1")

    await oauth._mark_renamed_copies(EntityEnvVars(values=[row]), hub, user)
    assert row.needs_reauth, "held, but only a new sign-in makes it work"

    # The same connection, signed in again: the copy names the hub's token — one account's own name included.
    for name in ("GOOGLE_OAUTH_USER_TOKEN", "GOOGLE_OAUTH_USER_TOKEN__ACCT_0A1B2C3D4E5F"):
        stored["google_credentials"] = {"access_token": "t", hub_mirror._MARKER: {"credential_name": name}}
        row.needs_reauth = False
        await oauth._mark_renamed_copies(EntityEnvVars(values=[row]), hub, user)
        assert not row.needs_reauth

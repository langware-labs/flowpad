"""Several accounts at one provider: each has its own token, and a use names which one it reads with."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from flow_sdk.core.connections import specs
from flow_sdk.core.entity.entity_env.env_types import EnvVar
from flow_sdk.core.oauth import hub_oauth
from flow_sdk.ingest import credentials
from flow_sdk.schema.data_spec.connection_spec import ConnectionSpec, ConnectionState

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


async def test_a_source_reads_with_the_account_it_was_bound_to(monkeypatch):
    asked = []

    async def token_for(provider, **named):
        asked.append((provider, named.get("group", ""), named.get("account", "")))
        return "the-token"

    monkeypatch.setattr("flow_sdk.core.oauth.provider_registry.token_for", token_for)
    row = SimpleNamespace(connection_account="home@example.com")
    grant = await credentials._connector("google", "gmail", credentials._account(row))
    assert grant.token.get_secret_value() == "the-token" and asked == [("google", "gmail", "home@example.com")]

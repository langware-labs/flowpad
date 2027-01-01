"""``onepassword`` sets itself up: ``discover`` checks ``op`` and proposes ``Project <name>`` without asking;
``prepare`` creates that vault only when the account has none. Against a fake ``op``."""
from __future__ import annotations

import json
import shutil

import pytest

from flow_sdk.secrets.managers import discover, store_class

OnePasswordStore = store_class("onepassword")

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(10)]  # do not increase timeout without approval

ONE = [{"url": "acme.1password.com", "email": "noa@acme.dev"}]
TWO = [*ONE, {"url": "home.1password.com", "email": "noa@home.dev"}]


class FakeOp:
    def __init__(self, accounts=ONE, vaults=("Private", "Project shop"), locked=False):
        self.accounts, self.vaults, self.locked = accounts, list(vaults), locked
        self.calls: list[list[str]] = []

    async def __call__(self, args, stdin=None):
        self.calls.append(list(args))
        args = args[2:] if args[:1] == ["--account"] else args
        if args == ["--version"]:
            return 0, "2.41.1\n", ""
        if args[:2] == ["account", "list"]:
            return 0, json.dumps(self.accounts), ""
        if self.locked:
            return 1, "", "[ERROR] account is not signed in"
        if args[:2] == ["vault", "list"]:
            return 0, json.dumps([{"name": v} for v in self.vaults]), ""
        if args[:2] == ["vault", "get"]:
            return (0, "{}", "") if args[2] in self.vaults else (1, "", f'"{args[2]}" isn\'t a vault in this account.')
        if args[:2] == ["vault", "create"]:
            self.vaults.append(args[2])
            return 0, "{}", ""
        return 1, "", "unknown"


@pytest.fixture
def op(monkeypatch):
    fake = FakeOp()
    monkeypatch.setattr(OnePasswordStore, "run", staticmethod(fake))
    monkeypatch.setattr(shutil, "which", lambda name: f"/bin/{name}")
    return fake


async def test_a_signed_in_machine_needs_nothing_and_names_the_project_vault(op):
    found = await discover("onepassword", project_name="shop")
    assert found.needs == "" and found.name == "Project shop" and found.config == {"vault": "Project shop"}
    assert [(c.id, c.state, c.detail) for c in found.checks] == [
        ("cli", "ok", "op 2.41.1"), ("signin", "ok", "noa@acme.dev"), ("vault", "ok", "Project shop")]
    assert [c.value for c in found.choices] == ["Private", "Project shop"]


async def test_a_missing_vault_is_created_on_save_not_on_discovery(op):
    found = await discover("onepassword", project_name="new")
    assert found.checks[-1].detail == "Project new · created on save"
    assert not any(c[:2] == ["vault", "create"] for c in op.calls)
    await OnePasswordStore.prepare(found.config)
    assert "Project new" in op.vaults
    await OnePasswordStore.prepare(found.config)  # present now: nothing is created twice
    assert sum(c[:2] == ["vault", "create"] for c in op.calls) == 1


async def test_several_accounts_pin_the_first(op):
    op.accounts = TWO
    found = await discover("onepassword", project_name="shop")
    assert found.config["account"] == "acme.1password.com"
    assert op.calls[-1][:2] == ["--account", "acme.1password.com"]


async def test_locked_asks_for_sign_in_with_the_managers_help(op):
    op.locked = True
    found = await discover("onepassword", project_name="shop")
    assert found.needs == "sign_in" and [(c.id, c.state) for c in found.checks][1:] == [("signin", "signed_out"), ("vault", "pending")]
    assert "Integrate with 1Password CLI" in found.detail


async def test_no_cli_asks_for_install(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    found = await discover("onepassword", project_name="shop")
    assert found.needs == "install" and found.checks[0].state == "missing"

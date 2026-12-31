"""The agent-mailbox driver family, and the agent verb on top of it.

Offline: the hub transport is monkeypatched, so nothing here allocates an
address. The live round trip lives in ``tests/hub_tests/`` because provisioning
costs real money.

What these pin is the family's contract rather than the hub's: that "the hub" has
one spelling across families, that a missing mailbox is `False` rather than an
exception while a hub outage still raises, and that asking twice for an agent's
mailbox never allocates twice.
"""

from __future__ import annotations

import pytest

from flow_sdk.builtin.agent_mailbox import AgentMailbox
from flow_sdk.builtin.agent_mailbox_driver import (
    AGENT_MAILBOX_DRIVERS,
    AgentMailboxDriver,
    AgentMailboxError,
    AgentMailboxErrorCode,
    get_agent_mailbox_driver,
)
from flow_sdk.builtin.drivers.hub_agent_mailbox_driver import HubAgentMailboxDriver
from flow_sdk.cloud_client.hub_proxy import HubProxy
from flow_sdk.cloud_client.shared.errors import HubError, HubErrorCode

AGENT_ID = "22222222-2222-4222-8222-222222222222"
DESCRIPTOR = {
    "typeid": "agent_mailbox-33333333-3333-4333-8333-333333333333",
    "address": "agent-7@agentmail.to",
    "provider": "agentmail",
    "provider_inbox_id": "agent-7@agentmail.to",
    "status": "active",
    "agent_typeid": f"agent-{AGENT_ID}",
}


class TestTheFamily:
    def test_the_hub_member_is_registered(self):
        assert "flowpad-hub" in AGENT_MAILBOX_DRIVERS.kinds()

    def test_hub_has_one_spelling_across_families(self):
        """The hub member is addressed as `flowpad-hub`."""
        assert HubAgentMailboxDriver.kind == "flowpad-hub"

    def test_the_bare_alias_resolves(self):
        assert AGENT_MAILBOX_DRIVERS.normalize("hub") == "flowpad-hub"
        assert get_agent_mailbox_driver("hub").kind == "flowpad-hub"

    def test_an_unknown_kind_names_itself(self):
        with pytest.raises(KeyError, match="nonesuch"):
            get_agent_mailbox_driver("nonesuch")

    def test_the_hub_driver_satisfies_the_protocol(self):
        """`runtime_checkable` only compares method NAMES, so this catches a
        rename, not a signature change — which is exactly the drift it is for."""
        assert isinstance(HubAgentMailboxDriver(), AgentMailboxDriver)


class TestTheHubMember:
    @pytest.mark.asyncio
    @pytest.mark.timeout(30)  # do not increase timeout without approval
    async def test_enable_and_disable_use_the_lifecycle_subpaths(self, monkeypatch):
        seen: list[tuple[str, dict]] = []

        async def fake_call(method, _type, _entity_id, _action, sub_path, *, payload=None, **_k):
            assert method == "POST"
            seen.append((sub_path, payload))
            return DESCRIPTOR

        monkeypatch.setattr(HubProxy, "call", staticmethod(fake_call))
        driver = HubAgentMailboxDriver()

        await driver.enable_mailbox(AGENT_ID)
        await driver.disable_mailbox(AGENT_ID)

        assert seen == [("enable", {}), ("disable", {})]

    @pytest.mark.asyncio
    @pytest.mark.timeout(30)  # do not increase timeout without approval
    async def test_enable_carries_the_name_a_new_mailbox_gets(self, monkeypatch):
        """The Channels screen names the mailbox it creates: `username` / `display_name` reach the hub's
        `enable` (which provisions when absent); empty ones are left out, so the hub picks."""
        seen: list[tuple[str, dict]] = []

        async def fake_call(method, _type, _entity_id, _action, sub_path, *, payload=None, **_k):
            seen.append((sub_path, payload))
            return DESCRIPTOR

        monkeypatch.setattr(HubProxy, "call", staticmethod(fake_call))
        driver = HubAgentMailboxDriver()

        await driver.enable_mailbox(AGENT_ID, username="acme-support", display_name="Acme support")
        await driver.enable_mailbox(AGENT_ID, username=None, display_name="")

        assert seen == [("enable", {"username": "acme-support", "display_name": "Acme support"}), ("enable", {})]

    @pytest.mark.asyncio
    @pytest.mark.timeout(30)  # do not increase timeout without approval
    async def test_get_mailbox_unwraps_the_envelope(self, monkeypatch):
        """The hub wraps this one (`{"mailbox": …|null}`) because a bare null does
        not survive its envelope. Callers should see a descriptor or nothing."""

        async def fake_get(*_a, **_k):
            return {"mailbox": DESCRIPTOR}

        monkeypatch.setattr(HubProxy, "call", staticmethod(fake_get))

        assert (await HubAgentMailboxDriver().get_mailbox(AGENT_ID))["address"] == DESCRIPTOR["address"]

    @pytest.mark.asyncio
    @pytest.mark.timeout(30)  # do not increase timeout without approval
    async def test_no_mailbox_reads_as_nothing_not_as_an_empty_dict(self, monkeypatch):
        async def fake_get(*_a, **_k):
            return {"mailbox": None}

        monkeypatch.setattr(HubProxy, "call", staticmethod(fake_get))

        assert await HubAgentMailboxDriver().get_mailbox(AGENT_ID) is None

    @pytest.mark.asyncio
    @pytest.mark.timeout(30)  # do not increase timeout without approval
    async def test_an_attachment_is_read_raw_by_encoded_ids_and_a_refusal_keeps_its_status(self, monkeypatch):
        """The bytes as the hub answers them, never decoded as an envelope; both ids ride in the path."""
        asked: list = []

        async def fake_get(method, _type, agent_id, action, sub_path, *, raw=False, **_k):
            asked.append((method, agent_id, action, sub_path, raw))
            if len(asked) > 1:
                raise HubError(404, "no such attachment")
            return b" keep\t\r\n"

        monkeypatch.setattr(HubProxy, "call", staticmethod(fake_get))

        assert await HubAgentMailboxDriver().get_attachment(AGENT_ID, "<a/b@x.io>", "att 1") == b" keep\t\r\n"
        assert asked == [("GET", AGENT_ID, "mailbox", "messages/%3Ca%2Fb%40x.io%3E/attachments/att%201", True)]
        with pytest.raises(AgentMailboxError) as refused:
            await HubAgentMailboxDriver().get_attachment(AGENT_ID, "<a/b@x.io>", "gone")
        assert refused.value.status_code == 404

    @pytest.mark.asyncio
    @pytest.mark.timeout(30)  # do not increase timeout without approval
    async def test_deleting_a_mailbox_that_is_gone_is_false_not_an_error(self, monkeypatch):
        """Teardown should not care whether it is the first or second attempt —
        the backend answers 404 for an agent with no active mailbox."""

        async def fake_delete(*_a, **_k):
            raise HubError(404, "agent has no mailbox")

        monkeypatch.setattr(HubProxy, "call", staticmethod(fake_delete))

        assert await HubAgentMailboxDriver().delete_mailbox(AGENT_ID) is False

    @pytest.mark.asyncio
    @pytest.mark.timeout(30)  # do not increase timeout without approval
    async def test_a_hub_outage_does_not_read_as_already_gone(self, monkeypatch):
        """The one failure that must NOT be swallowed: 'unreachable' and
        'already deleted' mean opposite things to a caller cleaning up."""

        async def fake_delete(*_a, **_k):
            raise HubError(0, "connection reset")

        monkeypatch.setattr(HubProxy, "call", staticmethod(fake_delete))

        # Re-raised as the FAMILY's error, not the hub's: callers above the
        # driver are supposed to work against any backend.
        with pytest.raises(AgentMailboxError):
            await HubAgentMailboxDriver().delete_mailbox(AGENT_ID)

    @pytest.mark.asyncio
    @pytest.mark.timeout(30)  # do not increase timeout without approval
    async def test_hub_machine_error_code_survives_translation(self, monkeypatch):
        async def fake_get(*_a, **_k):
            raise HubError(401, "target unavailable", code=HubErrorCode.TARGET_NOT_FOUND.value)

        monkeypatch.setattr(HubProxy, "call", staticmethod(fake_get))

        with pytest.raises(AgentMailboxError) as caught:
            await HubAgentMailboxDriver().get_mailbox(AGENT_ID)

        assert caught.value.code == AgentMailboxErrorCode.TARGET_NOT_FOUND

    @pytest.mark.asyncio
    @pytest.mark.timeout(30)  # do not increase timeout without approval
    async def test_old_hub_target_denial_is_classified_with_valid_login(self, monkeypatch):
        async def fake_get(*_a, **_k):
            raise HubError(401, "legacy target denial")

        async def valid_user(_client):
            return {"id": "user-1"}

        monkeypatch.setattr(HubProxy, "call", staticmethod(fake_get))
        monkeypatch.setattr("flow_sdk.cloud_client.client.FlowpadClient.get_principal", valid_user)

        with pytest.raises(AgentMailboxError) as caught:
            await HubAgentMailboxDriver().get_mailbox(AGENT_ID)

        assert caught.value.code == AgentMailboxErrorCode.TARGET_NOT_FOUND

    @pytest.mark.asyncio
    @pytest.mark.timeout(30)  # do not increase timeout without approval
    async def test_a_message_id_is_encoded_into_the_path(self, monkeypatch):
        """Message-IDs carry angle brackets and ride in the URL path; the URL
        builder does no quoting."""
        seen = {}

        async def fake_get(_method, _type, entity_id=None, action=None, sub_path=None, **_k):
            seen.update({"action": action, "sub_path": sub_path})
            return {}

        monkeypatch.setattr(HubProxy, "call", staticmethod(fake_get))

        await HubAgentMailboxDriver().get_message(AGENT_ID, "<abc@mail.example>")

        assert seen["action"] == "mailbox"
        assert seen["sub_path"] == "messages/%3Cabc%40mail.example%3E"


class TestTheAgentVerb:
    @pytest.mark.asyncio
    @pytest.mark.timeout(30)  # do not increase timeout without approval
    async def test_an_agent_with_a_mailbox_adopts_it_rather_than_allocating(self, monkeypatch):
        """THE assertion that makes a retry safe. An address is billable and
        permanent, and a caller retries — so asking twice must never bill twice.

        ``newly_allocated`` is what carries that fact now: it is a property of
        the CALL, not of the mailbox, which is why it rides on the projection as
        a runtime-only field rather than being persisted anywhere."""
        from flow_sdk.builtin.agent import Agent

        allocated = _patch_mailbox(monkeypatch, existing=DESCRIPTOR)

        mailbox = await Agent(id=AGENT_ID, name="mailer", remote=True).allocate_mailbox()

        assert mailbox.newly_allocated is False
        assert mailbox.address == DESCRIPTOR["address"]
        assert allocated == [], "a second address was allocated for an agent that had one"

    @pytest.mark.asyncio
    @pytest.mark.timeout(30)  # do not increase timeout without approval
    async def test_an_agent_without_one_gets_a_mailbox(self, monkeypatch):
        from flow_sdk.builtin.agent import Agent

        _patch_mailbox(monkeypatch, existing=None)

        mailbox = await Agent(id=AGENT_ID, name="mailer", remote=True).allocate_mailbox()

        assert mailbox.newly_allocated is True
        assert mailbox.address == DESCRIPTOR["address"]

    @pytest.mark.asyncio
    @pytest.mark.timeout(30)  # do not increase timeout without approval
    async def test_allocating_without_a_cloud_login_refuses_before_reaching_the_hub(self, monkeypatch):
        """The address costs money, so a logged-out caller must be stopped here
        rather than discovering it as a 401 halfway through allocation."""
        from flow_sdk.auth import LoginRequired
        from flow_sdk.builtin.agent import Agent

        allocated = _patch_mailbox(monkeypatch, existing=None, logged_in=False)

        with pytest.raises(LoginRequired):
            await Agent(id=AGENT_ID, name="mailer", remote=True).allocate_mailbox()
        assert allocated == []

    def test_the_action_is_routable_and_declares_no_parameters(self):
        """`agent.py` carries `from __future__ import annotations`, and the
        dispatcher resolves an annotated `request` by IDENTITY — so an annotated
        parameter 400s over HTTP while every direct-call test still passes."""
        import inspect

        from flow_sdk.actions.action_registry import action as registry
        from flow_sdk.builtin.agent import Agent

        assert "agent.allocate_mailbox" in registry.function_registry

        params = set(inspect.signature(Agent.allocate_mailbox_action).parameters) - {"self", "cls"}
        assert not params, f"allocate_mailbox_action declares {sorted(params)}"


def _patch_mailbox(monkeypatch, *, existing, logged_in=True):
    """Swap in a mailbox backend. Returns the list of agents it allocated for.

    Also stubs the two things allocation touches beyond the backend: the cloud
    login gate, and the local source it wires. Neither is what these tests are
    about — they pin the adopt-vs-allocate decision, and keeping them free of a
    database is what keeps that decision cheap to assert."""
    allocated: list[str] = []

    class _Driver:
        kind = "flowpad-hub"

        async def get_mailbox(self, agent_id):
            return existing

        async def enable_mailbox(self, agent_id, **_options):
            if not existing:
                allocated.append(agent_id)
            return DESCRIPTOR

    monkeypatch.setattr("flow_sdk.builtin.agent_mailbox_driver.get_agent_mailbox_driver", lambda *_a, **_k: _Driver())
    monkeypatch.setattr("flow_sdk.cli.auth.hub_login.hub_auth_available", lambda *_a, **_k: logged_in)

    async def _no_source(self):
        return None

    monkeypatch.setattr(AgentMailbox, "ensure_source", _no_source)
    return allocated

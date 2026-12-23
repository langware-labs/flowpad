"""The mailbox's policy is the Hub's, and the local copy is only a cache.

Step 2 moved the allowlist onto the Hub's ``AgentMailbox`` row. What has to hold
afterwards is narrow but load-bearing: the descriptor is where policy comes
from, a write goes to the Hub and adopts what the Hub stored (not what we sent),
and the local mirror exists solely so the per-message gate needs no network.
"""
from __future__ import annotations

import pytest

from flow_sdk.api.api_types.identifier import mint_uuid
from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.agent_mailbox import AgentMailbox

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval


def _descriptor(agent: Agent, **overrides) -> dict:
    base = {
        "typeid": f"agent_mailbox-{mint_uuid()}",
        "agent_typeid": str(agent.typeid),
        "address": "ada@agentmail.to",
        "display_name": "Ada",
        "provider": "agentmail",
        "provider_inbox_id": f"mbx-{mint_uuid()}",
        "status": "active",
    }
    base.update(overrides)
    return base


class _Hub:
    """A mailbox backend that stores policy the way the real Hub does."""

    kind = "flowpad-hub"

    def __init__(self, descriptor: dict):
        self.descriptor = dict(descriptor)
        self.configured: list[dict] = []

    async def configure_mailbox(self, agent_id, settings):
        self.configured.append(settings)
        if "allowed_senders" in settings:
            # The Hub normalizes; that is the whole reason the caller adopts the
            # response instead of trusting its own input.
            self.descriptor["allowed_senders"] = [
                str(a).strip().lower() for a in settings["allowed_senders"]
            ]
        if "filters" in settings:
            self.descriptor["filters"] = dict(settings["filters"])
        return dict(self.descriptor)

    async def enable_mailbox(self, agent_id, **_options):
        return dict(self.descriptor)

    async def get_mailbox(self, agent_id):
        return dict(self.descriptor)


def _patch(monkeypatch, hub: _Hub, *, wire_source: bool = False) -> None:
    monkeypatch.setattr(
        "flow_sdk.builtin.agent_mailbox_driver.get_agent_mailbox_driver", lambda *_a, **_k: hub
    )
    monkeypatch.setattr(
        "flow_sdk.cli.auth.hub_login.hub_auth_available", lambda *_a, **_k: True
    )

    if wire_source:
        return

    async def _no_source(self):
        return None

    monkeypatch.setattr(AgentMailbox, "ensure_source", _no_source)


async def test_policy_comes_from_the_descriptor():
    """The Hub row owns the allowlist, so the descriptor is where it is read."""
    agent = Agent(name="ada-policy")
    mailbox = AgentMailbox.from_hub_descriptor(
        _descriptor(agent, allowed_senders=["boss@corp.com"], filters={"labels": "received"}),
        agent_typeid=agent.typeid,
    )

    assert mailbox.allowed_senders == ["boss@corp.com"]
    assert mailbox.filters == {"labels": "received"}
    assert mailbox.allowed("boss@corp.com") is True
    assert mailbox.allowed("stranger@corp.com") is False


async def test_a_hub_without_policy_yields_a_closed_mailbox():
    """An older Hub carries no allowlist. That must read as CLOSED, never open."""
    agent = Agent(name="ada-old-hub")
    mailbox = AgentMailbox.from_hub_descriptor(_descriptor(agent), agent_typeid=agent.typeid)

    assert mailbox.allowed_senders == []
    assert mailbox.allowed("anyone@corp.com") is False


async def test_configure_writes_the_hub_and_adopts_what_it_stored(mail_db, monkeypatch):
    agent = Agent(name=f"ada-configure-{mint_uuid()[:8]}", remote=True)
    await agent.save()
    hub = _Hub(_descriptor(agent))
    _patch(monkeypatch, hub)

    mailbox = await AgentMailbox.for_agent(agent)
    await mailbox.configure(allowed_senders=["  Boss@Corp.com "], filters={"labels": "received"})

    assert hub.configured == [
        {"allowed_senders": ["  Boss@Corp.com "], "filters": {"labels": "received"}}
    ], "the write must reach the Hub"
    # Adopted from the Hub's response, not from what we sent.
    assert mailbox.allowed_senders == ["boss@corp.com"]
    assert mailbox.filters == {"labels": "received"}


async def test_the_local_copy_is_a_cache_the_gate_reads_without_a_network_call(
    mail_db, monkeypatch
):
    """The cache is what makes `allowed()` pure, and it lives on the mailbox's own
    local row so it is scoped — and invalidated — with the thing it describes."""
    from flow_sdk.builtin.data_source import DataSource

    agent = Agent(name=f"ada-cache-{mint_uuid()[:8]}", remote=True)
    await agent.save()
    hub = _Hub(_descriptor(agent))
    _patch(monkeypatch, hub, wire_source=True)

    mailbox = await AgentMailbox.for_agent(agent)
    await mailbox.ensure_source()
    await mailbox.configure(allowed_senders=["boss@corp.com"])

    source = await DataSource.find_for_account("cloud_email", "agent_id", agent.id)
    assert source.allowed_senders == ["boss@corp.com"], "the cache follows the Hub"
    # And the gate reads it back with no agent and no network.
    assert AgentMailbox.from_source(source).allowed("boss@corp.com") is True


async def test_allocating_with_an_allowlist_declares_it_at_the_hub(mail_db, monkeypatch):
    """`allocate_mailbox(allowed_senders=…)` is one call to the caller, and the
    policy still lands on the Hub — the mailbox has to exist before it can carry
    one, so the order is allocate then configure."""
    agent = Agent(name=f"ada-allocate-{mint_uuid()[:8]}", remote=True)
    await agent.save()
    hub = _Hub(_descriptor(agent))
    _patch(monkeypatch, hub)

    mailbox = await agent.allocate_mailbox(allowed_senders=["boss@corp.com"])

    assert hub.configured == [{"allowed_senders": ["boss@corp.com"]}]
    assert mailbox.allowed("boss@corp.com") is True


# --- what "target_not_found" actually meant ---------------------------------


class _HiddenAgentHub:
    """A hub that hides an agent the caller holds no role on.

    `HubErrorCode.TARGET_NOT_FOUND` is deliberately ambiguous — it covers both
    "no such agent" and "not yours" so existence does not leak. This fake is the
    second case, which is the one that used to end in a raw 409.
    """

    kind = "flowpad-hub"

    def __init__(self, *, visible_after_publish: bool):
        self.visible_after_publish = visible_after_publish
        self.probes = 0

    async def get_mailbox(self, agent_id):
        from flow_sdk.builtin.agent_mailbox_driver import AgentMailboxError, AgentMailboxErrorCode

        self.probes += 1
        if self.probes > 1 and self.visible_after_publish:
            return {
                "typeid": f"agent_mailbox-{mint_uuid()}",
                "agent_typeid": self._agent_typeid,
                "address": "ada@agentmail.to",
                "provider": "agentmail",
                "provider_inbox_id": "mbx-1",
                "status": "active",
            }
        exc = AgentMailboxError(401, "Target entity not found")
        exc.code = AgentMailboxErrorCode.TARGET_NOT_FOUND
        raise exc

    async def enable_mailbox(self, agent_id, **_options):
        return {
            "typeid": f"agent_mailbox-{mint_uuid()}",
            "agent_typeid": self._agent_typeid,
            "address": "ada@agentmail.to",
            "provider": "agentmail",
            "provider_inbox_id": "mbx-1",
            "status": "active",
        }


async def _absorbed_share(self):
    """The real `share()` on a 409: `idempotent=True` swallows it and flips remote."""
    self.remote = True


async def _refused_share(self):
    """A publish the hub refuses outright — `_unwrap`'s untyped ValueError."""
    raise ValueError('API returned status 409: {"detail":"A conflicting record already exists"}')


# Both shapes of "the hub already holds this id": the absorbed one is what the
# real `share()` does today; the refused one is what it did before 8621c5d33.
# Only the absorbed one went red against the real hub — the fake had kept the
# old shape, so this file stayed green while production lost the reason.
_CONFLICTING_SHARES = pytest.mark.parametrize("conflicting_share", [_absorbed_share, _refused_share], ids=["absorbed", "refused"])


async def _agent_that_cannot_publish(monkeypatch, hub, conflicting_share):
    """A local agent the hub already holds under someone else: `share()` conflicts."""
    agent = Agent(name=f"ada-hidden-{mint_uuid()[:8]}")
    await agent.save()
    hub._agent_typeid = str(agent.typeid)

    monkeypatch.setattr(Agent, "share", conflicting_share)
    _patch(monkeypatch, hub, wire_source=True)
    return agent


@_CONFLICTING_SHARES
async def test_an_agent_owned_by_someone_else_says_so(mail_db, monkeypatch, conflicting_share):
    """The failure a person can act on, not the database's word for it.

    Publishing is the right answer to "no such agent" and guaranteed to conflict
    on "not yours" — so a 409 out of `share()` must not reach the user as
    "a conflicting record already exists", which describes a constraint rather
    than anything they can do.
    """
    from flow_sdk.builtin.agent_mailbox_driver import AgentMailboxError, AgentMailboxErrorCode

    hub = _HiddenAgentHub(visible_after_publish=False)
    agent = await _agent_that_cannot_publish(monkeypatch, hub, conflicting_share)

    with pytest.raises(AgentMailboxError) as raised:
        await agent.allocate_mailbox()

    # The CODE, not the sentence: the sentence is product copy on its way to a
    # toast, so asserting it would go red on a rewording and — worse — a
    # "conflicting record not in message" check passes vacuously the day the hub
    # rewords its own 409.
    assert raised.value.code == AgentMailboxErrorCode.FOREIGN_TARGET
    assert raised.value.status_code == 403
    assert agent.remote is False, "a failed adoption must not leave the agent marked published"


@_CONFLICTING_SHARES
async def test_an_agent_published_from_another_instance_is_adopted(mail_db, monkeypatch, conflicting_share):
    """The same 409, the other meaning: the row is OURS, published elsewhere.
    Re-probing after the conflict is what tells the two apart."""
    hub = _HiddenAgentHub(visible_after_publish=True)
    agent = await _agent_that_cannot_publish(monkeypatch, hub, conflicting_share)

    mailbox = await agent.allocate_mailbox()

    assert mailbox.address == "ada@agentmail.to"
    assert agent.remote is True
    assert hub.probes == 2, "the second probe is what resolved the ambiguity"


# ── the two directions: Receiving and Sending lists ───────────────────────────


async def test_receiving_blocked_wins_and_a_domain_entry_admits_its_domain():
    from flow_sdk.builtin.agent_mailbox import sender_allowed

    allowed, blocked = ["Ami@Langware.ai", "@partner.io"], ["spam@partner.io"]
    assert sender_allowed(allowed, " ami@langware.AI", blocked)
    assert sender_allowed(allowed, "anyone@partner.io", blocked), "an @domain entry admits the whole domain"
    assert not sender_allowed(allowed, "spam@partner.io", blocked), "Blocked wins over an allowed domain"
    assert not sender_allowed(allowed, "x@partner.io.evil.com", blocked), "a domain matches exactly, not as a suffix"
    assert not sender_allowed([], "ami@langware.ai"), "an empty Allowed list admits nobody"


async def test_the_descriptor_carries_both_directions_and_an_old_hub_reads_open_for_sending():
    agent = Agent(id=mint_uuid(), name="ada")
    mailbox = AgentMailbox.from_hub_descriptor(
        _descriptor(agent, allowed_recipients=["eran@langware.ai"], blocked_senders=["@spam.io"], open_recipients=False),
        agent_typeid=agent.typeid,
    )
    wire = mailbox.descriptor()
    assert wire["allowed_recipients"] == ["eran@langware.ai"] and wire["open_recipients"] is False
    assert wire["blocked_senders"] == ["@spam.io"]
    assert AgentMailbox.from_hub_descriptor(_descriptor(agent), agent_typeid=agent.typeid).open_recipients is True



async def test_an_html_only_send_gets_its_plain_text_from_the_html():
    """`flow source send --html-file` alone is a valid email: its plain part is the HTML's text."""
    from flow_sdk.builtin.source_messaging import _plain_text_of

    text = _plain_text_of("<style>p{color:red}</style><h2>GTM weekly</h2><p>New visitors 41 &middot; Sign-ups 1</p>")
    assert text.splitlines()[0].strip() == "GTM weekly"
    assert "New visitors 41 · Sign-ups 1" in text and "color" not in text

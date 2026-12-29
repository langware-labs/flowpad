"""The deploy dialog's Agent mode reaches the hub: the desktop's ``deploy`` takes the fields and passes them on.

Before this the desktop's ``DeployRequest`` forbade them, so Launch in Private mode answered 400 and never deployed.
"""

import pytest
from pydantic import ValidationError

from flow_sdk.builtin.agent_cloud_deploy import DeployRequest
from flow_sdk.schema.data_spec.dependency_spec import DependencySpec


def test_private_mode_fields_are_taken_and_passed_on():
    body = DeployRequest(
        provider="e2b", agent_mode="private", channels=["email", "slack", "chat_api"], idle_pause_seconds=900
    )
    assert body.mode_fields == {
        "agent_mode": "private",
        "channels": ["email", "slack", "chat_api"],
        "idle_pause_seconds": 900,
    }


def test_no_mode_sends_nothing_so_the_hub_keeps_shared():
    assert DeployRequest(provider="e2b").mode_fields == {}


def test_an_own_machine_is_taken_and_passed_on():
    """Deploying on the person's own machine named its node, which the desktop's request used to refuse (400)."""
    body = DeployRequest(node_id="602439cd-5279-4a0f-b48a-efc318b72585", confirm_move=True, move_sharing="close")
    assert body.mode_fields == {
        "node_id": "602439cd-5279-4a0f-b48a-efc318b72585",
        "confirm_move": True,
        "move_sharing": "close",
    }


def test_an_unknown_mode_or_channel_is_refused():
    with pytest.raises(ValidationError):
        DeployRequest(agent_mode="public")
    with pytest.raises(ValidationError):
        DeployRequest(agent_mode="private", channels=["fax"])


def test_a_hub_private_template_keeps_its_mode_here():
    """The desktop copies the hub's row by its fields: one it lacked was dropped, and a private template read as
    shared on every screen (its chat went to a machine a template never has)."""
    from flow_sdk.builtin.deployment import Deployment

    target = {"provider": "e2b", "scope": "s"}
    row = Deployment(
        name="x",
        target=target,
        agent_mode="private",
        channels=["email", "chat_api"],
        idle_pause_seconds=900,
        template_deployment_id=None,
        person_key=None,
    )
    assert (row.agent_mode, row.channels, row.idle_pause_seconds) == ("private", ["email", "chat_api"], 900)
    assert Deployment(name="x", target=target).agent_mode == "shared"


async def test_a_private_plan_names_no_help_desks_and_a_shared_one_still_does(monkeypatch):
    """The hub refuses desks on a private template (409): a private plan never asks; a shared plan still sends its
    list, empty included (that un-staffs the desks the agent dropped)."""
    from types import SimpleNamespace

    from flow_sdk.builtin import project as project_module
    from flow_sdk.builtin.deployment import Deployment
    from flow_sdk.cloud_client.hub_proxy import HubProxy

    sent: list[dict] = []

    async def call(method, kind, entity_id, action, payload=None, **_):
        sent.append(payload)
        return {"deployment": {"id": "d"}}

    async def adopt(data, element=None):
        return SimpleNamespace(id="d")

    monkeypatch.setattr(HubProxy, "call", staticmethod(call))
    monkeypatch.setattr(Deployment, "adopt_from_hub", staticmethod(adopt))
    agent = SimpleNamespace(typeid="agent-x")

    async def none_specs():
        return []

    agent.webhook_specs, agent.hub_desks = none_specs, none_specs
    project = project_module.Project(name="p")
    await project.plan_deployment("production", provider="e2b", main_agent=agent, mode_fields={"agent_mode": "private"})
    await project.plan_deployment("production", provider="e2b", main_agent=agent)
    await project.plan_deployment("production", provider="e2b")
    assert "help_desks" not in sent[0] and sent[0]["agent_mode"] == "private"
    assert sent[1]["help_desks"] == []
    assert "help_desks" not in sent[2], "no agent answers, so none staffs a desk: the hub has nobody to give a role"


async def test_a_new_private_deployment_gives_each_person_a_budget_when_the_deploy_names_none(monkeypatch):
    """``flow agent deploy --mode private`` names no budget: one person could use up the owner's for everyone."""
    from types import SimpleNamespace

    from flow_sdk.builtin.agent_cloud_deploy import _UNSET, DeployContext, _person_allocation
    from flow_sdk.instance_settings import llm_endpoint

    async def budgets():
        return [
            SimpleNamespace(typeid="llm_endpoint-spend-only", enabled=True, can_allocate=False),
            SimpleNamespace(typeid="llm_endpoint-mine", enabled=True, can_allocate=True),
        ]

    monkeypatch.setattr(llm_endpoint, "fetch_hub_llm_endpoints", budgets)
    agent = SimpleNamespace(model=None)

    async def sent(mode, allocation=_UNSET, deployment_id=None):
        ctx = DeployContext(None, agent, None, None, None, allocation, mode_fields={"agent_mode": mode})
        return await _person_allocation(ctx, deployment_id)

    given = await sent("private")
    assert (given.source, given.cost_usd_per_day, given.model) == ("llm_endpoint-mine", 2, "md")
    assert await sent("private", allocation=None) is None, "released on purpose"
    assert await sent("private", deployment_id="d") is _UNSET, "one that exists keeps its budget"
    assert await sent("shared") is _UNSET
    # A budget pinned to another name is refused by the hub, and nobody gets a machine.
    for named, size in (("lg", "lg"), ("haiku", "sm"), ("sonnet", "md"), ("claude-opus-5-5", "md"), ("na", "md")):
        agent.model = named
        assert (await sent("private")).model == size, named


async def test_planning_a_private_row_again_names_no_desks_and_says_only_what_was_asked(monkeypatch):
    """The hub keeps what a re-plan does not say; the app only has to know the row is private (no help desks)."""
    from types import SimpleNamespace

    from flow_sdk.builtin import project as project_module
    from flow_sdk.builtin.deployment import Deployment
    from flow_sdk.cloud_client.hub_proxy import HubProxy

    sent: list[dict] = []

    async def call(method, kind, entity_id, action, payload=None, **_):
        sent.append(payload)
        return {"deployment": {"id": "d"}}

    async def adopt(data, element=None):
        return SimpleNamespace(id="d")

    async def get_by_id(deployment_id):
        return SimpleNamespace(agent_mode="private")

    async def none_specs():
        return []

    monkeypatch.setattr(HubProxy, "call", staticmethod(call))
    monkeypatch.setattr(Deployment, "adopt_from_hub", staticmethod(adopt))
    monkeypatch.setattr(Deployment, "get_by_id", staticmethod(get_by_id))
    agent = SimpleNamespace(typeid="agent-x", webhook_specs=none_specs, hub_desks=none_specs)

    await project_module.Project(name="p").plan_deployment(deployment_id="d", main_agent=agent)

    assert not {"help_desks", "identity", "agent_mode", "main_agent_overrides"} & set(sent[0])


async def test_a_typed_bare_variable_is_declared_for_the_person_and_stored_on_the_placement(monkeypatch):
    """A ``variable`` requirement has no credential to fill: the deploy declares one outside the checkout."""
    from types import SimpleNamespace

    from flow_sdk.builtin import agent_cloud_deploy, credential_service

    saved: list[dict] = []

    async def nothing(*_, **__):
        return None

    async def save(**kwargs):
        saved.append(kwargs)

    monkeypatch.setattr(credential_service, "credential_named", nothing)
    monkeypatch.setattr(credential_service, "template_named", nothing)
    monkeypatch.setattr(credential_service, "save_credential", save)
    monkeypatch.setattr("flow_sdk.secrets.hub.save_vault_refs", nothing)
    ctx = SimpleNamespace(
        values={"GCP_KEY": {"GCP_KEY": "v"}},
        references={},
        project=SimpleNamespace(id="p"),
        deployment=SimpleNamespace(id="d"),
    )
    await agent_cloud_deploy._store_values(ctx)
    assert [(s["scope"], s["deployment_id"], s["values"], s["auto_declare"]) for s in saved] == [
        ("user", "d", {"GCP_KEY": "v"}, True)
    ]


async def test_a_typed_value_of_an_undeclared_credential_is_declared_under_its_own_name(monkeypatch):
    """An agent can require ``e2b`` with no credential asset behind it: the deploy declares it, named, for the person."""
    from types import SimpleNamespace

    from flow_sdk.builtin import agent_cloud_deploy, credential_service

    saved: list[dict] = []

    async def nothing(*_, **__):
        return None

    async def save(**kwargs):
        saved.append(kwargs)

    monkeypatch.setattr(credential_service, "credential_named", nothing)
    monkeypatch.setattr(credential_service, "template_named", nothing)
    monkeypatch.setattr(credential_service, "save_credential", save)
    monkeypatch.setattr("flow_sdk.secrets.hub.save_vault_refs", nothing)
    ctx = SimpleNamespace(
        values={"e2b": {"E2B_API_KEY": "v"}},
        references={},
        project=SimpleNamespace(id="p"),
        deployment=SimpleNamespace(id="d"),
    )
    await agent_cloud_deploy._store_values(ctx)
    assert [(s["manifest"], s["scope"], s["values"]) for s in saved] == [
        ({"name": "e2b", "vars": {"E2B_API_KEY": {}}}, "user", {"E2B_API_KEY": "v"})
    ]


def test_a_value_can_be_named_by_its_vault_key_instead_of_typed():
    body = DeployRequest(references={"notion": {"NOTION_API_KEY": {"vault": "personal", "key": "NOTION_API_KEY"}}})
    ref = body.references["notion"]["NOTION_API_KEY"]
    assert (ref.vault, ref.key) == ("personal", "NOTION_API_KEY")
    with pytest.raises(ValidationError):
        DeployRequest(references={"notion": {"X": {"vault": "personal"}}})


async def test_vault_has_answers_found_not_found_and_not_signed_in(monkeypatch):
    from pydantic import SecretStr

    from flow_sdk.builtin import credential_service as cs

    class Store:
        def __init__(self, fail=None):
            self.fail = fail

        async def load(self, keys):
            if self.fail:
                raise self.fail
            return {k: SecretStr("x") for k in keys if k == "HELD"}

    async def project(_):
        return None

    from flow_sdk.schema.data_spec.secret_vault_spec import SecretVaultSpec, VaultAccess, VaultAccessSpec
    from flow_sdk.secrets import access as vault_access
    from flow_sdk.secrets import managers

    state = VaultAccess.OPEN

    async def access(_vault):
        return VaultAccessSpec(state=state)

    monkeypatch.setattr(cs, "_project_of", project)
    monkeypatch.setattr(
        cs, "_vault_specs", lambda p: {"personal": SecretVaultSpec(manager="onepassword", config={"vault": "v"})}
    )
    monkeypatch.setattr(managers, "store_for", lambda vault: Store())
    monkeypatch.setattr(vault_access, "access_of", access)
    assert (await cs.vault_has("p", "personal", "HELD"))["found"] is True
    assert (await cs.vault_has("p", "personal", "NOPE"))["reason"] == "not_found"
    assert (await cs.vault_has("p", "other", "HELD"))["reason"] == cs.VaultKeyAnswer.UNKNOWN_VAULT
    assert (await cs.vault_has("p", "personal", " "))["reason"] == cs.VaultKeyAnswer.NO_KEY
    state = VaultAccess.SEALED
    monkeypatch.setattr(managers, "store_for", lambda vault: Store(AssertionError("asked while sealed")))
    assert (await cs.vault_has("p", "personal", "HELD"))["reason"] == "not_signed_in"
    state = VaultAccess.OPEN
    monkeypatch.setattr(
        managers, "store_for", lambda vault: Store(cs.CredentialError("sign in", code="needs_connection"))
    )
    answer = await cs.vault_has("p", "personal", "HELD")
    assert answer["found"] is False and answer["reason"] == "not_signed_in"


async def test_the_hub_makes_the_cloud_key_only_when_asked(monkeypatch):
    from types import SimpleNamespace

    from flow_sdk.builtin import agent_cloud_deploy as acd
    from flow_sdk.builtin.deployment import Deployment
    from flow_sdk.cloud_client.hub_proxy import HubProxy

    calls = []

    async def call(method, *parts, payload=None, **kw):
        calls.append((method, parts, payload))
        return {}

    monkeypatch.setattr(HubProxy, "call", call)
    row = Deployment(name="d", target={"provider": "e2b", "scope": "s"})
    agent = SimpleNamespace(
        dependencies={"gcp": DependencySpec(credential="gcp", vars={"MY_SA": "MY_SA"}, hub_made=True)}
    )
    await acd._make_monitor_key(SimpleNamespace(monitor_key=False, deployment=row, agent=agent))
    assert calls == []
    await acd._make_monitor_key(SimpleNamespace(monitor_key=True, deployment=row, agent=agent))
    assert calls == [("POST", ("deployment", row.id, "monitor-key"), {"variable": "MY_SA"})]


async def test_a_refused_monitor_key_says_what_to_do_about_it(monkeypatch):
    from types import SimpleNamespace

    from flow_sdk.builtin import agent_cloud_deploy as acd
    from flow_sdk.builtin.deployment import Deployment
    from flow_sdk.cloud_client.hub_proxy import HubProxy
    from flow_sdk.cloud_client.shared.errors import HubError

    async def refuse(*_a, **_kw):
        data = {"error_code": acd.MonitorKeyRefusal.VARIABLE_IS_PLAIN, "variable": "MY_SA"}
        raise HubError(409, "MY_SA is a plain value here, not a secret", code=data["error_code"], data=data)

    monkeypatch.setattr(HubProxy, "call", refuse)
    row = Deployment(name="d", target={"provider": "e2b", "scope": "s"})
    with pytest.raises(RuntimeError, match="MY_SA is set on this deployment as a plain value. Delete it in"):
        await acd._make_monitor_key(
            SimpleNamespace(monitor_key=True, deployment=row, agent=SimpleNamespace(dependencies={}))
        )

"""The deploy dialog's Agent mode reaches the hub: the desktop's ``deploy`` takes the fields and passes them on.

Before this the desktop's ``DeployRequest`` forbade them, so Launch in Private mode answered 400 and never deployed.
"""

import pytest
from pydantic import ValidationError

from flow_sdk.builtin.agent_cloud_deploy import DeployRequest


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
    assert DeployRequest(node_id="602439cd-5279-4a0f-b48a-efc318b72585").mode_fields == {
        "node_id": "602439cd-5279-4a0f-b48a-efc318b72585"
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
    assert "help_desks" not in sent[0] and sent[0]["agent_mode"] == "private"
    assert sent[1]["help_desks"] == []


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


async def test_a_reference_is_written_to_the_credential_and_no_value_is_read(monkeypatch):
    from flow_sdk.builtin import credential_service as cs
    from flow_sdk.schema.data_spec.secret_vault_spec import SecretRefSpec

    class Var:
        secret_ref = None

    class Spec:
        vars = {"V": Var()}

    written = {}

    async def named(*a, **k):
        return Spec()

    async def write(spec, refs):
        written.update(refs)

    monkeypatch.setattr(cs, "credential_named", named)
    monkeypatch.setattr(cs, "_write_refs", write)
    ref = SecretRefSpec(vault="personal", key="HELD")
    await cs.set_credential_refs("c", {"V": ref}, project=None)
    assert written == {"V": ref}
    with pytest.raises(cs.CredentialError, match="not a variable"):
        await cs.set_credential_refs("c", {"X": ref}, project=None)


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

    monkeypatch.setattr(cs, "_project_of", project)
    monkeypatch.setattr(cs, "_vault_specs", lambda p: {"personal": object()})
    monkeypatch.setattr(cs, "_vault_store", lambda vaults, name: Store())
    assert (await cs.vault_has("p", "personal", "HELD"))["found"] is True
    assert (await cs.vault_has("p", "personal", "NOPE"))["reason"] == "not_found"
    monkeypatch.setattr(
        cs, "_vault_store", lambda vaults, name: Store(cs.CredentialError("sign in", code="needs_connection"))
    )
    answer = await cs.vault_has("p", "personal", "HELD")
    assert answer["found"] is False and answer["reason"] == "not_signed_in"


async def test_the_hub_makes_the_cloud_key_only_when_asked(monkeypatch):
    from types import SimpleNamespace

    from flow_sdk.builtin import agent_cloud_deploy as acd
    from flow_sdk.cloud_client.hub_proxy import HubProxy

    calls = []

    async def call(method, *parts, **kw):
        calls.append((method, parts))
        return {}

    monkeypatch.setattr(HubProxy, "call", call)
    await acd._make_monitor_key(SimpleNamespace(monitor_key=False, deployment=SimpleNamespace(id="d")))
    assert calls == []
    await acd._make_monitor_key(SimpleNamespace(monitor_key=True, deployment=SimpleNamespace(id="d")))
    assert calls == [("POST", ("deployment", "d", "monitor-key"))]

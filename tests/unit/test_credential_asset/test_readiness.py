"""An agent's requirements — derived from what it owns, shipped with it — and one deployment's readiness.

Three sources on one agent: one reading a credential (a key: present = ``declared``, never verifiable),
one needing an OAuth permission (``verified`` against the held connection's scopes, else ``missing``),
and one needing an API-key permission (``declared`` when the variable that grants it is present).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from flow_sdk.builtin.agent import Agent
from flow_sdk.builtin.credential_service import save_credential
from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.builtin.readiness import _local_funding_item, readiness, refresh_requirements, requirements
from flow_sdk.dependencies.declared import dependencies_of_auth
from flow_sdk.ingest.driver_runtime import DRIVERS
from flow_sdk.ingest.testing import make_data_source
from flow_sdk.schema.data_spec.connection_spec import ConnectionSpec
from flow_sdk.schema.data_spec.data_driver_spec import CURRENT_SCHEMA, AuthSpec, DataDriverSpec
from flow_sdk.schema.data_spec.dependency_spec import DependencySpec
from flow_sdk.sources.families import RecordSource
from tests.utils.connection_rows import fake_connections

pytestmark = [pytest.mark.asyncio, pytest.mark.timeout(30)]  # do not increase timeout without approval

DRIVE = "https://www.googleapis.com/auth/drive.readonly"


@pytest.fixture(autouse=True)
def _no_local_funding(monkeypatch):
    """These pin the agent's OWN requirements. Whether this computer can pay for a turn is the
    funding layer's question, pinned below (`test_local_funding_*`)."""
    import flow_sdk.builtin.readiness as readiness_mod

    async def _unknown(_agent, _project):
        return None

    monkeypatch.setattr(readiness_mod, "_local_funding_item", _unknown)


class _Keyed(RecordSource):
    provider = "ready-keyed"


class _Drive(RecordSource):
    provider = "ready-drive"


class _Voice(RecordSource):
    provider = "ready-voice"


@pytest.fixture
def drivers():
    manifests = {
        _Keyed: DataDriverSpec(name=_Keyed.provider, schema=CURRENT_SCHEMA,
                               dependencies=dependencies_of_auth(AuthSpec(credential="stripe", vars={"key": "STRIPE_KEY"}))),
        _Drive: DataDriverSpec(name=_Drive.provider, schema=CURRENT_SCHEMA, dependencies=dependencies_of_auth(AuthSpec(connector="google", scopes=[DRIVE])),
                               permissions={"permission.google.drive.read": {"mechanism": "oauth", "oauth_scopes": [DRIVE]}}),
        _Voice: DataDriverSpec(name=_Voice.provider, schema=CURRENT_SCHEMA, dependencies=dependencies_of_auth(AuthSpec(env=["READY_OPENAI_KEY"])),
                               permissions={"permission.openai.ready_test": {"mechanism": "api_key", "api_key": "READY_OPENAI_KEY"}}),
    }
    for cls, manifest in manifests.items():
        DataDriver.register(DataDriver.for_class(cls, manifest=manifest))
    yield
    for cls in manifests:
        DRIVERS.unregister(cls.provider)


async def _agent(project) -> Agent:
    agent = Agent(name="ready-agent", project_id=str(project.id))
    await agent.save()
    for cls in (_Keyed, _Drive, _Voice):
        await make_data_source(cls.provider, name=f"{cls.provider} source", owner=f"agent-{agent.id}").save()
    return agent


def _manifest(name: str, *env_vars: str) -> dict:
    return {"name": name, "vars": {v: {"label": v} for v in env_vars}, "setup": f"`flow credentials set {name} --stdin`."}


async def test_requirements_are_derived_from_what_the_agent_owns(project, drivers):
    agent = await _agent(project)
    await save_credential(scope="project", project_id=str(project.id), manifest=_manifest("openai-test", "READY_OPENAI_KEY"))

    got = {(r.kind, r.name): r for r in await requirements(agent)}

    assert set(got) == {
        ("credential", "stripe"),
        ("permission", "permission.google.drive.read"),
        ("permission", "permission.openai.ready_test"),
        ("credential", "openai-test"),
    }
    assert got[("credential", "stripe")].vars == ["STRIPE_KEY"]
    assert got[("credential", "openai-test")].vars == ["READY_OPENAI_KEY"], "a named variable maps to the credential declaring it"
    assert all(r.derived for r in got.values())


async def test_readiness_per_item_and_it_changes_as_values_and_grants_arrive(project, drivers, monkeypatch):
    agent = await _agent(project)
    rows = {"google": ConnectionSpec(provider="google", display_name="Google", connected=False)}
    fake_connections(monkeypatch, rows)

    before = {i.requirement.name: i for i in (await readiness(agent)).items}
    assert {n: i.status for n, i in before.items()} == {
        "stripe": "missing", "permission.google.drive.read": "missing", "permission.openai.ready_test": "missing",
        "READY_OPENAI_KEY": "missing",  # nothing declares it yet: a bare variable
    }
    assert before["permission.google.drive.read"].fix == "flow connections connect google"

    await save_credential(scope="project", project_id=str(project.id), manifest=_manifest("stripe", "STRIPE_KEY"),
                          values={"STRIPE_KEY": "sk-test-never-shown"})
    await save_credential(scope="project", project_id=str(project.id), manifest=_manifest("openai-test", "READY_OPENAI_KEY"),
                          values={"READY_OPENAI_KEY": "k"})
    rows["google"] = ConnectionSpec(provider="google", display_name="Google", connected=True, scopes=(DRIVE,))

    after = await readiness(agent)
    assert {i.requirement.name: i.status for i in after.items} == {
        "stripe": "declared", "permission.google.drive.read": "verified",
        "permission.openai.ready_test": "declared", "openai-test": "declared",
    }
    assert after.ready and "sk-test-never-shown" not in after.model_dump_json()


async def test_inline_credential_reads_the_held_method_by_variable_name(project):
    login = DependencySpec(optional=True, vars={"key": "API_KEY", "token": "API_TOKEN"}, credential={
        "name": "access", "schema": 3, "vars": {"API_KEY": {}, "API_TOKEN": {}},
        "signin_methods": {"key": {"vars": ["API_KEY"]}, "token": {"vars": ["API_TOKEN"]}},
    })
    agent = Agent(name="reader", project_id=str(project.id), dependencies={"login": login})
    (Path(project.fs_storage_mount_path) / ".env.local").write_text("API_TOKEN=fixture\n")

    (item,) = (await readiness(agent, project=project)).items

    assert item.requirement.name == "access" and item.requirement.optional
    assert (item.status, item.vars) == ("declared", ["API_TOKEN"])
    assert "inline" not in item.requirement.model_dump()


async def test_an_oauth_grant_without_the_scope_is_missing_and_says_which(project, drivers, monkeypatch):
    agent = await _agent(project)
    fake_connections(monkeypatch, {"google": ConnectionSpec(provider="google", display_name="Google", connected=True, scopes=())})

    drive = next(i for i in (await readiness(agent)).items if i.requirement.name == "permission.google.drive.read")
    assert (drive.status, drive.fix) == ("missing", f"reconnect google, granting {DRIVE}")


async def test_authored_requirements_are_kept_and_refresh_writes_them_to_the_agent(project, drivers):
    agent = await _agent(project)
    agent.dependencies = {"sentry": DependencySpec(
        credential={"name": "sentry", "schema": 2, "vars": {"SENTRY_DSN": {}}}, why="error reports")}
    await agent.save()

    assert await refresh_requirements(agent)
    names = [(r.kind, r.name, r.derived) for r in (await Agent.get_by_id(agent.id)).requirements]
    assert ("variable", "SENTRY_DSN", False) in names and ("credential", "stripe", True) in names
    assert not await refresh_requirements(agent), "nothing changed, nothing written"


# ── this computer's funding ──────────────────────────────────────────────────


def _funding(monkeypatch, *, resolved: dict, blocked: dict, default: str = "harness.claude.cli"):
    import flow_sdk.builtin.agentic_process.cli_drivers.hub_endpoint_binding as binding
    from flow_sdk.schema.data_spec.llm_source_spec import DefaultFundingSpec, FundingStatusSpec, LLMSource

    picks = {k: LLMSource(endpoint_typeid=v["name"], name=v["name"]) for k, v in resolved.items()}

    async def _funding_status(*, refresh=False, scope=None):
        return FundingStatusSpec(
            sources={}, resolved=picks, blocked=blocked, notes={}, endpoints={}, available=[], active_for=[],
            default=DefaultFundingSpec(
                kind=default, installed=True, source=picks.get(default), reason=blocked.get(default, "")
            ),
        )

    monkeypatch.setattr(binding, "funding_status", _funding_status)


async def test_local_funding_names_the_source_that_pays_for_the_agents_harness(monkeypatch):
    _funding(monkeypatch, resolved={"harness.codex.cli": {"name": "openrouter key"}}, blocked={})

    item = await _local_funding_item(Agent(name="a", worker_type="codex"), None)

    assert (item.status, item.where) == ("verified", "openrouter key")


async def test_local_funding_is_missing_with_the_resolvers_reason_for_the_default_harness(monkeypatch):
    """An agent that names no harness runs on the user's default; the reason is the resolver's."""
    _funding(monkeypatch, resolved={}, blocked={"harness.claude.cli": "claude is signed out"})

    item = await _local_funding_item(Agent(name="a"), None)

    assert item.status == "missing" and "claude is signed out" in item.fix


def test_an_optional_need_is_suggested_and_never_blocks_a_deploy():
    from flow_sdk.schema.data_spec.requirement_spec import ReadinessItemSpec, RequirementSpec

    def item(optional: bool) -> ReadinessItemSpec:
        need = RequirementSpec(kind="connection", name="google", group="gmail", optional=optional)
        return ReadinessItemSpec(requirement=need, status="missing")

    assert item(optional=False).blocks and not item(optional=True).blocks


@pytest.mark.parametrize("optional_first", [True, False], ids=["optional-first", "required-first"])
async def test_missing_connections_block_by_group_in_either_order(project, optional_first):
    from flow_sdk.schema.data_spec.requirement_spec import ReadinessItemSpec

    drive = DependencySpec(connection={"provider": "google", "group": "drive", "scopes": [DRIVE]}, optional=True)
    mail = DependencySpec(connection={"provider": "google", "group": "gmail", "scopes": ["https://www.googleapis.com/auth/gmail.modify"]})
    deps = {"files": drive, "suggested": mail.model_copy(update={"optional": True}), "mail": mail}
    agent = Agent(name="reader", project_id=str(project.id))
    agent.dependencies = deps if optional_first else dict(reversed(deps.items()))

    missing = [ReadinessItemSpec(requirement=r, status="missing") for r in await requirements(agent, project)]
    assert sorted((i.requirement.group, i.requirement.scopes, i.blocks) for i in missing) == [
        ("drive", [DRIVE], False),
        ("gmail", ["https://www.googleapis.com/auth/gmail.modify"], True),
    ]


async def test_optional_write_access_stays_out_of_required_scopes(project):
    from flow_sdk.builtin.project_setup import collect_requirements

    agent = Agent(name="reader", project_id=str(project.id))
    agent.dependencies = {
        "editor": DependencySpec(connection={"provider": "github", "scopes": ["read", "write"]}, optional=True),
        "reader": DependencySpec(connection={"provider": "github", "scopes": ["read"]}),
    }
    await agent.save()
    expected = [(False, ["read"]), (True, ["write"])]
    assert sorted((r.optional, r.scopes) for r in await requirements(agent, project)) == expected
    assert sorted((not r.required, r.scopes) for r in await collect_requirements(project) if r.is_oauth) == expected


async def test_a_credential_whose_sign_in_is_a_connection_reads_as_that_connections_need(project, drivers, monkeypatch):
    agent = await _agent(project)
    fake_connections(monkeypatch, {})
    await save_credential(scope="project", project_id=str(project.id), manifest={
        "name": "stripe", "setup": "Sign in, or paste a key.", "recommended": "signin", "vars": {"STRIPE_KEY": {"label": "API key"}},
        "signin_methods": {
            "signin": {"label": "Sign in", "connection": {"provider": "stripe", "group": "payments"}},
            "key": {"label": "API key", "vars": ["STRIPE_KEY"]},
        },
    })

    stripe = next(i for i in (await readiness(agent)).items if i.requirement.name == "stripe")
    assert (stripe.status, stripe.fix) == ("missing", "flow connections connect stripe --group payments")

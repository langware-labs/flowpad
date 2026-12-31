"""One dependency shape: every asset's needs — flow.json, a driver's auth and permissions, a source's
capabilities, an agent's requirements — read into ``DependencySpec`` (``flow_sdk/dependencies/declared.py``)."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from flow_sdk.dependencies.declared import declared_dependencies, dependencies_of_auth, of_driver
from flow_sdk.schema.data_spec.agent_spec import AgentSpec
from flow_sdk.schema.data_spec.credential_spec import CredentialSpec
from flow_sdk.schema.data_spec.data_driver_spec import DataDriverSpec
from flow_sdk.schema.data_spec.data_source_spec import DataSourceSpec
from flow_sdk.schema.data_spec.dependency_spec import DependencySpec, DependentSpec
from flow_sdk.schema.data_spec.flow_json_spec import AssetFlowJsonSpec, FlowJsonSpec

ID = "data_source-7c1e2a40-1111-4111-8111-111111111111"
SYSTEM = Path(__file__).resolve().parents[2] / "flow_sdk" / "system_projects"
DRIVERS = sorted(p for p in SYSTEM.rglob("data_driver/*/data_driver.json") if "node_modules" not in p.parts)


@pytest.mark.parametrize(
    ("entry", "target"),
    [
        ({"ref": ID}, "ref"),
        ({"source": "git+https://github.com/acme/handbook#main", "path": "legal"}, "source"),
        ({"kind": "data_source", "match": {"provider": "gmail"}}, "kind"),
        ({"kind": "capability", "match": "gmail"}, "kind"),
        ({"credential": "gmail"}, "credential"),
        ({"credential": {"name": "keys", "schema": 2, "vars": {"OPENAI_API_KEY": {}}}}, "credential"),
        ({"connection": {"provider": "google", "group": "gmail", "scopes": ["https://www.googleapis.com/auth/gmail.modify"]}}, "connection"),
    ],
)
def test_an_entry_names_exactly_one_target(entry, target):
    dep = DependencySpec.model_validate(entry)
    assert dep.target == target
    assert isinstance(dep.credential, (str, CredentialSpec, type(None)))


@pytest.mark.parametrize(
    "entry",
    [
        {},
        {"ref": ID, "kind": "data_source"},
        {"match": {"provider": "gmail"}, "credential": "gmail"},
        {"ref": "not-an-id"},
        {"source": ID},
        {"ref": ID, "path": "sub"},
        {"connection": {"provider": " "}},
        {"ref": ID, "stray": 1},
    ],
)
def test_a_malformed_entry_is_refused(entry):
    with pytest.raises(ValidationError):
        DependencySpec.model_validate(entry)


def test_a_bare_string_is_an_id_or_a_location():
    assert DependencySpec.of(ID).ref == ID
    assert DependencySpec.of("hub:8c1f0b2e-1111-4111-8111-111111111111").source.startswith("hub:")


def test_flow_json_takes_every_target_and_walks_only_ids_and_locations():
    doc = {
        "dependencies": {"kb": ID, "mail": {"kind": "data_source", "match": {"provider": "gmail"}}},
        "optionalDependencies": {"google": {"connection": {"provider": "google", "group": "gmail"}}},
    }
    spec = AssetFlowJsonSpec.model_validate(doc)
    assert [e.name for e in spec.entries()] == ["kb"]
    declared = spec.declared()
    assert {k: (d.target, d.optional) for k, d in declared.items()} == {
        "kb": ("ref", False), "mail": ("kind", False), "google": ("connection", True),
    }
    assert spec.to_document() == doc
    assert AssetFlowJsonSpec.model_validate(spec.to_document()) == spec


def test_only_a_project_root_names_a_location():
    located = {"dependencies": {"handbook": {"source": "git+https://github.com/acme/handbook#main", "path": "legal"}}}
    with pytest.raises(ValidationError):
        AssetFlowJsonSpec.model_validate(located)
    assert FlowJsonSpec.model_validate(located).entries()[0].path == "legal"


def test_every_asset_spec_declares_in_the_same_field():
    deps = {"mail": {"kind": "capability", "match": "gmail"}}
    assert DependentSpec(dependencies=deps).dependencies["mail"].kind == "capability"
    for spec in (DataSourceSpec, AgentSpec, DataDriverSpec):
        assert "dependencies" in spec.model_fields
    with pytest.raises(ValidationError):
        DependentSpec(dependencies={"bad name!": ID})


@pytest.mark.parametrize("path", DRIVERS, ids=lambda p: p.parent.name)
def test_every_shipped_driver_reads_into_the_one_shape(path):
    driver = DataDriverSpec.model_validate(json.loads(path.read_text()))
    deps = of_driver(driver)
    auth = driver.auth
    if auth is None and not driver.permissions:
        assert deps == {}
        return
    assert deps, f"{driver.name}: a declared need was lost"
    if auth is not None and auth.connector:
        conn = next(d.connection for d in deps.values() if d.connection and d.connection.provider == auth.connector)
        assert conn.group == auth.group and set(auth.scopes) <= {*conn.scopes, *conn.write_scopes}
    if auth is not None and auth.credential:
        assert deps[auth.credential].credential == auth.credential
    for name in auth.env if auth is not None else []:
        assert any(isinstance(d.credential, CredentialSpec) and name in d.credential.vars for d in deps.values())


def test_permissions_split_read_and_write_scopes_and_api_keys():
    driver = DataDriverSpec.model_validate({
        "name": "probe", "schema": 1, "title": "Probe",
        "dependencies": dependencies_of_auth({"connector": "google", "group": "drive", "scopes": ["r"]}),
        "permissions": {
            "permission.google.drive.read": {"mechanism": "oauth", "oauth_scopes": ["r"]},
            "permission.google.drive.write": {"mechanism": "oauth", "oauth_scopes": ["w"], "writes": True},
            "permission.openai.voice": {"mechanism": "api_key", "api_key": "OPENAI_API_KEY"},
        },
    })
    deps = of_driver(driver)
    conn = deps["connection.google.drive"].connection
    assert (conn.scopes, conn.write_scopes) == (["r"], ["w"])
    assert list(deps["probe-keys"].credential.vars) == ["OPENAI_API_KEY"]


def test_every_entry_a_driver_declares_is_read_with_its_optional_mark():
    driver = DataDriverSpec.model_validate({"name": "mail", "schema": 1, "title": "Mail", "dependencies": {
        "mail": {"connection": {"provider": "google", "group": "gmail", "scopes": ["m"]}},
        "calendar": {"connection": {"provider": "google", "group": "calendar", "scopes": ["c"]}, "optional": True},
    }, "permissions": {"permission.google.gmail.read": {"mechanism": "oauth", "oauth_scopes": ["m"]}}})
    deps = of_driver(driver)
    assert list(deps) == ["mail", "calendar"], "the permission's scopes join the entry the driver declared"
    assert deps["calendar"].optional and not deps["mail"].optional
    assert deps["mail"].permissions == ["permission.google.gmail.read"]


async def test_an_agents_declared_needs_are_its_requirements():
    from types import SimpleNamespace

    from flow_sdk.builtin.readiness import authored_requirements

    agent = SimpleNamespace(name="ops", dependencies=AgentSpec.model_validate({"name": "ops", "dependencies": {
        "jira": {"credential": "jira", "hub_made": True},
        "github": {"connection": {"provider": "github", "scopes": ["repo"]}},
        "gh": {"kind": "tool", "match": "gh"},
    }}).dependencies)
    reqs = {r.name: r for r in await authored_requirements(agent)}
    assert {n: r.kind for n, r in reqs.items()} == {"jira": "credential", "github": "connection", "gh": "tool"}
    assert reqs["jira"].hub_made and reqs["github"].scopes == ["repo"] and not reqs["gh"].derived


def test_older_fields_load_without_themselves():
    """No migration: an agent's ``requirements`` and a source's ``required_capabilities`` are dropped on read,
    and a driver that still writes ``auth`` is refused, naming ``dependencies``."""
    assert "requirements" not in AgentSpec.model_validate({"name": "a", "requirements": [{"kind": "tool", "name": "gh"}]}).model_dump()
    assert "required_capabilities" not in DataSourceSpec.model_validate(
        {"data_driver_name": "gmail", "required_capabilities": ["gmail"]}).model_dump()
    with pytest.raises(ValidationError, match="dependencies"):
        DataDriverSpec.model_validate({"name": "x", "schema": 1, "auth": {"env": ["X_KEY"]}})


def test_a_source_takes_its_drivers_needs_its_capabilities_and_its_own_declarations():
    driver = DataDriverSpec.model_validate({"name": "gmail", "schema": 1, "title": "Gmail", "dependencies": {
        "gmail": {"credential": "gmail", "vars": {"a": "GMAIL_ADDRESS"}}}})
    source = DataSourceSpec.model_validate({
        "data_driver_name": "gmail",
        "dependencies": {"gmail": {"connection": {"provider": "google", "group": "gmail"}},
                         "capability.gmail": {"kind": "capability", "match": "gmail"}},
    })
    deps = declared_dependencies(source, driver=driver)
    assert deps["capability.gmail"].match == "gmail"
    assert deps["gmail"].target == "connection", "a source's own declaration wins over its driver's"

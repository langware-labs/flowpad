"""One dependency shape: every asset's needs — flow.json, a driver's auth and permissions, a source's
capabilities, an agent's requirements — read into ``DependencySpec`` (``flow_sdk/dependencies/declared.py``)."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from flow_sdk.dependencies.declared import declared_dependencies, of_driver, of_requirements
from flow_sdk.schema.data_spec.agent_spec import AgentSpec
from flow_sdk.schema.data_spec.credential_spec import CredentialSpec
from flow_sdk.schema.data_spec.data_driver_spec import DataDriverSpec
from flow_sdk.schema.data_spec.data_source_spec import DataSourceSpec
from flow_sdk.schema.data_spec.dependency_spec import DependencySpec, DependentSpec
from flow_sdk.schema.data_spec.flow_json_spec import AssetFlowJsonSpec, FlowJsonSpec
from flow_sdk.schema.data_spec.requirement_spec import RequirementSpec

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
        ({"connection": {"provider": "google", "group": "gmail", "scopes": ["https://mail.google.com/"]}}, "connection"),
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
        "auth": {"connector": "google", "group": "drive", "scopes": ["r"]},
        "permissions": {
            "permission.google.drive.read": {"mechanism": "oauth", "oauth_scopes": ["r"]},
            "permission.google.drive.write": {"mechanism": "oauth", "oauth_scopes": ["w"], "writes": True},
            "permission.openai.realtime": {"mechanism": "api_key", "api_key": "OPENAI_API_KEY"},
        },
    })
    deps = of_driver(driver)
    conn = deps["connection.google.drive"].connection
    assert (conn.scopes, conn.write_scopes) == (["r"], ["w"])
    assert list(deps["probe-keys"].credential.vars) == ["OPENAI_API_KEY"]


def test_an_agents_authored_requirements_read_into_the_one_shape():
    reqs = [
        RequirementSpec(kind="credential", name="jira"),
        RequirementSpec(kind="variable", name="GA4_PROPERTY_ID"),
        RequirementSpec(kind="connection", name="github", scopes=["repo"]),
        RequirementSpec(kind="tool", name="gh"),
        RequirementSpec(kind="credential", name="derived-one", derived=True),
    ]
    deps = of_requirements(reqs)
    assert {k: d.target for k, d in deps.items()} == {
        "credential.jira": "credential", "variable.GA4_PROPERTY_ID": "credential",
        "connection.github": "connection", "tool.gh": "kind",
    }
    assert deps["connection.github"].connection.scopes == ["repo"]


def test_a_source_takes_its_drivers_needs_its_capabilities_and_its_own_declarations():
    driver = DataDriverSpec.model_validate({"name": "gmail", "schema": 1, "title": "Gmail",
                                            "auth": {"credential": "gmail", "vars": {"a": "GMAIL_ADDRESS"}}})
    source = DataSourceSpec.model_validate({
        "data_driver_name": "gmail", "required_capabilities": ["gmail"],
        "dependencies": {"gmail": {"connection": {"provider": "google", "group": "gmail"}}},
    })
    deps = declared_dependencies(source, driver=driver)
    assert deps["capability.gmail"].match == "gmail"
    assert deps["gmail"].target == "connection", "a source's own declaration wins over its driver's"

"""A Credential's sign-in methods: the authored shape, and the per-variable view every reader holds."""
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from flow_sdk.builtin.credential_service import authored
from flow_sdk.schema.data_spec.credential_spec import CredentialSpec

DRIVERS = Path(__file__).resolve().parents[3] / "flow_sdk/system_projects/flowpad_assistant/agentic-assets/data_driver"

MAIL = {
    "schema": 2, "name": "mail",
    "vars": {"ADDR": {"secret": False}, "PASSWORD": {}},
    "signin_methods": {
        "app": {"label": "App password", "vars": ["ADDR", "PASSWORD"]},
        "signin": {"label": "Sign in", "connection": {"provider": "google", "group": "mail", "scopes": ["s"]}},
    },
    "recommended": "signin",
}


def test_methods_are_the_shape_and_the_recommended_one_comes_first():
    spec = CredentialSpec.model_validate(MAIL)
    assert list(spec.signin_methods) == ["app", "signin"] and spec.recommended == "signin"
    assert list(spec.ways) == ["signin", "app"], "setup offers the recommended method first"
    signin = spec.vars["MAIL_SIGNIN"]
    assert (signin.way, signin.provider, signin.group, signin.scopes) == ("signin", "google", "mail", ["s"])
    assert {spec.vars[v].way for v in ("ADDR", "PASSWORD")} == {"app"}


def test_an_older_file_reads_as_methods_and_keeps_its_variable_names():
    old = {"schema": 2, "name": "mail", "vars": {
        "GOOGLE": {"required": "ONE_OF", "kind": "oauth", "provider": "google", "secret": False},
        "PASSWORD": {"required": "ONE_OF"}}}
    spec = CredentialSpec.model_validate(old)
    assert spec.signin_methods["GOOGLE"].connection.provider == "google"
    assert spec.signin_methods["PASSWORD"].vars == ["PASSWORD"] and spec.recommended == "GOOGLE"
    assert list(spec.vars) == ["GOOGLE", "PASSWORD"]


@pytest.mark.parametrize("method", [{"vars": ["ADDR"], "connection": {"provider": "google"}}, {"label": "nothing"}])
def test_a_method_is_values_or_a_connection_never_both_or_neither(method):
    with pytest.raises(ValidationError, match="exactly one of vars"):
        CredentialSpec.model_validate({**MAIL, "signin_methods": {**MAIL["signin_methods"], "app": method}})


def test_a_method_names_only_declared_variables_and_recommends_only_a_method():
    with pytest.raises(ValidationError, match="not one of the variables"):
        CredentialSpec.model_validate({**MAIL, "signin_methods": {**MAIL["signin_methods"], "app": {"vars": ["NOPE"]}}})
    with pytest.raises(ValidationError, match="not one of the sign-in methods"):
        CredentialSpec.model_validate({**MAIL, "recommended": "nope"})


def test_what_is_written_is_the_authored_shape_and_reads_back_the_same():
    spec = CredentialSpec.model_validate(MAIL)
    written = authored(spec.model_dump(by_alias=True))
    assert "ways" not in written and set(written["vars"]) == {"ADDR", "PASSWORD"}
    assert all("way" not in v and "required" not in v for v in written["vars"].values())
    assert CredentialSpec.model_validate(written) == spec


@pytest.mark.parametrize("path", ["gmail/agentic-assets/credential/gmail", "slack/agentic-assets/credential/slack_channel"])
def test_shipped_credentials_are_written_with_methods(path):
    raw = json.loads((DRIVERS / path / "credential.json").read_text())
    assert "ways" not in raw and raw["signin_methods"][raw["recommended"]]["connection"]
    assert not any("way" in v or v.get("kind") == "oauth" for v in raw["vars"].values())

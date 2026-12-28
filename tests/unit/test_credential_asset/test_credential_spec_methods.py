"""A Credential's sign-in methods: the authored shape, and the per-variable view every reader holds."""
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from flow_sdk.builtin.credential import write_setup_choice
from flow_sdk.builtin.credential_service import save_credential
from flow_sdk.builtin.data_driver import DataDriver
from flow_sdk.builtin.user import User
from flow_sdk.request_context.methods import set_user_credentials
from flow_sdk.schema.data_spec.credential_spec import CredentialSpec, authored, rewritten, satisfied_method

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


def test_an_older_file_is_refused_and_its_rewrite_reads_with_the_same_variable_names():
    old = {"schema": 2, "name": "mail", "vars": {
        "GOOGLE": {"required": "ONE_OF", "kind": "oauth", "provider": "google", "secret": False},
        "PASSWORD": {"required": "ONE_OF"}}}
    with pytest.raises(ValidationError, match="flow credentials rewrite"):
        CredentialSpec.model_validate(old)

    new = rewritten(old)
    assert new["schema"] == 3 and "ways" not in new and new["vars"] == {"PASSWORD": {}}
    spec = CredentialSpec.model_validate(new)
    assert spec.signin_methods["GOOGLE"].connection.provider == "google"
    assert spec.signin_methods["PASSWORD"].vars == ["PASSWORD"] and spec.recommended == "GOOGLE"
    assert list(spec.vars) == ["GOOGLE", "PASSWORD"]
    assert rewritten(new) == new, "a current file comes back as it is"


@pytest.mark.parametrize("method, refusal", [
    ({"label": "nothing"}, "lists the variables it gives"),
    ({"vars": ["A", "B"], "connection": {"provider": "google"}}, "at most one"),
])
def test_a_method_gives_values_or_a_connection_whose_login_fills_one_variable(method, refusal):
    with pytest.raises(ValidationError, match=refusal):
        CredentialSpec.model_validate({**MAIL, "signin_methods": {**MAIL["signin_methods"], "app": method}})


def test_one_method_is_enough_and_a_login_fills_the_variable_it_names():
    spec = CredentialSpec.model_validate({"schema": 3, "name": "drive", "signin_methods": {
        "signin": {"vars": ["DRIVE_TOKEN"], "connection": {"provider": "google", "scopes": ["s"]}}}})
    assert spec.vars["DRIVE_TOKEN"].provider == "google" and spec.recommended == "signin"


def test_the_method_met_is_the_one_answer_the_chosen_one_alone_when_chosen():
    spec = CredentialSpec.model_validate(MAIL)
    connected = {"no": lambda _c: False, "yes": lambda _c: True}
    signin, app, app_vars = "signin", "app", ["ADDR", "PASSWORD"]

    offered = satisfied_method(spec, set(), connected["no"])
    assert (offered.method, offered.met, offered.connection.provider) == (signin, False, "google")
    assert satisfied_method(spec, set(app_vars), connected["no"]).method == app, "any one met is enough"
    assert satisfied_method(spec, set(), connected["yes"]).met
    chosen = satisfied_method(spec, set(), connected["yes"], choice=app)
    assert (chosen.method, chosen.met, chosen.missing) == (app, False, app_vars), "a chosen method alone counts"


def test_a_file_with_sign_in_methods_is_written_as_a_version_older_flowpad_refuses():
    from flow_sdk.schema.data_spec.credential_spec import READABLE_SCHEMAS

    file = CredentialSpec.model_validate(MAIL).model_dump(by_alias=True, context={"sectioned": True})
    assert file["schema"] == 3 and 3 in READABLE_SCHEMAS and 2 in READABLE_SCHEMAS
    plain = CredentialSpec.model_validate({"schema": 3, "name": "k", "vars": {"KEY": {}}})
    assert plain.model_dump(by_alias=True, context={"sectioned": True})["schema"] == 2, "older Flowpad still reads it"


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


@pytest.mark.asyncio
async def test_google_sign_in_excludes_saved_gmail_app_password_fields(home):
    user = User(uname="local", name="local")
    await user.save()
    grant = {"email": "new@example.test", "access_token": "test-token", "scopes": ["https://mail.google.com/"]}
    await set_user_credentials(user, "google_gmail_credentials", grant, user.id)
    manifest = json.loads((DRIVERS / "gmail/agentic-assets/credential/gmail/credential.json").read_text())
    saved = {"GMAIL_ADDRESS": "old@example.test", "GMAIL_APP_PASSWORD": "test-password"}
    spec = await save_credential(manifest=manifest, scope="user", values=saved, require_setup=False)
    await write_setup_choice(spec, "signin")

    driver = await DataDriver.get("gmail")
    source = await driver.open(driver.create_source(name="Inbox"))
    mailbox = source._mailbox()
    assert source.credentials.choice == "signin" and mailbox.token
    assert (mailbox.address, sorted(source.credentials.values)) == (grant["email"], [])


@pytest.mark.asyncio
async def test_reading_the_credentials_rewrites_an_older_file_and_reports_only_one_it_could_not(home, monkeypatch):
    from flow_sdk.builtin import credential_service as svc
    from flow_sdk.builtin.credential_status import credentials_status
    from flow_sdk.builtin.credential_store import user_scope

    old = {"schema": 2, "name": "mail", "vars": {
        "GOOGLE": {"required": "ONE_OF", "kind": "oauth", "provider": "google", "secret": False},
        "PASSWORD": {"required": "ONE_OF"}}}
    await save_credential(manifest=MAIL, scope="user", require_setup=False)
    file = await svc._credential_folders(user_scope()) / "mail" / "credential.json"
    file.write_text(json.dumps(old))  # the same credential, as an older Flowpad wrote it

    status = await credentials_status(None, sign_ins=False)
    assert status.refused == [] and json.loads(file.read_text())["schema"] == 3
    assert "mail" in [row.name for row in status.credentials], "rewritten before the read, so it is read"

    file.write_text(json.dumps(old))

    async def fails(*_):
        raise svc.CredentialError("cannot be written")

    monkeypatch.setattr(svc, "_rewrite_one", fails)
    [left] = (await credentials_status(None, sign_ins=False)).refused
    assert (left.name, left.reason, left.path) == ("mail", "cannot be written", str(file))

"""Plain git to the Flowpad hub: the credential helper in ~/.gitconfig (HOME is sandboxed by conftest)."""

import io
import subprocess
import sys

import pytest

from flow_sdk.utils import flowpad_git as fg

HUB = "https://hub.example.test"


@pytest.fixture
def hub(monkeypatch):
    monkeypatch.setattr(fg, "hub_git_origin", lambda: HUB)


def _helpers(origin=HUB):
    out = subprocess.run(["git", "config", "--global", "--get-all", f"credential.{origin}.helper"],
                         capture_output=True, text=True, check=False)
    return out.stdout.split("\n")[:-1]


def test_configure_writes_the_reset_and_this_python_and_is_idempotent(hub):
    assert not fg.is_flowpad_git_configured()
    assert fg.configure_flowpad_git() and fg.configure_flowpad_git()
    assert _helpers() == ["", fg.helper_command()]
    assert fg.is_flowpad_git_configured()


def test_configure_leaves_other_hosts_and_replaces_a_stale_helper(hub):
    subprocess.run(["git", "config", "--global", "credential.https://github.com.helper", "gh"], check=True)
    subprocess.run(["git", "config", "--global", "--add", f"credential.{HUB}.helper", "!old"], check=True)
    subprocess.run(["git", "config", "--global", f"credential.{HUB}.provider", "generic"], check=True)
    assert fg.configure_flowpad_git()
    assert _helpers("https://github.com") == ["gh"]
    assert _helpers() == ["", fg.helper_command()]
    provider = subprocess.run(["git", "config", "--global", f"credential.{HUB}.provider"], capture_output=True, check=False)
    assert provider.returncode != 0


def test_clear_removes_it(hub):
    fg.configure_flowpad_git()
    assert fg.clear_flowpad_git()
    assert _helpers() == [] and not fg.is_flowpad_git_configured()


def test_no_hub_is_never_configured(monkeypatch):
    monkeypatch.setattr(fg, "hub_git_origin", lambda: None)
    assert not fg.configure_flowpad_git() and not fg.is_flowpad_git_configured()


def test_helper_command_quotes_this_python_with_forward_slashes():
    cmd = fg.helper_command()
    assert cmd.startswith('!"') and "\\" not in cmd and cmd.split('"')[1] == sys.executable.replace("\\", "/")


@pytest.mark.parametrize(("creds", "answer"), [
    ({"username": "flowpad", "password": "k3y"}, "username=flowpad\npassword=k3y\n"),
    (None, ""),
])
def test_get_answers_with_the_live_login_or_nothing(monkeypatch, capsys, creds, answer):
    monkeypatch.setattr(fg, "get_flowpad_credentials", lambda: creds)
    monkeypatch.setattr(sys, "stdin", io.StringIO("protocol=https\nhost=hub.example.test\n\n"))
    assert fg.main(["get"]) == 0
    assert capsys.readouterr().out == answer


@pytest.mark.parametrize(("request_lines", "answer"), [
    # git >= 2.46 says it can carry another auth scheme: the session token goes as Bearer.
    ("capability[]=authtype\nprotocol=https\nhost=hub.example.test\n\n",
     "capability[]=authtype\nauthtype=Bearer\ncredential=eyJh.eyJz.sig\n"),
    # an older git can only send Basic, which the hub takes for API keys alone: no answer, not a refused password.
    ("protocol=https\nhost=hub.example.test\n\n", ""),
])
def test_a_session_token_goes_as_bearer_never_as_a_basic_password(monkeypatch, capsys, request_lines, answer):
    monkeypatch.setattr(fg, "get_flowpad_credentials", lambda: {"username": "flowpad", "password": "eyJh.eyJz.sig"})
    monkeypatch.setattr(sys, "stdin", io.StringIO(request_lines))
    assert fg.main(["get"]) == 0
    assert capsys.readouterr().out == answer


@pytest.mark.parametrize("action", ["store", "erase"])
def test_store_and_erase_do_nothing(monkeypatch, capsys, action):
    monkeypatch.setattr(fg, "get_flowpad_credentials", lambda: pytest.fail("must not read the login"))
    assert fg.main([action]) == 0 and capsys.readouterr().out == ""


def _fill(extra_env):
    import os

    from flow_sdk.utils.git_folder import NO_PROMPT_ENV

    env = {**os.environ, **NO_PROMPT_ENV, **extra_env}
    return subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=hub.example.test\n\n",
                          capture_output=True, text=True, env=env, timeout=120, check=False)


def test_real_git_runs_the_helper_and_gets_the_live_key(hub):
    """Real git (its own sh on Windows) launches this Python by its quoted path and gets the key."""
    from flow_sdk.instance_settings.base_settings import ENV_FLOWPAD_CLOUD_API_KEY

    fg.configure_flowpad_git()
    done = _fill({ENV_FLOWPAD_CLOUD_API_KEY: "k3y-from-the-login"})
    assert "username=flowpad" in done.stdout and "password=k3y-from-the-login" in done.stdout, done.stderr


def test_real_git_signed_out_gets_nothing_and_never_prompts(hub):
    from flow_sdk.instance_settings.base_settings import ENV_FLOWPAD_CLOUD_API_KEY

    fg.configure_flowpad_git()
    done = _fill({ENV_FLOWPAD_CLOUD_API_KEY: ""})
    assert done.returncode != 0 and "password=" not in done.stdout

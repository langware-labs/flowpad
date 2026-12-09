"""Profiles: another account on the same machine — its own instance, the default profile's folders."""

import json

import pytest

import flow_sdk.instance_settings as isettings
import flow_sdk.profiles as profiles
from flow_sdk.instance_settings.base_settings import BaseInstanceSettings
from flow_sdk.profiles.names import is_profile


@pytest.fixture
def flow_home(tmp_path, monkeypatch):
    """A sandbox ``~/.flow`` and home; the running instance is the default profile."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("FLOW_HOME", str(tmp_path / "flow"))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("LOCAL_SERVER_PORT", raising=False)
    monkeypatch.setattr(isettings, "get_instance_settings", lambda: BaseInstanceSettings.from_env("prod"))
    return tmp_path / "flow"


def _sign_in(flow_home, instance, user_id, email):
    (flow_home / "instances" / instance / "config.json").write_text(
        json.dumps({"principal": {"id": user_id, "type": "user", "email": email}})
    )


def test_only_prod_and_its_numbered_siblings_are_profiles():
    assert [n for n in ("prod", "prod-2", "prod-17", "prod-0", "prod-x", "oss", "dev-1", "prod2") if is_profile(n)] == [
        "prod",
        "prod-2",
        "prod-17",
    ]


def test_added_profile_shares_the_folders_but_not_the_personal_home(flow_home):
    prod, added, dev = (BaseInstanceSettings.from_env(n) for n in ("prod", "prod-2", "dev-1"))
    assert added.workspace_root == prod.workspace_root
    assert added.workspaces_home == prod.workspaces_home
    assert added.user_docs_dir == prod.user_docs_dir
    assert added.instance_dir != prod.instance_dir
    # personal ("Me") assets stay with the account
    assert added.user_asset_root == added.instance_dir / "home" != prod.user_asset_root
    assert dev.workspace_root == dev.instance_dir / "workspace"


def _add(flow_home, user_id, email):
    """"Add profile" through to a signed-in profile."""
    instance = profiles.create_profile()
    _sign_in(flow_home, instance, user_id, email)
    assert profiles.sign_in_state(instance)["status"] == "ready"
    return instance


def test_create_list_rename_remove(flow_home):
    first, second = _add(flow_home, "u2", "b@x.test"), _add(flow_home, "u3", "c@x.test")
    assert (first, second) == ("prod-2", "prod-3")
    assert profiles.profile_port(first) != profiles.profile_port(second) >= profiles.PORT_BASE
    profiles.rename_profile(second, "  Work  ")

    listed = {p["instance"]: p for p in profiles.list_profiles()}
    assert list(listed) == ["prod", "prod-2", "prod-3"]
    assert listed["prod"]["current"] and listed["prod"]["default"] and listed["prod"]["port"] == 9007
    assert (listed["prod-2"]["name"], listed["prod-2"]["email"]) == ("b@x.test", "b@x.test")
    assert listed["prod-3"]["name"] == "Work" and not listed["prod-3"]["running"]

    profiles.remove_profile(first)
    assert not (flow_home / "instances" / first).exists()
    assert _add(flow_home, "u4", "d@x.test") == "prod-2"  # a freed slot is reused


def test_a_port_another_program_listens_on_is_skipped(flow_home):
    import socket

    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        taken = busy.getsockname()[1]
        assert not profiles._port_is_free(taken)
    assert profiles._port_is_free(profiles.profile_port(profiles.create_profile()))


def test_default_and_foreign_instances_are_refused(flow_home):
    for call in (profiles.remove_profile, profiles.start_profile, profiles.stop_profile):
        with pytest.raises(profiles.ProfileError) as err:
            call("prod")
        assert err.value.code == "default_profile"
    with pytest.raises(profiles.ProfileError) as err:
        profiles.remove_profile("oss")
    assert err.value.code == "not_a_profile"


def test_an_added_profile_never_inherits_the_parents_key_or_desktop_mark(flow_home, monkeypatch):
    monkeypatch.setenv("SOD_ENC_KEY", "parent-key")
    monkeypatch.setenv("FLOWPAD_DESKTOP", "1")
    env = profiles.profile_env(profiles.create_profile())
    assert "SOD_ENC_KEY" not in env and "FLOWPAD_DESKTOP" not in env
    assert env["FLOW_INSTANCE"] == "prod-2" and int(env["LOCAL_SERVER_PORT"]) >= profiles.PORT_BASE


def test_an_added_profile_is_listed_only_once_a_new_account_signed_in(flow_home):
    (flow_home / "instances" / "prod").mkdir(parents=True)
    _sign_in(flow_home, "prod", "u1", "a@x.test")
    added = profiles.create_profile()
    assert [p["instance"] for p in profiles.list_profiles()] == ["prod"]
    assert profiles.sign_in_state(added)["status"] == "waiting"

    _sign_in(flow_home, added, "u2", "b@x.test")
    assert profiles.sign_in_state(added) == {"status": "ready", "instance": added}
    assert [p["email"] for p in profiles.list_profiles()] == ["a@x.test", "b@x.test"]


def test_the_same_account_again_is_not_a_second_profile(flow_home):
    (flow_home / "instances" / "prod").mkdir(parents=True)
    _sign_in(flow_home, "prod", "u1", "a@x.test")
    added = profiles.create_profile()
    _sign_in(flow_home, added, "u1", "a@x.test")

    assert profiles.sign_in_state(added) == {"status": "duplicate", "existing": "prod", "email": "a@x.test"}
    assert not (flow_home / "instances" / added).exists()


def test_an_abandoned_add_is_cleared_by_the_next_one(flow_home):
    assert profiles.create_profile() == "prod-2"
    assert profiles.create_profile() == "prod-2"


def _recorded_flow(monkeypatch):
    """Replace the CLI runner: record what was asked, answer success."""
    import subprocess

    calls = []

    def fake(instance, *args, timeout=0):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(profiles, "_flow", fake)
    return calls


def test_start_moves_a_profile_whose_port_another_program_holds(flow_home, monkeypatch):
    import socket

    added = profiles.create_profile()
    port = profiles.profile_port(added)
    calls = _recorded_flow(monkeypatch)
    # "Serving" only once it is on a port of its own; the taken one answers, but not as this profile.
    monkeypatch.setattr(profiles, "_serves", lambda instance, p: p != port)
    with socket.socket() as other:
        other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        other.bind(("127.0.0.1", port))
        other.listen(1)
        profiles.start_profile(added)

    assert profiles.profile_port(added) != port
    assert calls == [("start", "service")]


def test_start_leaves_a_crashed_backend_to_its_own_monitor(flow_home, monkeypatch):
    added = profiles.create_profile()
    calls = _recorded_flow(monkeypatch)
    answers = iter([False, False, True])  # down, still down, back up
    monkeypatch.setattr(profiles, "_serves", lambda instance, port: next(answers))
    monkeypatch.setattr(profiles, "_monitor_alive", lambda instance: True)

    profiles.start_profile(added)

    assert calls == []  # a second start would race the monitor's restart

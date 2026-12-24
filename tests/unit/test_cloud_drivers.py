"""Cloud drivers — a cloud's command line is a folder; its sign-in state comes from its own commands."""
import json
import os
import sys

import pytest

from flow_sdk.core import cloud_drivers as cd
from flow_sdk.schema.data_spec.cloud_driver_spec import CloudAccess

PY = sys.executable


@pytest.fixture
def drivers(tmp_path, monkeypatch):
    """Write driver folders nothing in the code names; answers a function that adds one."""
    root = tmp_path / "cloud_driver"
    monkeypatch.setattr(cd, "SHIPPED_ROOT", root)

    def add(name: str, **manifest) -> None:
        (root / name).mkdir(parents=True)
        (root / name / "cloud_driver.json").write_text(json.dumps({"name": name, **manifest}))
        cd._registry.cache_clear()

    yield add
    cd._registry.cache_clear()


def test_the_row_holds_every_manifest_field():
    """A manifest field the row lacks fails the indexing of every shipped asset at boot."""
    from flow_sdk.builtin.cloud_driver import CloudDriver
    from flow_sdk.fs_store.schema_registry import check_asset_spec
    from flow_sdk.schema.data_spec.cloud_driver_spec import CloudDriverSpec

    check_asset_spec("cloud_driver", CloudDriver, CloudDriverSpec)


def test_every_shipped_driver_loads():
    cd._registry.cache_clear()
    shipped = {p.name for p in cd.SHIPPED_ROOT.iterdir() if p.is_dir()}
    assert shipped and {spec.name for spec in cd.list_drivers()} == shipped


async def test_the_state_is_what_the_drivers_commands_say(drivers):
    login = {os: f"{PY} -c pass" for os in ("darwin", "linux", "win32")}
    # ``status`` prints what must never be read; only ``account``'s first line is.
    drivers("on", status=f"{PY} -c \"print('a-token')\"", account=f"{PY} -c \"print('dana@acme.com')\"", logout=f"{PY} -c pass")
    drivers("off", status=f"{PY} -c \"raise SystemExit(1)\"", account=f"{PY} -c \"print('dana@acme.com')\"", login=login)
    drivers("absent", status="no-such-cloud-cli-here status")

    on, off, absent = [await cd.access_of(name) for name in ("on", "off", "absent")]
    assert (on.state, on.account, on.can_logout, on.can_login) == (CloudAccess.SIGNED_IN, "dana@acme.com", True, False)
    assert (off.state, off.account, off.can_login) == (CloudAccess.SIGNED_OUT, "", True), "a signed-out line names nobody"
    assert (absent.state, absent.can_login) == (CloudAccess.NOT_INSTALLED, False)
    assert "a-token" not in on.model_dump_json()


async def test_login_and_logout_run_the_drivers_command_and_answer_the_state_after(drivers, tmp_path):
    mark = tmp_path / "signed-in"
    signed = f"{PY} -c \"import os,sys; sys.exit(0 if os.path.exists(r'{mark}') else 1)\""
    drivers(
        "acme", status=signed,
        login={os: f"{PY} -c \"open(r'{mark}', 'w')\"" for os in ("darwin", "linux", "win32")},
        logout=f"{PY} -c \"import os; os.remove(r'{mark}')\"",
    )
    assert (await cd.access_of("acme")).state is CloudAccess.SIGNED_OUT
    assert (await cd.change_access("acme", cd.AccessChange.LOGIN)).state is CloudAccess.SIGNED_IN
    assert (await cd.change_access("acme", cd.AccessChange.LOGOUT)).state is CloudAccess.SIGNED_OUT
    failed = await cd.change_access("acme", cd.AccessChange.LOGOUT)  # nothing to remove: the tool's last line
    assert failed.state is CloudAccess.SIGNED_OUT and "FileNotFoundError" in failed.detail


async def test_every_window_hears_a_sign_in_once_and_a_failed_one_changes_nothing(drivers, tmp_path):
    from flow_sdk.tags import on_tag
    from flow_sdk.tags.bus import drain

    mark = tmp_path / "signed-in"
    signed = f"{PY} -c \"import os,sys; sys.exit(0 if os.path.exists(r'{mark}') else 1)\""
    drivers("heard", status=signed, login={os: f"{PY} -c \"raise SystemExit('no')\"" for os in ("darwin", "linux", "win32")})
    heard: list[str] = []
    off = on_tag(cd.CHANGED_TAG, lambda event: heard.append(event.target))
    try:
        await cd.access_of("heard")
        await cd.access_of("heard")
        assert (await cd.change_access("heard", cd.AccessChange.LOGIN)).detail == "no"
        await drain()
        assert heard == ["cloud_driver:heard"], "the first answer; the same one again says nothing"
        mark.touch()  # signed in from a terminal: whoever asks next tells every window
        await cd.access_of("heard")
        await drain()
        assert len(heard) == 2
    finally:
        off()


async def test_a_linked_browser_is_where_the_login_opens_its_page(drivers, tmp_path, monkeypatch):
    """The login is given a launcher in the variable the driver names, and the browser to open;
    with no link it is given neither."""
    from types import SimpleNamespace

    prefs: dict = {}
    monkeypatch.setattr("flow_sdk.preferences.read_instance_pref", lambda key, default: prefs.get(key, default))
    monkeypatch.setattr("flow_sdk.preferences.write_instance_pref", lambda key, value: prefs.__setitem__(key, value) or True)
    work = SimpleNamespace(id="chrome:Profile 2", name="Work", pickable=True, hidden=False)
    monkeypatch.setattr("flow_sdk.builtin.agentic_process.browser_choice.machine_view", lambda: [work])

    def known(name):
        if name not in ("", work.id):
            raise ValueError(f"browser {name!r} is not a browser")
        return name

    monkeypatch.setattr("flow_sdk.builtin.agentic_process.browser_choice.known_browser", known)
    seen = tmp_path / "seen"
    said = f"{PY} -c \"import os; open(r'{seen}', 'w').write(os.environ.get('ACME_BROWSER', '') + '|' + os.environ.get('FLOWPAD_OPEN_BROWSER', ''))\""
    drivers("acme", status=f"{PY} -c pass", browser_env="ACME_BROWSER", login={system: said for system in ("darwin", "linux", "win32")})
    drivers("plain", status=f"{PY} -c pass")

    assert (await cd.change_access("acme", cd.AccessChange.LOGIN)).browser == ""
    assert seen.read_text() == "|", "no link: the tool opens its page wherever it decides"

    with pytest.raises(ValueError):
        cd.link_browser("acme", "chrome:Gone")
    with pytest.raises(ValueError):
        cd.link_browser("plain", work.id)  # its login cannot be pointed at a browser
    cd.link_browser("acme", work.id)
    after = await cd.change_access("acme", cd.AccessChange.LOGIN)
    assert (after.browser, [(one.id, one.name) for one in after.browsers]) == (work.id, [(work.id, "Work")])
    launcher, opened_in = seen.read_text().split("|")
    assert opened_in == work.id
    assert "flow_sdk.core.browser_drivers" in open(launcher).read() and os.access(launcher, os.X_OK)
    assert (await cd.access_of("plain")).browsers == [], "a driver that cannot be linked offers no browser"

    cd.link_browser("acme", "")
    assert (await cd.access_of("acme")).browser == ""

"""Cloud drivers — a cloud's command line is a folder; its sign-in state comes from its own commands."""
import json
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

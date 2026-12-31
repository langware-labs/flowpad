"""Opening a web app runs none of its project's commands until a person let them run on this machine."""
import sys
import uuid

from flow_sdk.builtin import webapp_setup
from flow_sdk.builtin.faas.micro_app import WebApp


async def test_up_runs_the_apps_commands_only_after_a_persons_yes(tmp_path, monkeypatch):
    monkeypatch.setenv("FLOWPAD_SKIP_FIRST_RUN_SETUP", "true")  # the machine's own first-run setup is done
    install = f"{sys.executable} -c \"open('RAN', 'w'); raise SystemExit(3)\""
    serving = {"type": "proxy", "start_cmd": f"{sys.executable} -c pass", "install_cmd": install, "install_check": "never"}
    app = WebApp(name="shop", project_id=str(uuid.uuid4()), asset_ref=str(tmp_path),
                 mounts=[{"audience": "app", "serving": serving}])
    await app.save()

    held = await webapp_setup.step(str(app.id), webapp_setup.UP, check=False)
    assert held.value["code"] == "approval_needed" and not (tmp_path / "RAN").exists()

    await webapp_setup.allow_commands(app)
    await webapp_setup.step(str(app.id), webapp_setup.UP, check=False)
    assert (tmp_path / "RAN").exists()


async def test_an_open_asks_and_fix_it_is_the_yes(tmp_path, monkeypatch):
    from flow_sdk.core.webapp import coordinator, record

    monkeypatch.setenv("FLOWPAD_SKIP_FIRST_RUN_SETUP", "true")
    serving = {"type": "proxy", "start_cmd": f"{sys.executable} -c \"open('RAN', 'w')\""}
    app = WebApp(name="shop", project_id=str(uuid.uuid4()), asset_ref=str(tmp_path),
                 mounts=[{"audience": "app", "serving": serving}])
    await app.save()

    asked = await coordinator.bring_up(app, reason="open", wait=True)
    assert (asked.state.value, asked.failure.code.value) == ("needs_person", "approval_needed")
    assert not (tmp_path / "RAN").exists()

    await app.fix_action()
    assert record.read(str(app.id)).commands_allowed

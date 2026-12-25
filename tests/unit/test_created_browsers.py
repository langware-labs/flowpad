"""A browser of Flowpad's own is made and deleted through the SDK, and every one is found by its id alone.

Real folders and a real preferences file, in an instance of its own; no browser is started."""

import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest

from flow_sdk import browsers
from flow_sdk.builtin.agentic_process import browser_choice as bc
from flow_sdk.core import agent_browser, own_browsers
from flow_sdk.core import browser_drivers as bd
from flow_sdk.schema.data_spec.browser_driver_spec import parse_browser_id

MAIN = "canary:chrome_debug-default"


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """This computer: which browser apps it has (a set to change), and an instance with nothing kept in it."""
    monkeypatch.setenv("FLOW_HOME", str(tmp_path))
    monkeypatch.setenv("FLOW_INSTANCE", "browsers")
    installed = {"canary", "chrome"}
    monkeypatch.setattr("flow_sdk.core.browser_profiles.app_binary", lambda app, os_name=None: f"/bin/{app}" if app in installed else None)
    monkeypatch.setattr(bc, "machine_scan", lambda: None)
    return installed


def _ids() -> list[str]:
    return [row.id for row in browsers.list_browsers()]


def test_a_browser_is_made_beside_the_one_flowpad_comes_with(machine):
    before = own_browsers.main_browser("chrome_debug")
    burner = browsers.create_browser("  Burner  ")
    assert (burner.id, burner.name, burner.owner, burner.driver, burner.state, burner.action) == \
        ("canary:chrome_debug-burner", "Burner", "flowpad", "chrome_debug", "ready", "open")
    assert burner.created and _ids() == [MAIN, burner.id]
    assert browsers.create_browser("Shop", app="chrome").id == "chrome:chrome_debug-shop", "the app it was asked for"

    main, own = own_browsers.find(MAIN), own_browsers.find(burner.id)
    assert main == before and main.port == 9222 and main.profile == main.folder / "profile", "the first one did not move"
    assert own.port is None and main.folder in own.folder.parents and own.folder != main.folder
    assert bc.selected_browser() == "", "making one selects nothing"
    assert bc.set_selected_browser(burner.id) == burner.id == bc.selected_browser()


def test_a_session_gets_the_tools_of_its_own_browser(machine):
    burner = browsers.create_browser("Burner")
    asked = {}
    for browser in (MAIN, burner.id):
        launch = bc.decide(selected=browser, worker="claude", browsers=browsers.list_browsers())
        spec = launch.mcp_spec()
        assert spec.name == "chrome_debug" and launch.browser == browser
        asked[browser] = agent_browser._browser_arg(spec.args)
    assert asked == {MAIN: MAIN, burner.id: burner.id}
    assert agent_browser._browser_arg(["mcp"]) is None, "none named: the internal one"
    assert agent_browser._browser_arg(["mcp", "--driver", "chrome_debug"]) == MAIN, "a session launched before ids"


@pytest.mark.parametrize("nowhere", ["canary:chrome_debug-gone", "canary:chrome_debug-../../x", "chrome:Profile 1", "chrome_debug", ""])
def test_an_id_that_names_no_browser_here_is_never_another_one(machine, nowhere):
    assert own_browsers.find(nowhere) is None and not agent_browser.status(nowhere).up
    with pytest.raises(agent_browser.AgentBrowserError, match="UNKNOWN_BROWSER"):
        agent_browser.ensure_running(nowhere)
    if nowhere.startswith("canary:"):
        with pytest.raises(ValueError, match="not on this computer"):
            bc.known_browser(nowhere)


def test_what_cannot_be_made_is_refused_and_leaves_nothing(machine):
    browsers.create_browser("Burner")
    for name, app, why in (("burner", "", "already a browser called 'Burner'"), ("chrome DEBUG", "", "already"), (" ", "", "needs a name"),
                           ("New", "safari", "must be one of"), ("New", "brave", "none of these is installed: brave")):
        with pytest.raises(ValueError, match=why):
            browsers.create_browser(name, app)
    machine.clear()
    with pytest.raises(ValueError, match="none of these is installed: canary, chrome"):
        browsers.create_browser("New")
    assert len(own_browsers.of_driver("chrome_debug")) == 2


def test_the_app_is_one_that_is_installed(machine):
    machine.discard("canary")  # what Flowpad's own browser would run
    assert browsers.create_browser("Burner").app == "chrome"


def test_a_name_becomes_a_folder_of_its_own(machine):
    made = [parse_browser_id(browsers.create_browser(name).id)[1] for name in ("Café №1", "טלפון", "בדיקה", "Default", "a" * 60)]
    assert made == [f"chrome_debug-{one}" for one in ("cafe-no1", "browser", "browser-2", "default-2", "a" * 32)]


def test_two_made_at_once_are_two_and_one_name_is_one(machine):
    def make(name):
        try:
            return browsers.create_browser(name).id
        except ValueError:
            return None

    with ThreadPoolExecutor(8) as pool:
        got = list(pool.map(make, ["Burner"] * 4 + ["bur ner", "bur-ner", "bur_ner", "bur.ner"]))
    assert len([one for one in got[:4] if one]) == 1 and len({one for one in got if one}) == 5
    assert set(_ids()) == {MAIN, *(one for one in got if one)}


def test_a_new_name_keeps_the_id_and_an_empty_one_goes_back(machine):
    burner = browsers.create_browser("Burner")
    browsers.rename_browser(burner.id, "Test phone")
    assert (browsers.get_browser(burner.id).name, bd.name_of(burner.id)) == ("Test phone", "Test phone")
    browsers.rename_browser(burner.id, "")
    assert (browsers.get_browser(burner.id).name, bd.name_of(burner.id)) == ("Burner", "Burner")


async def test_a_deleted_browser_leaves_nothing_behind(machine):
    from flow_sdk.builtin.browser_tab import BrowserTab

    burner = await asyncio.to_thread(browsers.create_browser, "Burner")
    own = own_browsers.find(burner.id)
    (own.profile / "Default").mkdir(parents=True)
    (own.profile / "Default" / "Cookies").write_text("signed in")
    browsers.rename_browser(burner.id, "Test phone")
    bc.set_selected_browser(burner.id)
    held = [BrowserTab(browser=browser, driver="chrome_debug", owner="", target="T1", state="ready") for browser in (burner.id, MAIN)]
    for row in held:
        await row.save()

    assert await browsers.delete_browser(burner.id) == burner.id
    assert not own.folder.exists() and _ids() == [MAIN] and bc.selected_browser() == ""
    assert await BrowserTab.get_by_id(held[0].id) is None and await BrowserTab.get_by_id(held[1].id) is not None
    again = await asyncio.to_thread(browsers.create_browser, "Burner")
    assert (again.id, again.name) == (burner.id, "Burner"), "the same name again: a new, empty one"
    await held[1].delete()


@pytest.mark.parametrize("kept, why", [(MAIN, "comes with Flowpad"), ("chrome:agent-default", "comes with Flowpad"), ("chrome:Profile 1", "not one of"), ("", "not one of")])
async def test_only_a_browser_that_was_made_is_deleted(machine, kept, why):
    with pytest.raises(ValueError, match=why):
        await browsers.delete_browser(kept)


async def test_a_window_that_does_not_close_keeps_its_browser(machine, monkeypatch):
    burner = await asyncio.to_thread(browsers.create_browser, "Burner")

    def stays_open(browser):
        raise agent_browser.AgentBrowserError("BROWSER_STILL_OPEN: it asks to leave the page")

    monkeypatch.setattr(agent_browser, "stop", stays_open)
    with pytest.raises(agent_browser.AgentBrowserError):
        await browsers.delete_browser(burner.id)
    assert burner.id in _ids()

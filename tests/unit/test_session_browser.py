"""The session browser: one rule picks it, this computer keeps the selected one, the launch renders it."""

import builtins
import io
import json
import re
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from flow_sdk.builtin.agentic_process import browser_choice as bc
from flow_sdk.builtin.agentic_process.cli_drivers.claude.cli import ClaudeAgentOptions
from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import ProcessMcpRuntime
from flow_sdk.builtin.agentic_process.cli_drivers.mcp_projection import to_mcp_config_json
from flow_sdk.core import agent_browser as ab
from flow_sdk.core.agent_browser import mcp_spec
from flow_sdk.flowpad_types.vendors import VENDORS
from flow_sdk.schema.data_spec.browser_driver_spec import BrowserSpec
from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess
from flow_sdk.builtin.agentic_process.cli_drivers import get_driver

WORK, DEBUG, INTERNAL = "chrome:Profile 2", "canary:chrome_debug-default", "chrome:agent-default"


def _machine(**state) -> list[BrowserSpec]:
    """This machine's browsers, the unlisted one too; ``state``: ``{<driver>: {<row field>: <value>}}``."""
    rows = (("chrome", "Profile 2", "Work", "extension"), ("canary", "chrome_debug-default", "Chrome debug", "chrome_debug"),
            ("chrome", "agent-default", "Flowpad integrated browser", "agent"))
    return [BrowserSpec(app=app, profile=profile, name=name, driver=driver, **state.get(driver, {})) for app, profile, name, driver in rows]


@pytest.mark.parametrize(
    ("session", "source", "selected", "worker", "want"),
    [
        ("", "", "", "claude", ("", "none", "nothing_selected")),
        ("", "", WORK, "claude", (WORK, "selected", "")),
        (DEBUG, "user", WORK, "claude", (DEBUG, "user", "")),                # the person's order wins
        (DEBUG, "launch", WORK, "claude", (DEBUG, "launch", "")),            # so does what a launch names
        (WORK, "", DEBUG, "claude", (WORK, "selected", "")),                 # pinned at the first launch: it stays
        ("", "", WORK, "codex", ("", "none", "worker_cannot_use")),          # never another browser instead
        ("", "", DEBUG, "codex", (DEBUG, "selected", "")),
        ("", "", INTERNAL, "claude", ("", "none", "nothing_selected")),      # the internal one cannot be selected
        (INTERNAL, "", "", "claude", ("", "none", "nothing_selected")),      # nor stand from an old pin
        (INTERNAL, "user", WORK, "codex", (INTERNAL, "user", "")),           # only when it is named
        ("agent", "", "extension", "claude", ("", "none", "nothing_selected")),  # a driver's name names no browser
        ("chrome.extension.name.Profile 2", "launch", "", "claude", (WORK, "launch", "")),  # the old kind form
        ("", "", "chrome:Gone", "claude", ("", "none", "not_on_this_computer")),
        (bc.NO_BROWSER, "user", WORK, "claude", ("", "none", "removed")),    # taken away: the selected one does not come back
    ],
)
def test_one_rule_decides_the_browser(session, source, selected, worker, want):
    """user > launch > selected > none, and nothing falls back to another browser."""
    got = bc.decide(session=session, session_source=source, selected=selected, worker=worker,
                    has_switch=worker == "claude", browsers=_machine())
    assert (got.browser, got.source, got.reason) == want
    assert bool(got.browser) == bool(got.kind), "a session with no browser has no driver: no switch, no server"


def test_a_change_of_browser_waits_for_the_next_launch_and_a_change_back_does_not():
    process = AgenticProcess(name="p", context_data={"browser": WORK, "browser_source": "selected"})
    assert bc.unapplied(process) is None, "a worker started before launches were marked needs no restart"
    bc.mark_launched(process)
    for choice, waits in ((DEBUG, DEBUG), (bc.NO_BROWSER, bc.NO_BROWSER), (WORK, None)):
        bc.keep_choice(process, choice, "user")
        assert bc.unapplied(process) == waits == process._generic_restart_snapshot_payload(None)["browser"]
    bc.keep_choice(process, DEBUG, "user")
    bc.mark_launched(process)
    assert bc.unapplied(process) is None


def test_a_browser_that_is_not_set_up_is_not_given():
    got = bc.decide(selected=WORK, worker="claude", has_switch=True, browsers=_machine(extension={"state": "setup_required", "needs": "extension"}))
    assert (got.browser, got.reason, got.asked, got.name, got.extension, got.mcp_spec()) == ("", "setup_required", WORK, "Work", False, None)
    debug = bc.decide(selected=DEBUG, worker="codex", browsers=_machine())
    assert (debug.extension, debug.mcp_spec().name) == (False, "chrome_debug")
    assert bc.decide(selected=WORK, worker="claude", has_switch=True, browsers=_machine(extension={"state": "failing", "error": "x"})).browser == WORK, \
        "a failing browser is still the session's: it is told, it does not move"


def test_a_stored_value_names_a_browser_or_nothing():
    """A choice is a browser's id; the old kind form names the same browser, a driver's name none."""
    from flow_sdk.core import browser_drivers as bd

    assert [bd.driver_of(value) for value in (
        "extension", WORK, DEBUG, INTERNAL, "chrome.extension.name.Profile 2", "chrome.cdp.name.agent-default", "chrome.extension", "",
    )] == ["", "extension", "chrome_debug", "agent", "extension", "agent", "", ""]
    assert (bd.listed(WORK), bd.listed(DEBUG), bd.listed(INTERNAL)) == (True, True, False)
    for refused in ("chrome:", "extension", "agent"):
        with pytest.raises(ValueError):
            bc.known_browser(refused)
    with pytest.raises(ValueError, match="cannot be selected"):
        bc.known_browser(INTERNAL)
    assert bc.known_browser("chrome.cdp.name.agent-default", unlisted=True) == INTERNAL, "a session may be given it by name"


def test_a_session_keeps_its_first_decision():
    """The first launch's browser becomes the session's own, so a later selection does not move it."""
    process = AgenticProcess(context_data={"other": 1, "browser_verified": {"browser": "x"}})
    assert bc.keep_choice(process, WORK, "selected") and not bc.keep_choice(process, WORK, "selected")
    assert process.context_data == {"other": 1, "browser": WORK, "browser_source": "selected"}, "a proof of the last browser is not this one's"
    later = bc.decide(session=process.context_data["browser"], session_source=process.context_data["browser_source"],
                      selected=DEBUG, worker="claude", has_switch=True, browsers=_machine())
    assert (later.browser, later.source) == (WORK, "selected")
    assert bc.keep_choice(process, DEBUG, "user") and process.context_data["browser_source"] == "user"
    assert bc.keep_choice(process, "") and process.context_data == {"other": 1}


def test_a_browser_is_proven_by_its_own_kind_of_proof():
    """One of the person's own only by the session's check of its profile; Flowpad's also by a call that worked."""
    worked = {"family": "chrome_debug", "failed": False, "at": "t5"}
    mine = bc.BrowserLaunch(browser=WORK, kind="extension", source="selected")
    process = AgenticProcess(context_data={})
    assert bc.proof(process, mine, {"family": "extension", "failed": False, "at": "t5"}) == ("", ""), "a call says nothing about the profile"
    process.context_data = {"browser_verified": {"browser": WORK, "at": "t3"}}
    assert bc.proof(process, mine, None) == (WORK, "t3")
    assert bc.proof(process, bc.BrowserLaunch(browser=DEBUG, kind="chrome_debug"), worked) == (DEBUG, "t5")
    assert bc.proof(process, bc.BrowserLaunch(), worked) == ("", "")


def test_a_browser_is_a_folder(tmp_path, monkeypatch):
    """A driver nothing in the code names: its folder alone makes it listed, attached with its own
    server (config filled in) and limited to the workers it declares."""
    from flow_sdk.core import browser_drivers as bd

    root = tmp_path / "browser_driver"
    (root / "lynx").mkdir(parents=True)
    (root / "lynx" / "browser_driver.json").write_text(json.dumps({
        "name": "lynx", "title": "Lynx", "workers": {"codex": {"setup": "install lynx"}}, "managed": True,
        "mcp": {"name": "lynx", "command": "lynx-mcp", "args": ["--port", "{port}", "--as", "{driver}", "--on", "{browser}"]},
        "config_fields": [{"name": "port"}], "defaults": {"port": "7000"}, "tool_prefixes": ["mcp__lynx__"],
        "about": "Lynx.",
    }))
    monkeypatch.setattr(bd, "SHIPPED_ROOT", root)
    bd._registry.cache_clear()
    prefs: dict = {}
    monkeypatch.setattr("flow_sdk.preferences.read_instance_pref", lambda key, default: prefs.get(key, default))
    monkeypatch.setattr("flow_sdk.preferences.write_instance_pref", lambda key, value: prefs.__setitem__(key, value) or True)
    try:
        lynx = BrowserSpec(app="lynx", profile="lynx-default", name="Lynx", driver="lynx")
        assert (tuple(d.name for d in bd.list_drivers()), bd.driver_of(lynx.id), bd.listed(lynx.id), bc._family("mcp__lynx__open")) == (("lynx",), "lynx", True, "lynx")
        ask = dict(selected=lynx.id, browsers=[lynx])
        on_codex = bc.decide(**ask, worker="codex")
        assert (on_codex.kind, bd.instructions_for(on_codex.kind)) == ("lynx", "Lynx.")
        assert on_codex.mcp_spec().args == ["--port", "7000", "--as", "lynx", "--on", lynx.id]
        bd.write_config("lynx", {"port": "7100"})
        assert bc.decide(**ask, worker="codex").mcp_spec().args[1] == "7100", "a saved setting fills the server's arguments"
        with pytest.raises(bd.BrowserConfigError):
            bd.write_config("lynx", {"port": "80"})
        on_claude = bc.decide(**ask, worker="claude")
        assert (on_claude.browser, on_claude.reason, on_claude.asked) == ("", "worker_cannot_use", lynx.id), "a worker it does not name has no browser"
        assert bd.worker_state("lynx", "claude") == "unsupported"
    finally:
        bd._registry.cache_clear()


def test_one_browser_is_selected_on_this_computer(monkeypatch):
    """One id for every project, saved on this instance; what was kept per project before reads
    as the selected browser only when every project agreed."""
    prefs: dict = {}
    monkeypatch.setattr("flow_sdk.preferences.read_instance_prefs", lambda keys: {key: prefs.get(key, default) for key, default in keys.items()})
    monkeypatch.setattr("flow_sdk.preferences.write_instance_pref", lambda key, value: prefs.__setitem__(key, value) or True)
    assert bc.selected_browser() == ""
    prefs["preferences.browser.pick"] = {"p1": DEBUG, "p2": "canary.cdp.name.chrome_debug-default"}
    assert bc.selected_browser() == DEBUG, "every project picked the same browser"
    prefs["preferences.browser.pick"]["p3"] = "extension"
    assert bc.selected_browser() == "", "they did not agree: none is selected"
    assert bc.set_selected_browser(DEBUG) == DEBUG == bc.selected_browser()
    for refused in (INTERNAL, "safari", "agent"):
        with pytest.raises(ValueError):
            bc.set_selected_browser(refused)
    prefs[bc.PREF_SELECTED] = INTERNAL
    assert bc.selected_browser() == "", "a saved value that names no listed browser selects none"
    assert bc.set_selected_browser("") == "" == bc.selected_browser()


def test_the_row_holds_every_manifest_field():
    """A manifest field the row lacks fails the indexing of every shipped asset at boot."""
    from flow_sdk.builtin.browser_driver import BrowserDriver
    from flow_sdk.fs_store.schema_registry import check_asset_spec
    from flow_sdk.schema.data_spec.browser_driver_spec import BrowserDriverSpec

    check_asset_spec("browser_driver", BrowserDriver, BrowserDriverSpec)


def test_a_manifest_that_recommended_a_browser_still_loads():
    from flow_sdk.schema.data_spec.project_manifest_spec import ProjectManifestSpec

    assert "browser" not in ProjectManifestSpec.model_validate({"browser": "extension"}).model_dump()


@pytest.mark.parametrize(
    ("launch", "want"),
    [
        (bc.BrowserLaunch(browser=WORK, name="Work", kind="extension", source="selected"),
         ("Your browser: **Work** (`chrome:Profile 2`) — the browser selected on this computer.", "flow browser error chrome:Profile 2",
          "mcp__claude-in-chrome__*", "flow browser verify")),
        (bc.BrowserLaunch(browser=DEBUG, name="Chrome debug", kind="chrome_debug", source="user"), ("the user chose it for this session",)),
        (bc.BrowserLaunch(reason="nothing_selected"), ("This session has no browser: none is selected on this computer.", "! flow browser setup")),
        (bc.BrowserLaunch(reason="worker_cannot_use", asked=WORK, name="Work", worker="codex"),
         ("Work (`chrome:Profile 2`) cannot be used by this session's worker (codex)",)),
        (bc.BrowserLaunch(reason="setup_required", asked=WORK, name="Work"), ("! flow browser setup chrome:Profile 2",)),
    ],
)
def test_the_session_is_told_its_browser_by_name(launch, want):
    from flow_sdk.builtin.agentic_process.system_prompt import browser_layer

    text = browser_layer(launch)
    assert all(part in text for part in want), text
    assert "{" not in text, "every placeholder is filled"
    assert text.count("# Browser control") == 1 and len(text) < 1200, "one short section, from the one file"


def test_browser_control_off_gives_the_selected_browser_to_no_session():
    """Off: a session nobody gave a browser gets none and is told nothing; one that was given a browser by
    name (the user's order, its launch, its tab) keeps it, with the one section and the commands for it."""
    from flow_sdk.builtin.agentic_process.system_prompt import browser_layer

    debug = BrowserSpec(app="canary", profile="chrome_debug-default", name="Chrome debug", driver="chrome_debug")
    off = bc.decide(selected=debug.id, browsers=[debug], worker="claude", control=False)
    assert (off.browser, off.reason, off.mcp_spec(), off.extension, browser_layer(off)) == ("", "control_off", None, False, "")
    assert bc.decide(selected=debug.id, browsers=[debug], worker="claude").browser == debug.id, "on: as before"
    for source in ("user", "launch", "tab"):
        given = bc.decide(session=debug.id, session_source=source, browsers=[debug], worker="claude", control=False)
        text = browser_layer(given)
        assert given.browser == debug.id and "mcp__chrome_debug__*" in text and "flow process tab --new" in text, source
    pinned = bc.decide(session=debug.id, selected=debug.id, browsers=[debug], worker="claude", control=False)
    assert pinned.reason == "control_off", "a browser pinned from the selected one is not a given one"


def _flags(runtime=None, chrome=False):
    opts = ClaudeAgentOptions()
    if runtime is not None:
        opts.apply_process_mcp(runtime)
    opts.browser_extension = chrome
    return opts._emit_flags()


def test_agent_browser_adds_to_user_servers_without_strict():
    flags = _flags(ProcessMcpRuntime(mcp_config_json=to_mcp_config_json([mcp_spec()]), strict=False))
    assert "--mcp-config" in flags and "--strict-mcp-config" not in flags and "--chrome" not in flags


@pytest.mark.parametrize(("cli_config", "strict"), [({}, False), ({"ignore_user_mcp_servers": True}, True)])
def test_a_process_may_run_without_the_owners_mcp_servers(cli_config, strict):
    """The browser's server alone adds to the owner's servers; a process that asked for its own set replaces them."""
    from types import SimpleNamespace

    from flow_sdk.builtin.agentic_process.process_assets import ProcessAssets

    process = SimpleNamespace(driver=get_driver("claude"), resolved_mcp_servers=lambda: [], cli_config=cli_config)
    runtime = ProcessAssets._mcp_runtime(SimpleNamespace(process=process), bc.BrowserLaunch(browser=INTERNAL, kind="agent", worker="claude"))
    assert runtime.mcp_config_json and runtime.strict is strict


def test_extension_is_chrome_flag_only():
    flags = _flags(chrome=True)
    assert "--chrome" in flags and "--mcp-config" not in flags


def test_last_browser_use(tmp_path):
    t = tmp_path / "s.jsonl"
    rows = [
        {"timestamp": "t1", "message": {"content": [{"type": "tool_use", "id": "a", "name": "Bash", "input": {}}]}},
        {"timestamp": "t2", "message": {"content": [{"type": "tool_use", "id": "b", "name": "mcp__agent_browser__browser_navigate", "input": {"url": "https://example.com"}}]}},
        {"timestamp": "t3", "message": {"content": [{"type": "tool_result", "tool_use_id": "b", "is_error": True}]}},
    ]
    t.write_text("\n".join(json.dumps(r) for r in rows))
    assert bc.last_browser_use(t) == {"family": "agent", "tool": "browser_navigate", "url": "https://example.com", "at": "t2", "failed": True}
    assert bc.last_browser_use(tmp_path / "missing.jsonl") is None


def test_last_browser_use_codex(tmp_path):
    t = tmp_path / "codex.jsonl"
    item = {"type": "mcp_tool_call", "server": "agent_browser", "tool": "browser_navigate", "arguments": {"url": "https://example.com"}, "error": None, "status": "completed"}
    t.write_text(json.dumps({"type": "item.completed", "item": item}))
    got = bc.last_browser_use(t)
    assert got["family"] == "agent" and got["url"] == "https://example.com" and got["at"]  # mtime stands in


# ── every worker renders the same launch with its own CLI switches ───────────

#: What a launch must never write: the user's own harness configs.
_GLOBAL = (".claude", ".claude.json", ".codex", ".copilot", ".config/opencode")


@pytest.fixture
def no_global_writes(monkeypatch):
    home = Path.home()
    hits: list[str] = []

    def guard(path) -> None:
        rel = str(Path(path).expanduser()).removeprefix(str(home) + "/")
        if any(rel == g or rel.startswith(g + "/") for g in _GLOBAL):
            hits.append(rel)

    real_open, real_write = builtins.open, Path.write_text

    def open_(file, mode="r", *a, **k):
        if any(m in mode for m in "wax+"):
            guard(file)
        return real_open(file, mode, *a, **k)

    def write_text(self, *a, **k):
        guard(self)
        return real_write(self, *a, **k)

    monkeypatch.setattr(builtins, "open", open_)
    monkeypatch.setattr(Path, "write_text", write_text)
    yield hits


@pytest.mark.parametrize("vendor", VENDORS, ids=lambda v: v.key)
@pytest.mark.parametrize("selected", [DEBUG, WORK, ""])
def test_each_worker_renders_the_launch_as_cli_switches(vendor, selected, no_global_writes, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    process = AgenticProcess(worker_type=vendor.worker_type, workdir="/repo")
    driver = get_driver(vendor.key)
    opts = driver.cli_options(process)
    opts.session_id = "00000000-0000-4000-8000-000000000000"  # deepagents' runner needs one
    launch = bc.decide(selected=selected, worker=vendor.key, has_switch=opts.EXTENSION_FLAG is not None, browsers=_machine())
    server = launch.mcp_spec()
    runtime = driver.prepare_process_mcp([server] if server else [])
    if server:
        runtime = runtime.model_copy(update={"strict": False})
    opts.apply_process_mcp(runtime)
    opts.browser_extension = launch.extension
    argv = opts.cli_cmd()
    rendered = " ".join(map(str, argv)) + json.dumps(runtime.config_fragment)

    if selected == WORK and opts.EXTENSION_FLAG is None:
        assert launch.reason == "worker_cannot_use", "a worker with no extension switch has no browser: never another one"
    if launch.extension:
        assert opts.EXTENSION_FLAG in argv
    elif launch.browser:
        assert "chrome_debug" in rendered, f"{vendor.key}: the browser server is not in its launch"
        assert not opts.STRICT_MCP_FLAG or opts.STRICT_MCP_FLAG not in argv, "Flowpad's server alone is additive"
    if not launch.extension:
        assert not opts.EXTENSION_FLAG or opts.EXTENSION_FLAG not in argv
    assert not re.search(r"--browser\W+\w+:agent\b", rendered), f"{vendor.key}: the internal browser joined a launch that did not name it"
    assert not no_global_writes, f"{vendor.key} wrote global config: {no_global_writes}"


def test_scan_extension_finds_the_profile_it_is_installed_in(tmp_path, monkeypatch):
    from flow_sdk.core import browser_profiles as bp

    root = tmp_path / "Google/Chrome"
    (root / "Profile 1/Extensions/ext-id").mkdir(parents=True)
    (root / "Default").mkdir(parents=True)
    state = {"profile": {"info_cache": {"Default": {"name": "Shlomo"}, "Profile 1": {"name": "Work", "user_name": "w@x.com"}}}}
    (root / "Local State").write_text(json.dumps(state))
    monkeypatch.setattr(bp, "_profile_roots", lambda b, os_name: [root] if b.id == "chrome" else [])
    scan = bp.scan_extension("ext-id")
    assert {(p.profile.name, p.installed) for p in scan.profiles} == {("Shlomo", False), ("Work", True)}
    assert not scan.denied
    (root / "Local State").write_text("{}")  # unreadable shape ⇒ unknown, not absent
    (root / "Profile 1/History").write_text("")
    blind = bp.scan_extension("ext-id")
    assert blind.denied
    by_folder = {p.profile.id: p for p in blind.profiles}
    assert {k: (p.profile.name, p.installed) for k, p in by_folder.items()} == {
        "Default": ("Default", False), "Profile 1": ("Profile 1", True)}, "an unreadable list is read off the folders"
    assert by_folder["Profile 1"].profile.last_used and not by_folder["Default"].profile.last_used


def test_the_browsers_are_one_per_profile(tmp_path, monkeypatch):
    """The list the footer menu and `flow browser list` share: one browser per real profile and a
    listed managed driver's own window. Flowpad's internal browser is in no list."""
    from flow_sdk.core import browser_drivers as bd
    from flow_sdk.core import browser_profiles as bp
    from flow_sdk.core import own_browsers

    root = tmp_path / "Google/Chrome"
    (root / "Profile 2/Extensions/ext-id").mkdir(parents=True)
    (root / "Default").mkdir(parents=True)
    (root / "Local State").write_text(json.dumps({"profile": {"info_cache": {"Default": {"name": "Home"}, "Profile 2": {"name": "Work"}}}}))
    monkeypatch.setattr(bp, "_profile_roots", lambda b, os_name: [root] if b.id == "chrome" else [])
    monkeypatch.setattr(bp, "app_binary", lambda app, os_name=None: "/bin/chrome" if app == "chrome" else None)
    monkeypatch.setattr(own_browsers, "base_dir", lambda: tmp_path / "browser")
    monkeypatch.setattr(bd, "read_config", lambda name: {"app": "", "profile": "default"})

    debug, work = "chrome:chrome_debug-default", "chrome:Profile 2"
    window = {debug: "ready"}
    monkeypatch.setattr(bd, "window_state", lambda own: window.get(own.id, "ready"))
    saved: dict = {}
    monkeypatch.setattr("flow_sdk.preferences.read_instance_prefs", lambda keys: {key: saved.get(key, default) for key, default in keys.items()})
    monkeypatch.setattr("flow_sdk.preferences.write_instance_pref", lambda key, value: saved.__setitem__(key, value))

    scan = bp.scan_extension("ext-id")
    rows = lambda **k: {b.id: b for b in bd.list_browsers(scan=scan, **k)}  # noqa: E731
    assert {b.icon for b in rows().values()} == {"chrome"}, "a browser is drawn as the browser app it is, never as its driver"
    shape = lambda **k: {i: (b.name, b.owner, b.driver, b.state, b.needs, b.action, b.pickable) for i, b in rows(**k).items()}  # noqa: E731
    assert shape() == {
        debug: ("Chrome debug", "flowpad", "chrome_debug", "ready", "", "open", True),
        "chrome:Default": ("Home", "user", "extension", "setup_required", "name", "setup", False),
        work: ("Work", "user", "extension", "setup_required", "name", "setup", False),
    }, "a browser of the person's own is set up by hand: until they name it, it is not offered"
    assert set(shape(unlisted=True)) - set(shape()) == {INTERNAL}, "the internal browser is found by its id, and listed nowhere"
    assert bd.needs_name(work) and not bd.needs_name(debug) and not bd.needs_name("extension")
    with pytest.raises(ValueError, match="not set up"):
        bc.known_browser(work)
    window[debug] = "not_installed"
    assert shape()[debug][3:] == ("setup_required", "app", "install", False)
    window[debug] = "running"
    assert shape()[debug][3::2] == ("connected", "show"), "a window that answers: its button brings it forward"
    bd.report_error(debug, "the page returned 401")
    assert (rows()[debug].state, rows()[debug].error) == ("connected", "the page returned 401"), \
        "a session's word about a page on a running window is a warning: the browser still works"
    bd.report_error(debug, "Codex did not open the test page", checked=True)
    assert rows()[debug].state == "failing", "a failed check of the browser is failing"
    bd.report_error(debug, "")

    # The project's actions. The name that sets a browser up selects it when none is selected;
    # renaming one that is set up selects nothing; selecting a browser ends a failure reported on it.
    import asyncio

    from flow_sdk.builtin.project import Project

    project = Project(name="p")
    act = lambda call: asyncio.run(call).data  # noqa: E731
    assert act(project.browser_name_action(debug, "Debug"))["selected"] == "", "a rename is not a selection"
    assert act(project.browser_name_action(work, "Work"))["selected"] == work
    bd.report_error(work, "signed out")
    assert act(project.set_browser_action(work)) == {"browser": work} and rows()[work].error == ""
    saved.clear()

    # What this machine keeps about a browser: the person's own name for it, a reported failure,
    # and that it is hidden. What was saved under the old kind id is the same browser's.
    saved[bd.PREF_NAMES] = {"chrome.extension.name.Profile 2": "LinkedIn"}
    bd.rename_browser("chrome:Default", "Home PC")
    assert (shape()[work][3:], shape()["chrome:Default"][3:]) == (("ready", "", "open", True), ("setup_required", "extension", "setup", False)), \
        "named: what is left is what its driver needs"
    assert bc.known_browser(work) == work
    saved[bd.PREF_HIDDEN] = {"chrome.extension.name.Default": True}
    bd.report_error(work, "signed out")
    bd.report_error("chrome:Default", "ignored: nothing to fail there")
    seen = lambda **k: (rows(**k)[work].state, rows(**k)[work].error)  # noqa: E731
    assert (rows()[work].name, seen()) == ("LinkedIn", ("failing", "signed out")), "renaming never changes the id"
    assert (rows()["chrome:Default"].hidden, rows()["chrome:Default"].state) == (True, "setup_required")
    assert seen(proven=(work, "2999-01-01T00:00:00Z")) == ("connected", ""), "a later proof ends it"
    assert seen(proven=(work, "2000-01-01T00:00:00Z"))[0] == "failing", "an earlier one does not"
    assert seen(proven=(debug, "2999-01-01T00:00:00Z"))[0] == "failing", "nor does another browser's"
    bd.report_error(work, "")
    assert seen()[0] == "ready", "set up and at rest: nothing says it is connected"

    bd.hide_browser("chrome.extension.name.Default", False)
    assert not rows()["chrome:Default"].hidden and saved[bd.PREF_HIDDEN] == {}, "a write leaves the new id only"
    bd.hide_browser(work, True)
    monkeypatch.setattr("flow_sdk.builtin.agentic_process.browser_choice.machine_view", lambda **k: list(rows(unlisted=k.get("unlisted", False)).values()))
    from flow_sdk import browsers

    assert work not in {b.id for b in browsers.list_browsers()} and browsers.get_browser(work).hidden, "hidden: off the list, still known"
    assert browsers.get_browser(INTERNAL) is not None and INTERNAL not in {b.id for b in browsers.list_browsers(include_hidden=True)}
    bd.report_error(work, "signed out")
    bd.reset_browser(work)
    assert (shape()[work][3:5], rows()[work].hidden) == (("setup_required", "name"), False), "reset: set up again from scratch"


def test_last_browser_use_opencode_and_deepagents(tmp_path):
    """OpenCode names a tool ``<server>_<tool>``; Deep Agents names it bare, so the session's own driver is credited."""
    oc = tmp_path / "opencode_transcript.jsonl"
    oc.write_text(json.dumps({"type": "tool_use", "timestamp": 1795208705729, "part": {
        "type": "tool", "tool": "chrome_debug_browser_navigate", "state": {"status": "completed", "input": {"url": "https://a.example"}}}}) + "\n")
    use = bc.last_browser_use(oc)
    assert (use["family"], use["url"], use["failed"], use["at"][:4]) == ("chrome_debug", "https://a.example", False, "2026")
    da = tmp_path / "deepagents_transcript.jsonl"
    da.write_text("".join(json.dumps(r) + "\n" for r in (
        {"type": "tool_call", "timestamp": "2026-11-20T21:05:13+00:00", "tool_call_id": "t1", "name": "browser_navigate", "input": {"url": "https://b.example"}},
        {"type": "tool_result", "tool_call_id": "t1", "name": "browser_navigate", "is_error": True},
    )))
    assert bc.last_browser_use(da) is None, "a bare name belongs to no driver by itself"
    use = bc.last_browser_use(da, unnamed="agent")
    assert (use["family"], use["url"], use["failed"]) == ("agent", "https://b.example", True)


def test_last_browser_use_copilot(tmp_path):
    t = tmp_path / "copilot.jsonl"
    start = {"toolCallId": "c1", "mcpServerName": "agent_browser", "mcpToolName": "browser_navigate", "arguments": {"url": "https://example.com"}}
    rows = [
        {"type": "tool.execution_start", "timestamp": "t1", "data": start},
        {"type": "tool.execution_complete", "timestamp": "t2", "data": {"toolCallId": "c1", "success": False}},
    ]
    t.write_text("\n".join(json.dumps(r) for r in rows))
    assert bc.last_browser_use(t) == {"family": "agent", "tool": "browser_navigate", "url": "https://example.com", "at": "t1", "failed": True}


class _FakeChild:
    def __init__(self):
        self.sent = []
        self.stdin = self
        self.stdout = iter(['{"jsonrpc":"2.0","id":"proxy-init","result":{}}\n'])

    def write(self, s):
        self.sent.append(json.loads(s))

    def flush(self):
        pass

    def close(self):
        pass

    def wait(self):
        return 0

    def kill(self):
        self.killed = True


def _serve(monkeypatch, tmp_path, lines, ensure):
    spawned = []
    monkeypatch.setattr(ab.own_browsers, "base_dir", lambda: tmp_path)
    (tmp_path / "tools.json").write_text(json.dumps({"server": ab.PLAYWRIGHT_MCP, "tools": [{"name": "browser_navigate"}]}))
    monkeypatch.setattr(ab, "ensure_running", ensure)
    def spawn(port, target=""):
        spawned.append(_FakeChild())
        spawned[-1].target = target
        return spawned[-1]

    monkeypatch.setattr(ab, "_spawn_playwright", spawn)
    out = io.StringIO()
    # A callable among the lines runs between two messages (the person switching the tab mid-run).
    ab.serve((json.dumps(m) + "\n" for m in lines if not (callable(m) and (m() or True))), out)
    return [json.loads(x) for x in out.getvalue().splitlines()], spawned


_INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}
_CALL = {"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "browser_navigate", "arguments": {"url": "x"}}}


def test_agent_browser_list_opens_no_window(monkeypatch, tmp_path):
    def ensure(_):
        raise AssertionError("no window before the first call")

    replies, spawned = _serve(monkeypatch, tmp_path, [_INIT, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}], ensure)
    assert replies[1]["result"]["tools"] == [{"name": "browser_navigate"}] and not spawned


def test_agent_browser_first_call_starts_it_once(monkeypatch, tmp_path):
    calls = []
    ensure = lambda _: calls.append(1) or ab.AgentBrowserStatus(up=True, port=1234)  # noqa: E731
    _, spawned = _serve(monkeypatch, tmp_path, [_INIT, {**_CALL, "id": 3}, {**_CALL, "id": 4}], ensure)
    assert calls == [1] and len(spawned) == 1
    assert [m.get("id") for m in spawned[0].sent] == ["proxy-init", None, 3, 4]


def _window_with(monkeypatch, tabs):
    """The driver's window is up, with these tabs open (read on every call)."""
    monkeypatch.setattr(ab, "status", lambda browser=None: ab.AgentBrowserStatus(up=True, port=1234))
    monkeypatch.setattr(ab, "_listed", lambda port: [{"id": t} for t in tabs])


def test_a_run_with_its_own_tab_cannot_open_select_or_close_tabs(monkeypatch, tmp_path):
    """Selecting a tab raises the browser over the person's work; a run that has its tab never needs to."""
    (tmp_path / "tab").write_text("T1")
    monkeypatch.setenv(ab.TAB_FILE_ENV, str(tmp_path / "tab"))
    _window_with(monkeypatch, ["T1"])
    ensure = lambda _: ab.AgentBrowserStatus(up=True, port=1234)  # noqa: E731
    select = {**_CALL, "id": 3, "params": {"name": "browser_tabs", "arguments": {"action": "select", "index": 1}}}
    listing = {**_CALL, "id": 4, "params": {"name": "browser_tabs", "arguments": {"action": "list"}}}
    replies, spawned = _serve(monkeypatch, tmp_path, [_INIT, select, listing], ensure)
    assert replies[1]["id"] == 3 and replies[1]["result"]["isError"]
    assert [m.get("id") for m in spawned[0].sent][-1] == 4  # a list still reaches the browser


def test_a_session_moves_to_its_new_tab_on_the_next_call_and_has_none_once_removed(monkeypatch, tmp_path):
    tab = tmp_path / "tab"
    tab.write_text("T1")
    monkeypatch.setenv(ab.TAB_FILE_ENV, str(tab))
    ensure = lambda _: ab.AgentBrowserStatus(up=True, port=1234)  # noqa: E731
    open_tabs = ["T1", "T2"]
    _window_with(monkeypatch, open_tabs)
    lines = [_INIT, {**_CALL, "id": 3}, {**_CALL, "id": 4}, lambda: tab.write_text("T2"), {**_CALL, "id": 5},
             lambda: open_tabs.remove("T2"), {**_CALL, "id": 7}, lambda: tab.write_text(""), {**_CALL, "id": 6}]
    replies, spawned = _serve(monkeypatch, tmp_path, lines, ensure)
    assert [c.target for c in spawned] == ["T1", "T2"]  # one browser attach per tab, not per call
    assert [m.get("id") for m in spawned[0].sent][-2:] == [3, 4] and spawned[0].killed
    assert [m.get("id") for m in spawned[1].sent][-1] == 5
    said = {r["id"]: r["result"]["content"][0]["text"] for r in replies if r["id"] in (6, 7)}
    assert said == {7: ab.TAB_GONE, 6: ab.NO_TAB}  # closed in the browser itself; then taken away


def test_a_session_never_given_a_tab_sees_the_whole_browser(monkeypatch, tmp_path):
    monkeypatch.setenv(ab.TAB_FILE_ENV, str(tmp_path / "never-written"))
    ensure = lambda _: ab.AgentBrowserStatus(up=True, port=1234)  # noqa: E731
    select = {**_CALL, "id": 3, "params": {"name": "browser_tabs", "arguments": {"action": "select", "index": 1}}}
    _, spawned = _serve(monkeypatch, tmp_path, [_INIT, select], ensure)
    assert spawned[0].target == "" and [m.get("id") for m in spawned[0].sent][-1] == 3


def test_agent_browser_start_failure_is_a_tool_error(monkeypatch, tmp_path):
    def ensure(_):
        raise ab.AgentBrowserError("NO_BROWSER: neither Chrome nor Edge is installed")

    replies, _ = _serve(monkeypatch, tmp_path, [_INIT, {**_CALL, "id": 3}, {"jsonrpc": "2.0", "id": 5, "method": "ping"}], ensure)
    assert replies[1]["result"]["isError"] and "NO_BROWSER" in replies[1]["result"]["content"][0]["text"]
    assert replies[2] == {"jsonrpc": "2.0", "id": 5, "result": {}}  # still serving


def test_a_browser_that_relaunched_itself_is_still_up(tmp_path, monkeypatch):
    """Chrome's update restart keeps the port and profile under a new pid: status follows it, so
    Open brings that window forward instead of failing to start a second one on the same profile."""
    monkeypatch.setattr(ab.own_browsers, "base_dir", lambda: tmp_path)
    profile = ab.own_browsers.main_browser("agent").profile
    (tmp_path / "state.json").write_text(json.dumps({"mode": "agent", "browser": "chrome", "pid": 111, "port": 5555}))
    monkeypatch.setattr(ab, "pid_is_alive", lambda pid: pid == 222)
    monkeypatch.setattr(ab, "cdp_up", lambda port: port == 5555)
    monkeypatch.setattr(ab, "_window_process", lambda port: ("chrome", str(profile), 222))

    assert ab.status() == ab.AgentBrowserStatus(up=True, pid=222, port=5555, browser="chrome")
    assert json.loads((tmp_path / "state.json").read_text())["pid"] == 222


def test_sessions_that_find_the_browser_down_at_once_start_one(tmp_path, monkeypatch):
    """Each session's browser server starts the window itself: a second one on the same profile never answers."""
    up, started = ab.AgentBrowserStatus(up=True, port=5555), []
    all_saw_it_down, asked = threading.Barrier(4), threading.local()

    def status(own):
        first, asked.once = not hasattr(asked, "once"), True
        if first:
            all_saw_it_down.wait()  # each found it down, none holds the lock yet
        return up if started else ab.AgentBrowserStatus()

    monkeypatch.setattr(ab.own_browsers, "base_dir", lambda: tmp_path)
    monkeypatch.setattr(ab, "status_of", status)
    monkeypatch.setattr(ab, "_start", lambda own: started.append(own.driver) or up)
    with ThreadPoolExecutor(4) as pool:
        assert list(pool.map(lambda _: ab.ensure_running(), range(4))) == [up] * 4
    assert started == ["agent"]


def test_the_browser_server_of_a_session_holds_no_database_layer():
    """Every session starts one and most never use it: with the layer it held 67 MB, without it 35."""
    loaded = "import sys, flow_sdk.core.agent_browser; print(sorted({'sqlalchemy', 'fastapi'} & set(sys.modules)))"
    out = subprocess.run([sys.executable, "-c", loaded], capture_output=True, text=True)
    assert out.stdout.strip() == "[]", out.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="npx stays there")
def test_npx_only_finds_playwright_and_does_not_stay_above_it(tmp_path, monkeypatch):
    server = tmp_path / "playwright-mcp"
    (tmp_path / "npx").write_text(f'#!/bin/sh\n[ "$4" = -c ] && echo "{server}"\n')
    (tmp_path / "npx").chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert ab._playwright_command.__wrapped__() == [str(server)]

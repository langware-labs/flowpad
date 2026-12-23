"""A managed browser window: one per instance and browser driver, on a profile of Flowpad's own.

Every MANAGED browser driver (``agentic-assets/browser_driver/<name>/``, ``managed: true``) runs
through this module; its config (``browser_drivers.read_config``) says which app, which of
Flowpad's own profiles and which debugging port — none of the user's sign-ins, and the ones made
there are kept.

The internal driver (``agent``) keeps ``~/.flow/instances/<instance>/browser/`` (``state.json``:
``{mode, browser, pid, port}``); any other driver has a folder of its own under
``browser/drivers/<name>/``. This module is the ONE writer of that state: the real-browser skill
reaches the same window through ``flow browser window`` (start | status | front | stop), never by
reading or writing the files itself.

A session gets ONE MCP server whose command is this module (``python -m
flow_sdk.core.agent_browser mcp --driver <name>``): a small stdio proxy that answers
``initialize`` and ``tools/list`` itself (the tool list is cached per instance), and starts (or
reuses) the window only on the FIRST ``tools/call`` — then pipes everything to Playwright MCP
attached over CDP. A session that never browses never opens a window.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Optional

from flow_sdk.core import browser_drivers
from flow_sdk.core.app_ports import free_port
from flow_sdk.instances.paths import instance_dir
from flow_sdk.pid_probe import pid_is_alive
from flow_sdk.schema.data_spec.spec import DataSpec

PLAYWRIGHT_MCP = "@playwright/mcp@latest"


class AgentBrowserStatus(DataSpec):
    up: bool = False
    pid: Optional[int] = None
    port: Optional[int] = None
    browser: str = ""


def _instance() -> str:
    return os.environ.get("FLOW_INSTANCE") or "prod"


def _base_dir(instance: str | None = None) -> Path:
    return instance_dir(instance or _instance()) / "browser"


def _driver_dir(instance: str | None = None, driver: str = browser_drivers.INTERNAL) -> Path:
    """The driver's own folder: the internal driver keeps the shared ``browser/`` one."""
    base = _base_dir(instance)
    return base if driver == browser_drivers.INTERNAL else base / "drivers" / driver


def _profile_dir(base: Path, profile: str) -> Path:
    """A profile of Flowpad's own; ``default`` is the folder the window always used."""
    return base / "profile" if profile in ("", "default") else base / "profiles" / profile


def profile_dir(driver: str = browser_drivers.INTERNAL, instance: str | None = None) -> Path:
    """Where the driver's window keeps its profile on this machine."""
    return _profile_dir(_driver_dir(instance, driver), browser_drivers.read_config(driver).get("profile") or "")


def _state_path(instance: str | None = None, driver: str = browser_drivers.INTERNAL) -> Path:
    return _driver_dir(instance, driver) / "state.json"


def _read_state(instance: str | None = None, driver: str = browser_drivers.INTERNAL) -> dict:
    try:
        return json.loads(_state_path(instance, driver).read_text())
    except (OSError, ValueError):
        return {}


def _write_state(state: dict, instance: str | None = None, driver: str = browser_drivers.INTERNAL) -> None:
    _state_path(instance, driver).write_text(json.dumps(state, indent=2))


def _fixed_port(driver: str) -> Optional[int]:
    """The port the driver's config pins, or None when it takes a free one."""
    port = browser_drivers.read_config(driver).get("port") or ""
    return int(port) if port.isdigit() else None


def cdp_up(port: object) -> bool:
    if not isinstance(port, int):
        return False
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1) as resp:
            return resp.status == 200
    except OSError:
        return False


def _window_process(port: int) -> Optional[tuple[str, str, int]]:
    """``(executable, profile folder, pid)`` of the browser serving the debugging ``port`` — whoever
    started it (a pinned port is reused when a person started a browser on it). Read off the
    process's own command line, the same way on every OS; None when none is found."""
    import psutil  # noqa: PLC0415

    flag = f"--remote-debugging-port={port}"
    for proc in psutil.process_iter(["cmdline"]):
        line = proc.info.get("cmdline") or []
        # The browser itself, not one of its helpers (a renderer, the GPU process: ``--type=``),
        # and as it was launched — macOS may run a code-signed copy from a temp folder.
        if flag in line and not any(arg.startswith("--type=") for arg in line):
            folder = next((arg.split("=", 1)[1] for arg in line if arg.startswith("--user-data-dir=")), "")
            return (line[0], folder, proc.pid) if folder else None
    return None


def _last_profile(folder: str) -> str:
    """The profile the browser on ``folder`` used last, as its own ``Local State`` names it; ``Default``
    when it names none."""
    try:
        state = json.loads((Path(folder) / "Local State").read_text(encoding="utf-8"))
        return str(state["profile"]["last_used"] or "Default")
    except (OSError, ValueError, KeyError, TypeError):
        return "Default"


def _front_launch(exe: str, folder: str, url: str, os_name: str, *, has_page: bool) -> list[str]:
    """The launch that brings the browser on ``folder`` to the front, as a command line; empty when none
    is needed. It always names the profile used last: a launch naming none makes a browser that holds
    several profiles show its profile picker. macOS raises the running process itself
    (``_bring_to_front``), so there a window that already has a page is not launched again."""
    from flow_sdk.core.browser_profiles import os_argv  # noqa: PLC0415

    if os_name == "mac" and has_page and not url:
        return []
    # macOS opens the app bundle, not the program inside it.
    app = next((parent for parent in Path(exe).parents if parent.suffix == ".app"), None) if os_name == "mac" else None
    args = [f"--user-data-dir={folder}", f"--profile-directory={_last_profile(folder)}", *([url] if url else [])]
    return os_argv(str(app or exe), args, os_name)  # type: ignore[arg-type]


def _bring_to_front(port: int, url: str = "") -> None:
    """Put the window on ``port`` in front of the person, the same way on every OS: launch its
    browser again on the same profile folder (``_front_launch``). The browser hands that launch to
    the window already running on it, which opens a window and comes to the front — what a person
    gets double-clicking the app. Raises ``AgentBrowserError``."""
    from flow_sdk.core.browser_profiles import current_os  # noqa: PLC0415
    from flow_sdk.server.launch import start_detached_process  # noqa: PLC0415

    found = _window_process(port)
    if found is None:
        raise AgentBrowserError(f"WINDOW_NOT_SHOWN: no browser found serving port {port}")
    exe, folder, pid = found
    # A page goes in through the window's own debugging port: a relaunch hands its address to the
    # running browser, which drops it when it was started with no window of its own.
    if url and open_page(port, url):
        url = ""
    os_name = current_os()
    if launch := _front_launch(exe, folder, url, os_name, has_page=bool(_pages(port))):
        start_detached_process(launch)
    if os_name == "mac":
        # macOS hands that launch to the running window without activating it: raise that very
        # process (never the app by name — the person's own Chrome may be the same app).
        start_detached_process(["osascript", "-l", "JavaScript", "-e",
                                f'ObjC.import("AppKit"); $.NSRunningApplication.runningApplicationWithProcessIdentifier({pid}).activateWithOptions(3)'])


def show_window(
    instance: str | None = None, driver: str = browser_drivers.INTERNAL, url: str = "", front: bool = True, tab: str = ""
) -> AgentBrowserStatus:
    """What a person's Open does: start the driver's window when it is not running, and (``front``) put
    it in front of them. With ``url``, the page already open on that site is shown — a second page on a
    site that allows one (WhatsApp Web) would end the first — and a page is opened only when none is.
    ``tab`` (an owner's ``BrowserTab`` target) is shown first when it is still open.
    A session's own start (:func:`ensure_running`) never steals focus."""
    current = ensure_running(instance, driver)
    port: int = current.port  # type: ignore[assignment]
    target = tab if tab and tab in {str(p.get("id") or "") for p in _pages(port)} else (page_on(port, url) if url else "")
    if target:
        activate_page(port, target)
        url = ""
    if front:
        _bring_to_front(port, url)
    elif url:
        open_page(port, url)
    return current


def _listed(port: int) -> Optional[list[dict]]:
    """The window's pages, as its debugging port lists them; None when it cannot be asked."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=1) as resp:  # noqa: S310 -- our own port
            tabs = json.loads(resp.read())
    except (OSError, ValueError):
        return None
    return [t for t in tabs if isinstance(t, dict) and t.get("type") == "page"]


def _pages(port: int) -> list[dict]:
    """:func:`_listed`, empty when the window cannot be asked."""
    return _listed(port) or []


def _missing(port: Optional[int], targets: set[str]) -> set[str]:
    """Those of ``targets`` the window on ``port`` answers it does not have: closed, or the browser restarted. A
    window that is not running or cannot be asked says nothing about its tabs: none."""
    pages = _listed(port) if port else None
    return set() if pages is None else targets - {str(t.get("id")) for t in pages}


def gone(driver: str, targets: set[str]) -> set[str]:
    """:func:`_missing`, for the driver's window."""
    return _missing(status(driver=driver).port, targets) if targets else set()


def _host(url: str) -> str:
    from urllib.parse import urlsplit  # noqa: PLC0415

    return urlsplit(url).netloc.lower()


def page_on(port: int, url: str) -> str:
    """The target id of the first page open on ``url``'s site; "" when none is."""
    host = _host(url)
    return next((str(t.get("id") or "") for t in _pages(port) if host and _host(str(t.get("url") or "")) == host), "")


def activate_page(port: int, target: str) -> bool:
    """Make ``target`` the window's shown tab. It does not bring the window in front."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/activate/{target}", timeout=1) as resp:  # noqa: S310
            return resp.status == 200
    except OSError:
        return False


def tabs(instance: str | None = None, driver: str = browser_drivers.INTERNAL) -> list[dict[str, str]]:
    """The pages open in the driver's window now, ``{host, title}`` each; empty when it is not up."""
    port = status(instance, driver).port
    if not port:
        return []
    return [{"host": _host(str(t.get("url") or "")), "title": str(t.get("title") or "")} for t in _pages(port)]


def open_page(port: int, url: str) -> str:
    """Open ``url`` in a new tab of the window on ``port``; the tab's target id, "" when it cannot be asked."""
    from urllib.parse import quote  # noqa: PLC0415

    request = urllib.request.Request(f"http://127.0.0.1:{port}/json/new?{quote(url, safe='')}", method="PUT")
    try:
        with urllib.request.urlopen(request, timeout=1) as answer:  # noqa: S310 -- as cdp_up asks the same port
            return str(json.loads(answer.read()).get("id") or "")
    except (OSError, ValueError):
        return ""


def status(instance: str | None = None, driver: str = browser_drivers.INTERNAL) -> AgentBrowserStatus:
    """What is running now. Never starts anything."""
    state = _read_state(instance, driver)
    pid = state.get("pid") if isinstance(state.get("pid"), int) else None
    pinned = _fixed_port(driver)
    if pinned is not None:
        # A pinned port is the window whoever started it: a browser the person launched on it counts.
        up, port = cdp_up(pinned), pinned
        pid = pid if pid_is_alive(pid) else None
    else:
        ours = driver != browser_drivers.INTERNAL or state.get("mode") == "agent"
        port = state.get("port")
        up = bool(ours and pid and cdp_up(port))
        if up and not pid_is_alive(pid):
            # The browser relaunched itself (an update's restart) under a new pid, same port and
            # profile: still our window, so follow it. Anything else on the port is not ours: drop
            # the pid so the next call does not probe and scan again.
            found = _window_process(port)  # type: ignore[arg-type]
            _, folder, live = found or ("", "", None)
            up = bool(found) and Path(folder) == profile_dir(driver, instance)
            pid = live if up else None
            _write_state({**state, "pid": pid}, instance, driver)
    return AgentBrowserStatus(
        up=up,
        pid=pid if up else None,
        port=port if up else None,
        browser=Path(state.get("browser") or "").name if up else "",
    )


def open_urls(instance: str | None = None) -> set[str]:
    """The addresses of the pages open in the agent browser now (no fragment); empty when it is not up."""
    port = status(instance).port
    if not port:
        return set()
    return {str(tab.get("url") or "").split("#")[0] for tab in _pages(port)}


def find_browser() -> Optional[str]:
    """The user's installed Chrome, else Edge — the order ``browser.mjs`` uses."""
    candidates = [os.environ.get("CHROME_BIN")]
    if sys.platform == "darwin":
        candidates += [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        ]
    elif sys.platform == "win32":
        for root in filter(None, (os.environ.get(k) for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"))):
            candidates += [
                str(Path(root, "Google", "Chrome", "Application", "chrome.exe")),
                str(Path(root, "Microsoft", "Edge", "Application", "msedge.exe")),
            ]
    else:
        candidates += [shutil.which(n) for n in ("google-chrome", "google-chrome-stable", "chromium", "microsoft-edge")]
    return next((c for c in candidates if c and Path(c).exists()), None)


class AgentBrowserError(RuntimeError):
    pass


def app_for(driver: str = browser_drivers.INTERNAL) -> str:
    """The browser app the driver's window runs, by ``browser_profiles`` id: the one its config
    names, else the first of its ``apps`` installed here, else the first it could run."""
    from flow_sdk.core.browser_profiles import app_binary  # noqa: PLC0415

    spec = browser_drivers.get(driver)
    if spec is None:
        return ""
    chosen = browser_drivers.read_config(driver).get("app") or ""
    return chosen or next((app for app in spec.apps if app_binary(app)), "") or next(iter(spec.apps), "")


def executable_for(driver: str = browser_drivers.INTERNAL) -> Optional[str]:
    """The program the driver's window runs (:func:`app_for`). None when it is not installed."""
    from flow_sdk.core.browser_profiles import app_binary  # noqa: PLC0415

    if browser_drivers.get(driver) is None:
        return None
    if driver == browser_drivers.INTERNAL and not browser_drivers.read_config(driver).get("app") and (found := find_browser()):
        return found
    app = app_for(driver)
    return app_binary(app) if app else None


def ensure_running(instance: str | None = None, driver: str = browser_drivers.INTERNAL) -> AgentBrowserStatus:
    """Start the driver's window, or reuse the one running. Raises ``AgentBrowserError``."""
    from filelock import FileLock  # noqa: PLC0415

    current = status(instance, driver)
    if current.up:
        return current
    base = _driver_dir(instance, driver)
    base.mkdir(parents=True, exist_ok=True)
    # Every session's browser server is a process of its own: one of them starts the window, the others that
    # asked meanwhile find it up (a second browser on the same profile never answers).
    with FileLock(str(base / "start.lock")):
        current = status(instance, driver)
        return current if current.up else _start(instance, driver)


def _start(instance: str | None, driver: str) -> AgentBrowserStatus:
    """A new window for the driver, up and recorded. One at a time: :func:`ensure_running` holds the lock."""
    exe = executable_for(driver)
    if not exe:
        spec = browser_drivers.get(driver)
        wanted = browser_drivers.read_config(driver).get("app") or ", ".join(spec.apps if spec else ())
        raise AgentBrowserError(f"NO_BROWSER: none of these is installed: {wanted}")
    base = _driver_dir(instance, driver)
    profile = profile_dir(driver, instance)
    profile.mkdir(parents=True, exist_ok=True)
    port = _fixed_port(driver) or free_port()
    with open(base / "browser.log", "w") as log:
        child = subprocess.Popen(
            [exe, f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
             "--no-first-run", "--no-default-browser-check", "about:blank"],
            stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
        )
    # Chrome answers CDP within a second or two; 15s matches browser.mjs (75 × 200ms).
    up = False
    for _ in range(75):
        up = cdp_up(port)
        if up or child.poll() is not None:
            break
        time.sleep(0.2)
    if not up:
        raise AgentBrowserError(f"BROWSER_DID_NOT_START: the agent profile may be open elsewhere ({profile})")
    state = _read_state(instance, driver)
    state.update({"mode": "agent", "browser": exe, "pid": child.pid, "port": port})
    _write_state(state, instance, driver)
    return AgentBrowserStatus(up=True, pid=child.pid, port=port, browser=Path(exe).name)


def stop(instance: str | None = None, driver: str = browser_drivers.INTERNAL) -> bool:
    """Close the window THIS module started for the driver. False when there is none of ours:
    a browser the person launched on a pinned port is theirs to close."""
    pid = _read_state(instance, driver).get("pid")
    if not isinstance(pid, int) or not pid_is_alive(pid):
        return False
    try:
        os.kill(pid, 15)
    except OSError:
        return False
    return True


def mcp_spec(driver: str = browser_drivers.INTERNAL):
    """The driver's server for a session — its manifest's ``mcp``, run by this interpreter."""
    return browser_drivers.mcp_spec_for(driver)


#: A file holding the run's own tab (``BrowserTab.target``; "" = no tab), named on the session's browser
#: server by its launch. Its process writes it (``AgenticProcess.use_tab``), so the tab can change mid-run.
TAB_FILE_ENV = "FLOWPAD_BROWSER_TAB_FILE"


def current_tab() -> Optional[str]:
    """The run's tab now: None when the run was never given a tab (no file: it sees the whole browser, as
    before tabs had owners), "" when its tab was taken away."""
    path = os.environ.get(TAB_FILE_ENV, "")
    try:
        return Path(path).read_text().strip() if path else None
    except FileNotFoundError:
        return None
    except OSError:
        return ""


def _endpoint(port: int, target: str = "") -> str:
    """Where Playwright MCP attaches: the whole browser, or — for a run that has its own tab — an
    endpoint that shows it only that tab (``one_tab_cdp``), so it never selects, and so never raises, another."""
    if not target:
        return f"http://127.0.0.1:{port}"
    from flow_sdk.core.one_tab_cdp import OneTab  # noqa: PLC0415

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=2) as resp:  # noqa: S310 -- our own port
            upstream = json.loads(resp.read())["webSocketDebuggerUrl"]
    except (OSError, ValueError, KeyError):  # no browser on the port (the tools probe): nothing to show
        return f"http://127.0.0.1:{port}"
    return f"ws://127.0.0.1:{OneTab(upstream, target).start()}/"


def _spawn_playwright(port: int, target: str = "") -> subprocess.Popen:
    npx = shutil.which("npx")
    if not npx:
        raise AgentBrowserError("NEEDS_SETUP: npx (Node.js) is not installed")
    return subprocess.Popen(
        [npx, "-y", PLAYWRIGHT_MCP, "--cdp-endpoint", _endpoint(port, target)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1,
    )


def _send(stream, msg: dict) -> None:
    stream.write(json.dumps(msg) + "\n")
    stream.flush()


def _reply(out, msg_id: object, result: dict) -> None:
    _send(out, {"jsonrpc": "2.0", "id": msg_id, "result": result})


def _error(out, msg_id: object, code: int, message: str) -> None:
    _send(out, {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}})


def _await_reply(child: subprocess.Popen, msg_id: object) -> dict:
    for line in child.stdout:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if msg.get("id") == msg_id:
            return msg
    raise AgentBrowserError("PLAYWRIGHT_MCP_EXITED: Playwright MCP closed before answering")


def _handshake(child: subprocess.Popen, init: dict) -> None:
    _send(child.stdin, {**init, "id": "proxy-init"})
    _await_reply(child, "proxy-init")
    _send(child.stdin, {"jsonrpc": "2.0", "method": "notifications/initialized"})


def _tools(init: dict) -> list:
    """Playwright MCP's tool list, cached per instance. Probed against a port where
    nothing listens: Playwright MCP connects on a tool call, not on list, so no window."""
    cache = _base_dir() / "tools.json"
    try:
        cached = json.loads(cache.read_text())
        if cached.get("server") == PLAYWRIGHT_MCP:
            return cached["tools"]
    except (OSError, ValueError, KeyError):
        pass
    child = _spawn_playwright(free_port())
    try:
        _handshake(child, init)
        _send(child.stdin, {"jsonrpc": "2.0", "id": "probe-list", "method": "tools/list"})
        tools = _await_reply(child, "probe-list")["result"]["tools"]
    finally:
        child.kill()
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"server": PLAYWRIGHT_MCP, "tools": tools}))
    return tools


def _start_playwright(init: dict, out, driver: str = browser_drivers.INTERNAL, target: str = "") -> subprocess.Popen:
    """The window (started or reused), then Playwright MCP on it (on ``target`` alone when given), its replies piped to ``out``."""
    child = _spawn_playwright(ensure_running(driver=driver).port, target)
    _handshake(child, init)

    def pump() -> None:
        for line in child.stdout:
            out.write(line)
            out.flush()

    threading.Thread(target=pump, daemon=True).start()
    return child


TAB_REFUSED = "This run has its own tab, already open and current: use it. Do not open, select or close tabs."
NO_TAB = "This session has no browser tab now. The person gives it one from the session's tab card."
TAB_GONE = "This session's browser tab is closed. The person gives it another one from the session's tab card."


def _tab_change(msg: dict, tab: Optional[str]) -> bool:
    """A call that would open, select or close a tab, in a run that has its own tab (``tab`` not None)."""
    params = msg.get("params") or {}
    action = (params.get("arguments") or {}).get("action")
    return tab is not None and str(params.get("name", "")).endswith("browser_tabs") and action in ("new", "select", "close")


def _refusal(driver: str, tab: str) -> str:
    """Why a run whose tab is ``tab`` cannot use the browser now; "" when it can. A tab lives in a running
    window: with none, starting one here could not bring it back."""
    if not tab:
        return NO_TAB
    port = status(driver=driver).port
    return TAB_GONE if not port or _missing(port, {tab}) else ""


def serve(inp, out, driver: str = browser_drivers.INTERNAL) -> None:
    """The lazy proxy: no window and no Playwright until the first ``tools/call``."""
    spec = browser_drivers.get(driver)
    server_name = spec.mcp.name if spec is not None and spec.mcp is not None else driver
    init: dict = {"jsonrpc": "2.0", "method": "initialize", "params": {}}
    child: Optional[subprocess.Popen] = None
    on_tab = ""
    for line in inp:
        try:
            msg = json.loads(line)
        except ValueError:
            msg = {}
        tab = current_tab() if msg.get("method") == "tools/call" else None  # one read per call
        if tab is not None and _tab_change(msg, tab):
            _reply(out, msg.get("id"), {"isError": True, "content": [{"type": "text", "text": TAB_REFUSED}]})
            continue
        if tab is not None:
            # The run's tab is read on every call: a switch (or a removal) takes effect on the next one.
            refused = _refusal(driver, tab)
            if child is not None and (refused or tab != on_tab):
                child.stdin.close()
                child.kill()
                child = None
            if refused:
                _reply(out, msg.get("id"), {"isError": True, "content": [{"type": "text", "text": refused}]})
                continue
            on_tab = tab
        if child is not None:
            child.stdin.write(line)
            child.stdin.flush()
            continue
        if not msg:
            continue
        method, msg_id = msg.get("method"), msg.get("id")
        if method == "initialize":
            init = {k: v for k, v in msg.items() if k != "id"}
            version = (msg.get("params") or {}).get("protocolVersion", "2025-03-26")
            _reply(out, msg_id, {"protocolVersion": version, "capabilities": {"tools": {}},
                                 "serverInfo": {"name": server_name, "version": "1"}})
        elif method == "tools/call":
            try:
                child = _start_playwright(init, out, driver, on_tab)
            except (AgentBrowserError, OSError) as exc:
                _reply(out, msg_id, {"isError": True, "content": [{"type": "text", "text": str(exc)}]})
                continue
            child.stdin.write(line)
            child.stdin.flush()
        elif msg_id is None:
            continue  # a notification before the first call
        elif method == "tools/list":
            try:
                _reply(out, msg_id, {"tools": _tools(init)})
            except (AgentBrowserError, OSError) as exc:
                _error(out, msg_id, -32603, str(exc))
        elif method == "ping":
            _reply(out, msg_id, {})
        else:
            _error(out, msg_id, -32601, f"{method} not supported")
    if child is not None:
        child.stdin.close()
        child.wait()


def _driver_arg(argv: list[str]) -> str:
    """``mcp [--driver NAME]`` — the internal driver when none is named."""
    return argv[argv.index("--driver") + 1] if "--driver" in argv[:-1] else browser_drivers.INTERNAL


if __name__ == "__main__":
    serve(sys.stdin, sys.stdout, _driver_arg(sys.argv[1:]))

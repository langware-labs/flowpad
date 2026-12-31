"""The window of one of Flowpad's own browsers: one per browser, on a profile of Flowpad's own.

A browser of Flowpad's own (``own_browsers``) is named by its id, everywhere here (``browser``; None = the
internal one). It says which app the window runs, on which of Flowpad's own profiles and on which debugging
port — none of the user's sign-ins, and the ones made there are kept. Two browsers are two windows, side by side.

Its folder holds the window's ``state.json`` (``{mode, browser, pid, port}``), start lock and log. This module
is the ONE writer of that state: the real-browser skill reaches the internal window through ``flow browser
window`` (start | status | front | stop), never by reading or writing the files itself.

A session gets ONE MCP server whose command is this module (``python -m
flow_sdk.core.agent_browser mcp --browser <id>``): a small stdio proxy that answers
``initialize`` and ``tools/list`` itself (the tool list is cached per instance), and starts (or
reuses) the window only on the FIRST ``tools/call`` — then pipes everything to Playwright MCP
attached over CDP. A session that never browses never opens a window.
"""

from __future__ import annotations

import functools
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from flow_sdk.core import browser_drivers, own_browsers
from flow_sdk.core.app_ports import free_port
from flow_sdk.core.own_browsers import OwnBrowser
from flow_sdk.instances.atomic import locked, read_json, write_json_atomic
from flow_sdk.pid_probe import pid_is_alive
from flow_sdk.schema.data_spec.spec import DataSpec

if TYPE_CHECKING:
    from flow_sdk.core.browser_profiles import OsName

PLAYWRIGHT_MCP = "@playwright/mcp@latest"
#: Tabs here work unseen, also at night. Chrome unloads a tab nobody looks at when the computer is short of memory,
#: and gives it a new target id: the channel or session that holds it (``BrowserTab.target``) then holds nothing.
#: And an experiment it switches on for some profiles draws by the screen's own clock: with the screen off no page
#: gets a frame, and one that builds itself in frames (Telegram Web) stays blank.
#: Another one (MemoryBallast) makes the browser hold a tenth of the computer's memory for nothing, 3.7 GB of 36.
WORK_UNSEEN = "--disable-features=UrgentPageDiscarding,CADisplayLinkInGpu,MemoryBallast"


class AgentBrowserStatus(DataSpec):
    up: bool = False
    pid: Optional[int] = None
    port: Optional[int] = None
    browser: str = ""


def _own(browser: Optional[str]) -> Optional[OwnBrowser]:
    """The browser an id names (None: the internal one), when it is Flowpad's own and is on this computer."""
    return own_browsers.main_browser(browser_drivers.INTERNAL) if browser is None else own_browsers.find(browser)


def _read_state(own: OwnBrowser) -> dict:
    return read_json(own.folder / "state.json")


def _write_state(own: OwnBrowser, state: dict) -> None:
    write_json_atomic(own.folder / "state.json", state)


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
    started it (a pinned port is reused when a person started a browser on it); None when none is found."""
    return _launched_with(f"--remote-debugging-port={port}")


def _launched_with(flag: str) -> Optional[tuple[str, str, int]]:
    """``(executable, profile folder, pid)`` of the browser launched with ``flag``. Read off the
    process's own command line, the same way on every OS; None when none is found."""
    import psutil  # noqa: PLC0415

    for proc in psutil.process_iter(["cmdline"]):
        line = proc.info.get("cmdline") or []
        # The browser itself, not one of its helpers (a renderer, the GPU process: ``--type=``),
        # and as it was launched — macOS may run a code-signed copy from a temp folder.
        if flag in line and not any(arg.startswith("--type=") for arg in line):
            folder = next((arg.split("=", 1)[1] for arg in line if arg.startswith("--user-data-dir=")), "")
            return (line[0], folder, proc.pid) if folder else None
    return None


def _profile_args(folder: str | Path) -> list[str]:
    """The arguments that put a launch on ``folder`` and on the profile it used last. Every launch of a
    managed window names its profile: one naming none makes a browser that holds several show its
    profile picker."""
    from flow_sdk.core.browser_profiles import last_used_profile  # noqa: PLC0415

    return [f"--user-data-dir={folder}", f"--profile-directory={last_used_profile(Path(folder))}"]


def _front_launch(exe: str, folder: str, url: str, os_name: OsName) -> list[str]:
    """The launch that makes the browser running on ``folder`` open a window, as a command line."""
    from flow_sdk.core.browser_profiles import os_argv  # noqa: PLC0415

    # macOS opens the app bundle, not the program inside it.
    app = next((parent for parent in Path(exe).parents if parent.suffix == ".app"), None) if os_name == "mac" else None
    return os_argv(str(app or exe), [*_profile_args(folder), *([url] if url else [])], os_name)


def _bring_to_front(port: int, url: str = "") -> None:
    """Put the window on ``port`` in front of the person: launch its browser again on the same profile
    folder (``_front_launch``). The browser hands that launch to the window already running on it,
    which opens a window and comes to the front — what a person gets double-clicking the app. macOS
    raises the running process itself, so there a window that already has a page is not launched
    again. Raises ``AgentBrowserError``."""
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
    if os_name != "mac" or url or not _pages(port):
        start_detached_process(_front_launch(exe, folder, url, os_name))
    if os_name == "mac":
        # macOS hands that launch to the running window without activating it: raise that very
        # process (never the app by name — the person's own Chrome may be the same app).
        start_detached_process(["osascript", "-l", "JavaScript", "-e",
                                f'ObjC.import("AppKit"); $.NSRunningApplication.runningApplicationWithProcessIdentifier({pid}).activateWithOptions(3)'])


def show_window(browser: Optional[str] = None, *, url: str = "", front: bool = True, tab: str = "") -> AgentBrowserStatus:
    """What a person's Open does: start the browser's window when it is not running, and (``front``) put
    it in front of them. With ``url``, the page already open on that site is shown — a second page on a
    site that allows one (WhatsApp Web) would end the first — and a page is opened only when none is.
    ``tab`` (an owner's ``BrowserTab`` target) is shown first when it is still open.
    A session's own start (:func:`ensure_running`) never steals focus."""
    current = ensure_running(browser)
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


def gone(browser: str, targets: set[str]) -> set[str]:
    """:func:`_missing`, for the browser's window."""
    return _missing(status(browser).port, targets) if targets else set()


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


def tabs(browser: str) -> list[dict[str, str]]:
    """The pages open in the browser's window now, ``{host, title}`` each; empty when it is not up."""
    port = status(browser).port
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


def status(browser: Optional[str] = None) -> AgentBrowserStatus:
    """What is running now. Never starts anything. Not up for a browser this computer does not have."""
    own = _own(browser)
    return status_of(own) if own is not None else AgentBrowserStatus()


def status_of(own: OwnBrowser) -> AgentBrowserStatus:
    """:func:`status`, for a caller that already found the browser."""
    state = _read_state(own)
    pid = state.get("pid") if isinstance(state.get("pid"), int) else None
    if own.port is not None:
        # A pinned port is the window whoever started it: a browser the person launched on it counts.
        up, port = cdp_up(own.port), own.port
        pid = pid if pid_is_alive(pid) else None
    else:
        ours = own.driver != browser_drivers.INTERNAL or state.get("mode") == "agent"
        port = state.get("port")
        up = bool(ours and pid and cdp_up(port))
        if up and not pid_is_alive(pid):
            # The browser relaunched itself (an update's restart) under a new pid, same port and
            # profile: still our window, so follow it. Anything else on the port is not ours: drop
            # the pid so the next call does not probe and scan again.
            found = _window_process(port)  # type: ignore[arg-type]
            _, folder, live = found or ("", "", None)
            up = bool(found) and Path(folder) == own.profile
            pid = live if up else None
            _write_state(own, {**state, "pid": pid})
    return AgentBrowserStatus(
        up=up,
        pid=pid if up else None,
        port=port if up else None,
        browser=Path(state.get("browser") or "").name if up else "",
    )


def open_urls() -> set[str]:
    """The addresses of the pages open in the agent browser now (no fragment); empty when it is not up."""
    port = status().port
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


def executable_for(own: OwnBrowser) -> Optional[str]:
    """The program the browser's window runs. None when it is not installed."""
    from flow_sdk.core.browser_profiles import app_binary  # noqa: PLC0415

    if own.driver == browser_drivers.INTERNAL and not browser_drivers.read_config(own.driver).get("app") and (found := find_browser()):
        return found
    return app_binary(own.app) if own.app else None


def ensure_running(browser: Optional[str] = None) -> AgentBrowserStatus:
    """Start the browser's window, or reuse the one running. Raises ``AgentBrowserError``."""
    own = _own(browser)
    if own is None:
        raise AgentBrowserError(f"UNKNOWN_BROWSER: {browser!r} is not one of Flowpad's own browsers on this computer")
    current = status_of(own)
    if current.up:
        return current
    # Every session's browser server is a process of its own: one of them starts the window, the others that
    # asked meanwhile find it up (a second browser on the same profile never answers).
    with locked(own.folder / "start.lock"):
        current = status_of(own)
        if current.up:
            return current
        started = _start(own)
    browser_drivers.changed()
    return started


def _start(own: OwnBrowser) -> AgentBrowserStatus:
    """A new window for the browser, up and recorded. One at a time: :func:`ensure_running` holds the lock."""
    exe = executable_for(own)
    if not exe:
        raise AgentBrowserError(f"NO_BROWSER: {own.app or 'a browser it can run'} is not installed")
    own.profile.mkdir(parents=True, exist_ok=True)
    port = own.port or free_port()
    # A browser already open on the profile takes this launch as "open a tab" and never answers on
    # the port: every ask would leave one more blank tab in it.
    if held := _launched_with(f"--user-data-dir={own.profile}"):
        raise AgentBrowserError(f"BROWSER_NOT_ANSWERING: the window open on this profile (pid {held[2]}) does not answer on 127.0.0.1:{port}; close it and ask again ({own.profile})")
    with open(own.folder / "browser.log", "w") as log:
        child = subprocess.Popen(
            [exe, f"--remote-debugging-port={port}", *_profile_args(own.profile),
             "--no-first-run", "--no-default-browser-check", WORK_UNSEEN, "about:blank"],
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
        raise AgentBrowserError(f"BROWSER_DID_NOT_START: the agent profile may be open elsewhere ({own.profile})")
    _write_state(own, {**_read_state(own), "mode": "agent", "browser": exe, "pid": child.pid, "port": port})
    return AgentBrowserStatus(up=True, pid=child.pid, port=port, browser=Path(exe).name)


def stop(browser: Optional[str] = None) -> bool:
    """Close the window THIS module started for the browser, and return once it is closed. False when there is
    none of ours: a browser the person launched on a pinned port is theirs to close. Raises
    ``AgentBrowserError`` for one that stays open (it is asking the person something)."""
    import psutil  # noqa: PLC0415

    own = _own(browser)
    if own is None:
        return False
    pid = _read_state(own).get("pid")
    if not isinstance(pid, int) or not pid_is_alive(pid):
        return False
    try:
        window = psutil.Process(pid)
        window.terminate()
        # A browser saves its profile on the way out: closed means the process ended.
        window.wait(timeout=10)
    except psutil.NoSuchProcess:
        pass
    except psutil.TimeoutExpired as exc:
        raise AgentBrowserError(f"BROWSER_STILL_OPEN: {own.id} did not close") from exc
    except psutil.Error:
        return False
    _write_state(own, {**_read_state(own), "pid": None})  # nothing of ours is left to ask on that port
    browser_drivers.changed()
    return True


def mcp_spec(browser: Optional[str] = None):
    """The browser's server for a session — its driver's manifest's ``mcp``, run by this interpreter."""
    own = _own(browser)
    return browser_drivers.mcp_spec_for(own.id) if own is not None else None


#: A file holding the run's own tab (``BrowserTab.target``; "" = no tab), named on the session's browser
#: server by its launch. Its process writes it (``AgenticProcess.use_tab``), so the tab can change mid-run.
TAB_FILE_ENV = "FLOWPAD_BROWSER_TAB_FILE"


#: Beside the tab in its file: the run only looks (``OneTab``'s ``quiet``).
QUIET = " quiet"


def current_tab() -> Optional[str]:
    """The run's tab now, ``QUIET`` after it when it is: None when the run was never given a tab (no file: it sees the
    whole browser, as before tabs had owners), "" when its tab was taken away."""
    path = os.environ.get(TAB_FILE_ENV, "")
    try:
        return Path(path).read_text().strip() if path else None
    except FileNotFoundError:
        return None
    except OSError:
        return ""


def _load_if_dead(port: int, target: str) -> None:
    """Load the tab's page again when it has none: it crashed, or Chrome unloaded it. Such a tab is still listed, but
    whoever attaches to it sees no page, on every run from then on."""
    from websockets.exceptions import WebSocketException  # noqa: PLC0415
    from websockets.sync.client import connect  # noqa: PLC0415

    try:
        with connect(f"ws://127.0.0.1:{port}/devtools/page/{target}", open_timeout=1, max_size=None) as ws:
            ws.send(json.dumps({"id": 1, "method": "Inspector.enable"}))
            dead = False
            while (msg := json.loads(ws.recv(timeout=1))).get("id") != 1:
                dead = dead or msg.get("method") == "Inspector.targetCrashed"
            if dead:
                ws.send(json.dumps({"id": 2, "method": "Page.reload"}))
                ws.send(json.dumps({"id": 3, "method": "Runtime.evaluate", "params": {"expression": "1"}}))
                while json.loads(ws.recv(timeout=5)).get("id") != 3:  # answered by the page itself: it is back
                    pass
    except (OSError, WebSocketException) as exc:
        raise AgentBrowserError(f"TAB_NOT_LOADED: the page of this run's tab did not come back ({exc})") from exc


def _endpoint(port: int, target: str = "") -> str:
    """Where Playwright MCP attaches: the whole browser, or — for a run that has its own tab — an
    endpoint that shows it only that tab (``one_tab_cdp``), so it never selects, and so never raises, another. ``target``
    is what ``current_tab`` says: a quiet tab that cannot be made so is refused, never used as it is."""
    if not target:
        return f"http://127.0.0.1:{port}"
    from flow_sdk.core.one_tab_cdp import OneTab  # noqa: PLC0415

    quiet, target = target.endswith(QUIET), target.removesuffix(QUIET)
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=2) as resp:  # noqa: S310 -- our own port
            upstream = json.loads(resp.read())["webSocketDebuggerUrl"]
    except (OSError, ValueError, KeyError):  # no browser on the port (the tools probe): nothing to show
        return f"http://127.0.0.1:{port}"
    _load_if_dead(port, target)
    served = OneTab(upstream, target, quiet=quiet).start()
    if not served:
        raise AgentBrowserError("TAB_NOT_READY: this run's tab could not be got ready")
    return f"ws://127.0.0.1:{served}/"


@functools.cache
def _playwright_command() -> list[str]:
    """Playwright MCP itself, which npx fetches and finds. Started through npx it has npm above it for as long as it
    runs: 116 MB."""
    npx = shutil.which("npx")
    if not npx:
        raise AgentBrowserError("NEEDS_SETUP: npx (Node.js) is not installed")
    if sys.platform != "win32":
        find = [npx, "-y", "-p", PLAYWRIGHT_MCP, "-c", "command -v playwright-mcp"]
        found = subprocess.run(find, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True).stdout.strip()
        if os.path.isabs(found):
            return [found]
    return [npx, "-y", PLAYWRIGHT_MCP]


def _spawn_playwright(port: int, target: str = "") -> subprocess.Popen:
    return subprocess.Popen(
        [*_playwright_command(), "--cdp-endpoint", _endpoint(port, target)],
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
    cache = own_browsers.base_dir() / "tools.json"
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


def _start_playwright(init: dict, out, browser: Optional[str] = None, target: str = "") -> subprocess.Popen:
    """The window (started or reused), then Playwright MCP on it (on ``target`` alone when given), its replies piped to ``out``."""
    child = _spawn_playwright(ensure_running(browser).port, target)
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


def _refusal(browser: Optional[str], tab: str) -> str:
    """Why a run whose tab is ``tab`` cannot use the browser now; "" when it can. A tab lives in a running
    window: with none, starting one here could not bring it back."""
    if not tab:
        return NO_TAB
    port = status(browser).port
    return TAB_GONE if not port or _missing(port, {tab.removesuffix(QUIET)}) else ""


def serve(inp, out, browser: Optional[str] = None) -> None:
    """The lazy proxy: no window and no Playwright until the first ``tools/call``."""
    server = mcp_spec(browser)
    server_name = server.name if server is not None else "browser"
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
            refused = _refusal(browser, tab)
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
                child = _start_playwright(init, out, browser, on_tab)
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


def _browser_arg(argv: list[str]) -> Optional[str]:
    """``mcp [--browser ID]`` — None, the internal browser, when none is named. ``--driver NAME`` is how a session
    launched before browsers were named by id asks for the one its driver comes with."""
    if "--driver" in argv[:-1]:
        own = own_browsers.main_browser(argv[argv.index("--driver") + 1])
        return own.id if own is not None else ""
    return argv[argv.index("--browser") + 1] if "--browser" in argv[:-1] else None


if __name__ == "__main__":
    serve(sys.stdin, sys.stdout, _browser_arg(sys.argv[1:]))

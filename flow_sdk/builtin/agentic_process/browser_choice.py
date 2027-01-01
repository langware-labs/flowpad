"""Which browser a session uses — one rule, read at every launch.

A choice is a browser's id (``<app>:<profile>``), nothing else. Most specific first:

============  ================================================================================
``user``      the person ordered it for this session (``flow browser select``)
``launch``    the launch context named it: a message channel read through a page names its own
``tab``       the session was given a tab there before anything else named one (``use_tab``)
``selected``  the ONE browser selected on this computer (the footer menu, ``flow browser use``)
``none``      no browser: the session gets no browser tools, and is told why (``reason``; nothing for ``control_off``)
============  ================================================================================

Browser control (:func:`browser_control`, the footer menu's switch) is this computer's on/off for
the ``selected`` row: off, a session nobody gave a browser gets none and is told nothing about
browsers (``reason: control_off``). A browser the session was given by name still stands.

The first three are the session's own (``context_data["browser"]`` with ``browser_source``); the
first launch pins what it decided there (:func:`keep_choice`), so a later change of the selected
browser never moves a running session to another one.

Nothing falls back to another browser. A browser that is gone from this machine, is not set up,
or that the session's worker cannot use gives ``none`` — never Flowpad's internal browser, which
runs only when a person or a launch names it by its id.
"""

from __future__ import annotations

import asyncio
import functools
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional, Sequence

from flow_sdk.core import browser_drivers, own_browsers
from flow_sdk.schema.data_spec.browser_driver_spec import BrowserAttach, BrowserSpec, browser_id_of
from flow_sdk.schema.data_spec.spec import DataSpec

if TYPE_CHECKING:
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess

#: The browser selected on this computer: one browser id, for every project.
PREF_SELECTED = "preferences.browser.selected"
#: Browser control on this computer: off, the selected browser is given to no session. Unset = on.
PREF_CONTROL = "preferences.browser.control"
#: Read only — what was kept per project before there was one selected browser.
_PREF_OLD_PICKS = "preferences.browser.pick"

#: The sources that name a browser on purpose: only they may name one no list shows.
_NAMED = ("user", "launch", "tab")
#: A session's choice that is no browser at all: the person removed it from the session.
NO_BROWSER = "none"


class BrowserLaunch(DataSpec):
    """The session's browser for one launch, decided at the agentic-process level. Each worker
    renders it with its own CLI switches (``AgentOptions.EXTENSION_FLAG`` / ``STRICT_MCP_FLAG``)."""

    #: The browser's id; "" when the session has none.
    browser: str = ""
    #: What the person calls it.
    name: str = ""
    #: The driver that reaches it; "" with no browser.
    kind: str = ""
    #: Who decided: ``user`` | ``launch`` | ``tab`` | ``selected`` | ``none``.
    source: str = "none"
    #: The session's worker, by vendor key — a driver reaches each worker its own way.
    worker: str = ""
    #: With no browser, the one that was asked for; "" when none was.
    asked: str = ""
    #: With no browser, why: ``nothing_selected`` | ``not_on_this_computer`` | ``setup_required``
    #: | ``worker_cannot_use`` | ``control_off`` | ``removed`` (:data:`NO_BROWSER`).
    reason: str = ""

    @property
    def attach(self) -> Optional[BrowserAttach]:
        return browser_drivers.attach_for(self.kind, self.worker) if self.kind else None

    @property
    def extension(self) -> bool:
        """The worker's own browser switch carries this launch."""
        return self.attach is BrowserAttach.HARNESS_EXTENSION

    def mcp_spec(self):
        """The MCP server this launch adds to the session, or None when it rides the worker's switch."""
        return browser_drivers.mcp_spec_for(self.browser) if self.attach is BrowserAttach.MCP_SERVER else None


#: Browser tools a session may carry that are no driver of ours, by tool-name prefix.
_OTHER_TOOLS = {
    "mcp__playwright__": "playwright",
    "mcp__debugMcp__": "playwright",
    "mcp__chrome-devtools__": "playwright",
}


def _family(tool_name: str) -> Optional[str]:
    """Which browser a tool call drove: a driver's name, ``playwright`` for another one, else None."""
    return browser_drivers.family_of(tool_name) or next((f for p, f in _OTHER_TOOLS.items() if tool_name.startswith(p)), None)


def decide(
    *, session: object = "", session_source: str = "", selected: object = "", worker: str = "",
    has_switch: bool = False, browsers: Sequence[BrowserSpec] = (), control: bool = True,
) -> BrowserLaunch:
    """The pure rule — see the module docstring. ``session`` / ``session_source``: the session's
    own browser and who named it; ``selected``: this computer's; ``worker``: the session's vendor
    key; ``has_switch``: that worker has a browser switch of its own; ``browsers``: this machine's
    browsers, the unlisted ones too; ``control``: browser control is on (off, only a browser the
    session was given by name stands)."""
    if session == NO_BROWSER:
        return BrowserLaunch(worker=worker, reason="removed")
    mine, chosen = browser_id_of(session), browser_id_of(selected)
    if not control and not (mine and session_source in _NAMED):
        return BrowserLaunch(worker=worker, reason="control_off")
    # A session's browser with no source was pinned before sources were kept: it stands as the
    # selected one would, so it cannot name a browser no list shows.
    if mine and (session_source in _NAMED or browser_drivers.listed(mine)):
        asked, source = mine, session_source or "selected"
    elif chosen and browser_drivers.listed(chosen):
        asked, source = chosen, "selected"
    else:
        return BrowserLaunch(worker=worker, reason="nothing_selected")
    row = next((b for b in browsers if b.id == asked), None)
    if row is None:
        return BrowserLaunch(worker=worker, asked=asked, reason="not_on_this_computer")
    if not row.pickable:
        return BrowserLaunch(worker=worker, asked=asked, name=row.name, reason="setup_required")
    if not browser_drivers.supports(row.driver, worker, has_switch=has_switch):
        return BrowserLaunch(worker=worker, asked=asked, name=row.name, reason="worker_cannot_use")
    return BrowserLaunch(browser=row.id, name=row.name, kind=row.driver, source=source, worker=worker)


def selected_browser() -> str:
    """The browser selected on this computer; "" when none is, or when what is saved names no
    browser a list shows. Never set here, it reads what was kept per project before: the one
    browser every project picked, else none."""
    from flow_sdk.preferences import read_instance_prefs  # noqa: PLC0415

    saved = read_instance_prefs({PREF_SELECTED: None, _PREF_OLD_PICKS: None})
    now = saved[PREF_SELECTED]
    if now is None:
        old = saved[_PREF_OLD_PICKS]
        picked = {browser_id_of(value) for value in old.values()} if isinstance(old, dict) else set()
        now = picked.pop() if len(picked) == 1 else ""
    browser = browser_id_of(now)
    return browser if browser and browser_drivers.listed(browser) else ""


def browser_control() -> bool:
    """Browser control is on for this computer (never set = on)."""
    from flow_sdk.preferences import read_instance_pref  # noqa: PLC0415

    return read_instance_pref(PREF_CONTROL, True) is not False


def set_browser_control(on: bool) -> bool:
    """Turn browser control on or off on this computer. Sessions that already launched keep theirs."""
    browser_drivers.save({PREF_CONTROL: bool(on)})
    return bool(on)


def set_selected_browser(name: object) -> str:
    """Select ``name`` on this computer; "" selects none. Selecting a browser ends a failure
    reported on it. ``ValueError`` for what cannot be selected."""
    browser = known_browser(name)
    ended = browser_drivers.kept_about(browser, {browser_drivers.PREF_ERRORS: None}) if browser else {}
    browser_drivers.save({PREF_SELECTED: browser, **ended})
    return browser


def select_if_none(name: object) -> str:
    """The browser selected on this computer; with none, ``name`` becomes it ("" when it cannot be selected)."""
    try:
        return selected_browser() or set_selected_browser(name)
    except ValueError:
        return ""


def known_browser(name: object, *, unlisted: bool = False) -> str:
    """``name`` as a choice holds it — a browser's id — or "" for none. ``unlisted``: a browser
    no list shows may be named, or none at all (:data:`NO_BROWSER`): a person's order for one session.
    ``ValueError`` otherwise."""
    value = str(name or "").strip()
    if not value or (unlisted and value == NO_BROWSER):
        return value
    browser = browser_id_of(value)
    if not browser or not browser_drivers.driver_of(browser):
        raise ValueError(f"browser {value!r} is not a browser (`flow browser list`)")
    if browser_drivers.owned_by_flowpad(browser) and own_browsers.find(browser) is None:
        raise ValueError(f"browser {browser!r} is not on this computer (`flow browser list`)")
    if not unlisted and not browser_drivers.listed(browser):
        raise ValueError(f"browser {browser!r} cannot be selected: it is used only when a session is given it")
    if browser_drivers.needs_name(browser):
        raise ValueError(f"browser {browser!r} is not set up yet: the user sets it up in the footer's browser menu")
    return browser


def own_browser(process: "AgenticProcess") -> str:
    """The choice kept on ``process`` (:func:`keep_choice`): a browser's id or :data:`NO_BROWSER`; "" when it has none
    of its own yet."""
    kept = (process.context_data or {}).get("browser")
    return NO_BROWSER if kept == NO_BROWSER else browser_id_of(kept)


def keep_choice(process: "AgenticProcess", browser: str, source: str = "") -> bool:
    """Make ``browser`` the session's own (``context_data["browser"]``, named by ``source``), which
    later launches read first; "" gives the choice back to the selected browser. True when it
    changed. The caller saves."""
    data = dict(process.context_data or {})
    was = (data.get("browser") or "", data.get("browser_source") or "")
    if was == (browser, source if browser else ""):
        return False
    for key, value in (("browser", browser), ("browser_source", source if browser else "")):
        if value:
            data[key] = value
        else:
            data.pop(key, None)
    # What the session proved about its last browser says nothing about this one.
    data.pop("browser_verified", None)
    process.context_data = data
    return True


def mark_launched(process: "AgenticProcess") -> None:
    """A worker starts now, on the session's choice as it is: what :func:`unapplied` compares with."""
    process.context_data = {**(process.context_data or {}), "browser_launched": own_browser(process)}


def unapplied(process: "AgenticProcess") -> Optional[str]:
    """The session's choice when its worker started on another one (its browser tools are fixed at launch, so a
    restart applies it); None when they agree, or when the worker's is not known."""
    now = own_browser(process)
    return None if (process.context_data or {}).get("browser_launched", now) == now else now


@functools.lru_cache(maxsize=None)
def _options_class(driver_cls: type) -> type:
    method = driver_cls.cli_options
    hint = method.__annotations__["return"]  # a name under ``from __future__ import annotations``
    return getattr(sys.modules[method.__module__], hint) if isinstance(hint, str) else hint


def worker_options(worker_type: str | None) -> type:
    """The options CLASS a worker type launches with — where its browser switches are declared
    (class constants), read off its driver's ``cli_options`` return type: nothing is built."""
    from flow_sdk.builtin.agentic_process.cli_drivers import get_driver  # noqa: PLC0415

    return _options_class(type(get_driver(worker_type)))


def has_switch(worker_type: object) -> bool:
    """The worker has a browser switch of its own (Claude: ``--chrome``) — what a
    ``harness_extension`` driver rides."""
    return worker_options(worker_type).EXTENSION_FLAG is not None  # type: ignore[arg-type]


def worker_key(worker_type: object) -> str:
    """A worker type as the vendor key a browser driver's ``workers`` names; "" when unknown."""
    from flow_sdk.flowpad_types.vendors import vendor_or_none  # noqa: PLC0415

    vendor = vendor_or_none(worker_type)
    return vendor.key if vendor is not None else ""


@functools.lru_cache(maxsize=1)
def extension_id() -> str:
    """The browser extension a worker of ours rides (Claude in Chrome), "" when none has one:
    which real profiles hold it is what makes them browsers a session can be given."""
    from flow_sdk.flowpad_types.vendors import VENDORS  # noqa: PLC0415

    return next((found for vendor in VENDORS if (found := worker_options(vendor.worker_type).EXTENSION_ID)), "")


def machine_scan():
    """The real browser profiles on this machine and which hold the extension (``ExtensionScan``);
    None when no worker rides one. A caller that lists twice reads the disk once."""
    if not (wanted := extension_id()):
        return None
    from flow_sdk.core.browser_profiles import scan_extension  # noqa: PLC0415

    return scan_extension(wanted)


def machine_view(
    *, unlisted: bool = False, proven: tuple[str, str] = ("", ""), scan: Any = None, windows: Optional[dict[str, str]] = None,
) -> list[BrowserSpec]:
    """This machine's browsers, one per profile — the same for every worker. Reads files and
    probes ports; starts nothing. ``unlisted``, ``proven`` and ``windows``: :func:`browser_drivers.list_browsers`;
    ``scan``: :func:`machine_scan` when the caller already ran it."""
    return browser_drivers.list_browsers(scan=scan if scan is not None else machine_scan(), unlisted=unlisted, proven=proven, windows=windows)


def choices_for(worker_type: object, browsers: Sequence[BrowserSpec]) -> list[str]:
    """Those of ``browsers`` a person can move a session of ``worker_type`` to: listed, set up, not hidden, and within
    its worker's reach."""
    worker, switch = worker_key(worker_type), has_switch(worker_type)
    return [b.id for b in browsers if b.pickable and not b.hidden and browser_drivers.listed(b.id)
            and browser_drivers.supports(b.driver, worker, has_switch=switch)]


def launch_for(
    worker_type: object, context_data: Optional[dict] = None, *,
    browsers: Optional[Sequence[BrowserSpec]] = None, selected: Optional[str] = None,
    control: Optional[bool] = None,
) -> BrowserLaunch:
    """:func:`decide` on this machine as it is now, for a session of ``worker_type`` with
    ``context_data``. Reads files, unless the caller already has ``browsers`` (the unlisted ones
    too) and ``selected``."""
    data = context_data or {}
    session = data.get("browser")
    chosen = selected_browser() if selected is None else selected
    on = browser_control() if control is None else control
    if browsers is None:
        # With no browser asked for (removed, or the selected one switched off) there is nothing to look up on this machine.
        looks = session != NO_BROWSER and (browser_id_of(session) or (chosen and on))
        browsers = machine_view(unlisted=True) if looks else ()
    return decide(
        session=session, session_source=str(data.get("browser_source") or ""), selected=chosen,
        worker=worker_key(worker_type), has_switch=has_switch(worker_type), browsers=browsers,
        control=on,
    )


async def resolve_for(process: "AgenticProcess", *, control: Optional[bool] = None) -> BrowserLaunch:
    """The browser ``process`` launches with. ``control=True``: as if browser control were on — where an order
    that names no browser (a new tab for this session) opens."""
    return await asyncio.to_thread(launch_for, process.worker_type, process.context_data, control=control)


def record_check(process: "AgenticProcess", launch: BrowserLaunch, found: Optional[str], at: str) -> bool:
    """The session looked at which browser its tab is in (``found``; None for one never set up
    here). In its own browser, that is its proof (:func:`proof` reads it); in any other, the
    mismatch is reported on the browser's row. True when in its own. The caller saves."""
    match = bool(launch.browser) and found == launch.browser
    data = dict(process.context_data or {})
    if match:
        data["browser_verified"] = {"browser": launch.browser, "at": at}
    else:
        data.pop("browser_verified", None)
    process.context_data = data
    if match:
        # Proven now: a failure reported before is over, whatever second it was reported in.
        browser_drivers.report_error(launch.browser, "")
    elif launch.browser:
        where = f"{browser_drivers.name_of(found) or found} ({found})" if found else "a browser that was never set up here"
        browser_drivers.report_error(launch.browser, f"WRONG_PROFILE: the session's tab is in {where}", checked=True)
    return match


def proof(process: "AgenticProcess", launch: BrowserLaunch, last_use: Optional[dict]) -> tuple[str, str]:
    """``(browser, at)``: the session proved it is in its browser, and when; two empty strings
    when it has not. A browser of the person's own is proven only by the session's check of which
    profile it is in (``browser_verified``); a window of Flowpad's also by a call that worked."""
    if not launch.browser:
        return "", ""
    checked = (process.context_data or {}).get("browser_verified") or {}
    at = str(checked.get("at") or "") if checked.get("browser") == launch.browser else ""
    spec = browser_drivers.get(launch.kind)
    if spec is not None and spec.managed and last_use and last_use.get("family") == launch.kind and not last_use.get("failed"):
        at = max(at, str(last_use.get("at") or ""))
    return (launch.browser, at) if at else ("", "")


def extension_hint() -> dict:
    """What Claude Code last recorded about the extension (the workers' ``.claude.json``). A hint:
    the live answer is only known inside a session, on its next browser call."""
    from flow_sdk.fs_store.operations.claude_settings import claude_json_path  # noqa: PLC0415

    try:
        data = json.loads(claude_json_path().read_text())
    except (OSError, ValueError):
        return {"installed": False, "device": ""}
    return {
        "installed": bool(data.get("cachedChromeExtensionInstalled")),
        "device": str((data.get("chromeExtension") or {}).get("pairedDeviceName") or ""),
    }


def _use(family: str, tool: str, args: object, at: object, failed: bool) -> dict:
    url = args.get("url", "") if isinstance(args, dict) else ""
    return {"family": family, "tool": tool, "url": url or "", "at": at, "failed": failed}


def _iso(at: object) -> object:
    """A record's clock as ISO text: epoch milliseconds (OpenCode) become what the others write."""
    return datetime.fromtimestamp(at / 1000, tz=timezone.utc).isoformat() if isinstance(at, (int, float)) else at


def last_browser_use(transcript: Optional[Path], tail_bytes: int = 400_000, *, unnamed: str = "") -> Optional[dict]:
    """The session's last browser tool call: ``{family, tool, url, at, failed}``. Reads the
    transcript's tail only — a session's last call is near its end.

    ``unnamed``: the session's own browser driver, credited for a ``browser_*`` call a worker
    records with no server name (Deep Agents)."""
    if transcript is None or not transcript.exists():
        return None
    with transcript.open("rb") as fh:
        fh.seek(max(0, transcript.stat().st_size - tail_bytes))
        lines = fh.read().decode("utf-8", "replace").splitlines()
    pending: dict[str, dict] = {}
    last: Optional[dict] = None
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        item = row.get("item")
        if isinstance(item, dict) and item.get("type") == "mcp_tool_call":
            # A finished call with server and tool apart (the Codex stream).
            family = _family(f"mcp__{item.get('server')}__")
            if family:
                failed = bool(item.get("error")) or item.get("status") == "failed"
                last = _use(family, str(item.get("tool") or ""), item.get("arguments"), row.get("timestamp"), failed)
            continue
        part = row.get("part")
        if row.get("type") == "tool_use" and isinstance(part, dict) and part.get("type") == "tool":
            # OpenCode: one finished call, the tool named ``<server>_<tool>``.
            family, state = _family(str(part.get("tool") or "")), part.get("state") or {}
            if family:
                last = _use(family, str(part["tool"]), state.get("input"), _iso(row.get("timestamp")), state.get("status") == "error")
            continue
        if row.get("type") in ("tool_call", "tool_result") and "tool_call_id" in row:
            # Deep Agents: a call names the bare tool, its result carries the outcome.
            name, call_id = str(row.get("name") or ""), row["tool_call_id"]
            if row["type"] == "tool_call":
                family = _family(name) or (unnamed if name.startswith("browser_") else None)
                if family:
                    last = _use(family, name, row.get("input"), row.get("timestamp"), False)
                    pending[call_id] = last
            elif call_id in pending:
                pending.pop(call_id)["failed"] = bool(row.get("is_error"))
            continue
        data = row.get("data")
        if isinstance(data, dict) and row.get("type") in ("tool.execution_start", "tool.execution_complete"):
            # Copilot: a start names the server and tool, its complete carries the outcome.
            call_id = data.get("toolCallId", "")
            if row["type"] == "tool.execution_start":
                family = _family(f"mcp__{data.get('mcpServerName')}__")
                if family:
                    last = _use(family, str(data.get("mcpToolName") or ""), data.get("arguments"), row.get("timestamp"), False)
                    pending[call_id] = last
            elif call_id in pending:
                pending.pop(call_id)["failed"] = not data.get("success", True)
            continue
        content = (row.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else ():
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                name = str(block.get("name") or "")
                family = _family(name)
                if family:
                    last = _use(family, name.rsplit("__", 1)[-1], block.get("input"), row.get("timestamp"), False)
                    pending[block.get("id", "")] = last
            elif block.get("type") == "tool_result" and block.get("tool_use_id") in pending:
                pending.pop(block["tool_use_id"])["failed"] = bool(block.get("is_error"))
    if last is not None and not last["at"]:
        # A record with no clock: the transcript's own write time stands in.
        last["at"] = datetime.fromtimestamp(transcript.stat().st_mtime, tz=timezone.utc).isoformat()
    return last

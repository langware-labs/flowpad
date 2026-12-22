"""Browser drivers — the ways a session can drive a browser (``agentic-assets/browser_driver/<name>/``).

Self-contained in its asset folder: ``browser_driver.json`` (the :class:`BrowserDriverSpec`) and
``instructions.md``. Shipped folders only: a project chooses a driver, it never supplies one.
Nothing here knows a driver by name; it reads the folder and asks.

    spec = get("chrome_debug")
    supports("extension", "codex")               # False: the manifest names claude only
    attach_for("chrome_debug", "codex")          # BrowserAttach.MCP_SERVER
    mcp_spec_for("chrome_debug")                 # the server a session gets, config filled in
    text = instructions_for("extension")         # what a session using it is told
    driver_of("chrome:Profile 2")                # the driver that reaches that browser

A browser is named by its id alone (``<app>:<profile>``). Which one a session gets is
``browser_choice``; nothing here falls back to another browser.

A driver's CONFIG (browser app, profile, port) is this machine's: the manifest's ``defaults``
under what a person saved in the instance's preferences (:func:`read_config`).
"""
from __future__ import annotations

import json
import logging
import os
import re
import stat
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping, Optional

from flow_sdk.schema.data_spec.browser_driver_spec import (
    ANY_WORKER,
    BrowserAttach,
    BrowserDriverSpec,
    BrowserProbe,
    BrowserSpec,
    BrowserState,
    BrowserWorkerCheckSpec,
    WorkerSetupSpec,
    browser_id_of,
    parse_browser_id,
)
from flow_sdk.utils.templates import fill

logger = logging.getLogger(__name__)

SHIPPED_ROOT = Path(__file__).resolve().parents[1] / "system_projects" / "flowpad_assistant" / "agentic-assets" / "browser_driver"
#: Flowpad's internal browser: the managed driver whose window keeps the instance's shared
#: ``browser/`` folder (``agent_browser``). Never a fallback: it runs only when it is named.
INTERNAL = "agent"
#: A driver's saved config per machine: ``{<driver>: {<field>: <value>}}`` in the instance's preferences.
PREF_CONFIG = "preferences.browser.config"
#: What a person renamed a browser to, per machine: ``{<browser id>: <name>}``.
PREF_NAMES = "preferences.browser.names"
#: What a session reported about a failing browser, per machine: ``{<browser id>: {message, at}}``.
PREF_ERRORS = "preferences.browser.errors"
#: The browsers a person hid from the list, per machine: ``{<browser id>: true}``. Nothing is uninstalled.
PREF_HIDDEN = "preferences.browser.hidden"
#: When setup's round trip proved a browser, per machine: ``{<browser id>: <ISO time>}``.
PREF_VERIFIED = "preferences.browser.verified"
#: Setup's last round trip per worker: ``{browser: {worker type: {ok, at, error}}}``.
PREF_CHECKS = "preferences.browser.checks"
_BROWSER_PREFS = (PREF_NAMES, PREF_ERRORS, PREF_HIDDEN, PREF_VERIFIED, PREF_CHECKS)
#: A profile is a folder name of Flowpad's own — never a path, never a real user profile.
_PROFILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}")


class BrowserConfigError(ValueError):
    """A config value the driver cannot take; the message names the field."""


@lru_cache(maxsize=1)
def _registry() -> dict[str, BrowserDriverSpec]:
    found: dict[str, BrowserDriverSpec] = {}
    if not SHIPPED_ROOT.is_dir():
        return found
    for folder in sorted(p for p in SHIPPED_ROOT.iterdir() if (p / BrowserDriverSpec.main_file).is_file()):
        try:
            spec = BrowserDriverSpec.model_validate(json.loads((folder / BrowserDriverSpec.main_file).read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            logger.warning("[browser] browser driver %s did not load: %s", folder.name, exc)
            continue
        if spec.name != folder.name:
            logger.warning("[browser] %s names %r; the folder is %r", folder, spec.name, folder.name)
            continue
        found[spec.name] = spec
    return found


def list_drivers() -> list[BrowserDriverSpec]:
    """Every shipped driver, by name."""
    return sorted(_registry().values(), key=lambda spec: spec.name)


def get(name: str) -> BrowserDriverSpec | None:
    return _registry().get(name or "")


def driver_of(browser: object) -> str:
    """The driver that reaches the browser a stored value names (``<app>:<profile>``, or the old
    kind form); "" when it names no browser — a driver's name names none."""
    _, profile = parse_browser_id(browser)
    if not profile:
        return ""
    # A profile of Flowpad's own is named after its driver; any other is a real profile.
    own = next((spec.name for spec in list_drivers() if spec.managed and profile.startswith(f"{spec.name}-")), "")
    return own or next((spec.name for spec in list_drivers() if not spec.managed), "")


def listed(browser: object) -> bool:
    """The browser is in this machine's list and can be selected (its driver says so). One that
    is not is used only when a person or a launch names it."""
    spec = get(driver_of(browser))
    return spec is not None and spec.listed


def open_browser(browser: str, url: str = "", front: bool = True, tab: str = "") -> None:
    """Bring a browser's window up for the person: a profile of Flowpad's own (started when it is
    not running; ``front=False`` starts it without taking focus), or the real profile's — on ``url`` when
    given; ``tab`` (a ``BrowserTab`` target) is the tab to show. Raises ``AgentBrowserError`` / ``BrowserProfileError``."""
    from flow_sdk.core import agent_browser  # noqa: PLC0415 — it imports this module
    from flow_sdk.core.browser_profiles import BrowserProfileError, open_profile  # noqa: PLC0415

    app, profile = parse_browser_id(browser)
    spec = get(driver_of(browser))
    if spec is None or not app:
        raise BrowserProfileError("UNKNOWN_BROWSER", f"{browser!r} is not a browser")
    if spec.managed:
        agent_browser.show_window(driver=spec.name, url=url, front=front, tab=tab)
    else:
        open_profile(app, profile, url)


#: What a program that opens a page is told (:func:`opener_env`): the browser to open it in.
OPEN_IN = "FLOWPAD_OPEN_BROWSER"


def opener_env(browser: str, variable: str) -> dict[str, str]:
    """What a command line is run with so the page it opens lands in ``browser``: ``variable``
    (the one the tool reads for its browser program, ``BROWSER``) names a small launcher in the
    instance's folder, called with the page's URL; it runs this module, which opens the URL
    through :func:`open_browser`."""
    from flow_sdk.core.compute.exec import flow_env  # noqa: PLC0415
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    windows = sys.platform == "win32"
    path = get_instance_settings().instance_dir / "bin" / ("open-in-browser.cmd" if windows else "open-in-browser")
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'@"%FLOWPAD_PYTHON%" -m {__name__} %1\r\n' if windows else f'#!/bin/sh\nexec "$FLOWPAD_PYTHON" -m {__name__} "$1"\n',
                        encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return {**flow_env(), variable: str(path), OPEN_IN: browser}


#: The browser setup page (``server/routes/browser_profiles.py``); ``/whoami`` under it reads its mark.
SETUP_PATH = "/api/v1/browser-setup"


def setup_url(browser: str, project: str, *, in_flowpad: bool = False) -> str:
    """The setup page of ``browser`` on this instance. It names the browser through ``project`` (the
    SDK's rename is a project action), prefilled with its current name, and carries the page state
    key its save presents. In a browser window it is entered through the local gate, so a browser
    that never opened Flowpad reaches it; ``in_flowpad`` (a Flowpad tab, a cross-site frame the
    gate's cookie never reaches) needs the key alone."""
    from urllib.parse import urlencode  # noqa: PLC0415

    from flow_sdk.cli.auth.cloud_urls import _desktop_base_url, wrap_url_auth_gate  # noqa: PLC0415
    from flow_sdk.schema.data_spec.page_state_spec import PageState  # noqa: PLC0415
    from flow_sdk.server import page_state  # noqa: PLC0415

    key = page_state.mint(PageState(title=browser))
    query = {"browser": browser, "project": project, "name": name_of(browser), page_state.QUERY: key}
    page = f"{_desktop_base_url()}{SETUP_PATH}?{urlencode(query)}"
    return page if in_flowpad else wrap_url_auth_gate(page)


def name_of(browser: str) -> str:
    """The name the person gave ``browser`` on this machine, "" when none — one preferences read."""
    return str(_browser_prefs()[0].get(browser_id_of(browser), "") or "")


# ── workers ────────────────────────────────────────────────────────────────


def worker_setup(name: str, worker: str) -> Optional[WorkerSetupSpec]:
    """The driver's entry for ``worker`` (a vendor key): its own, else the ``*`` one, else None."""
    spec = get(name)
    if spec is None:
        return None
    return spec.workers.get(worker or "") or spec.workers.get(ANY_WORKER)


def attach_for(name: str, worker: str) -> Optional[BrowserAttach]:
    setup = worker_setup(name, worker)
    return setup.attach if setup is not None else None


def supports(name: str, worker: str, *, has_switch: bool = False) -> bool:
    """Whether a session of ``worker`` can use the driver. ``has_switch``: the worker has a browser
    switch of its own — what a ``harness_extension`` driver rides."""
    attach = attach_for(name, worker)
    if attach is None:
        return False
    if attach is BrowserAttach.HARNESS_EXTENSION:
        return has_switch
    return get(name).mcp is not None  # type: ignore[union-attr]


# ── config ─────────────────────────────────────────────────────────────────


def _saved() -> dict:
    from flow_sdk.preferences import read_instance_pref  # noqa: PLC0415

    saved = read_instance_pref(PREF_CONFIG, None)
    return dict(saved) if isinstance(saved, dict) else {}


def read_config(name: str) -> dict[str, str]:
    """The driver's config on this machine: its ``defaults`` under what a person saved."""
    spec = get(name)
    if spec is None:
        return {}
    own = _saved().get(name)
    saved = {k: str(v) for k, v in own.items() if k in spec.defaults} if isinstance(own, dict) else {}
    return {**spec.defaults, **saved}


def check_config(name: str, values: Mapping[str, Any]) -> dict[str, str]:
    """``values`` as the driver takes them. Raises :class:`BrowserConfigError` naming the field."""
    spec = get(name)
    if spec is None:
        raise BrowserConfigError(f"no browser driver named {name!r}")
    editable = {field.name for field in spec.config_fields}
    clean: dict[str, str] = {}
    for key, raw in values.items():
        value = str(raw if raw is not None else "").strip()
        if key not in editable:
            raise BrowserConfigError(f"{key}: {spec.title or name} has no such setting")
        if key == "app" and value and value not in spec.apps:
            raise BrowserConfigError(f"app: must be one of {', '.join(spec.apps)}")
        if key == "profile" and not _PROFILE.fullmatch(value):
            raise BrowserConfigError("profile: a short name of letters, digits, - and _ (a profile of Flowpad's own)")
        if key == "port" and value and not (value.isdigit() and 1024 <= int(value) <= 65535):
            raise BrowserConfigError("port: a number from 1024 to 65535")
        clean[key] = value
    return clean


def write_config(name: str, values: Mapping[str, Any]) -> dict[str, str]:
    """Save ``values`` over the driver's config on this machine; answers the config as it is now."""
    from flow_sdk.preferences import write_instance_pref  # noqa: PLC0415

    clean = check_config(name, values)
    saved = _saved()
    saved[name] = {**(saved.get(name) if isinstance(saved.get(name), dict) else {}), **clean}
    write_instance_pref(PREF_CONFIG, saved)
    return read_config(name)


# ── what a session gets ────────────────────────────────────────────────────


def mcp_spec_for(name: str):
    """The driver's MCP server for a session (``McpSpec``), its templates filled; None when it brings none."""
    from flow_sdk.schema.data_spec.mcp_spec import McpSpec  # noqa: PLC0415

    spec = get(name)
    if spec is None or spec.mcp is None:
        return None
    values = {**read_config(name), "python": sys.executable, "driver": name}
    return McpSpec(name=spec.mcp.name, command=fill(spec.mcp.command, values), args=[fill(arg, values) for arg in spec.mcp.args])


def instructions_for(name: str) -> str:
    """The driver's own instructions for a session using it (its folder's ``instructions.md``); "" when none."""
    if get(name) is None:
        return ""
    try:
        return (SHIPPED_ROOT / name / "instructions.md").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _spellings(prefix: str) -> tuple[str, ...]:
    """A tool prefix as each worker writes it: ``mcp__<server>__`` and OpenCode's ``<server>_``."""
    server = re.fullmatch(r"mcp__(.+)__", prefix)
    return (prefix, f"{server.group(1)}_") if server else (prefix,)


def family_of(tool_name: str) -> str | None:
    """The driver whose tools ``tool_name`` belongs to (by its ``tool_prefixes``), or None."""
    return next(
        (spec.name for spec in list_drivers() for prefix in spec.tool_prefixes if tool_name.startswith(_spellings(prefix))),
        None,
    )


# ── state ──────────────────────────────────────────────────────────────────


def window_state(name: str) -> str:
    """A managed driver's window, whoever asks: ``running``, ``ready`` (it can start) or
    ``not_installed``. One port probe; starts nothing."""
    from flow_sdk.core import agent_browser  # noqa: PLC0415

    if agent_browser.status(driver=name).up:
        return "running"
    return "ready" if agent_browser.executable_for(name) else "not_installed"


def worker_state(name: str, worker: str, *, has_switch: bool = False, installed: bool = True, window: str = "") -> str:
    """One word for the driver on ONE worker, for the driver's editor: ``unsupported``,
    ``setup_required``, ``connected`` (its window answers) or ``ready``. Starts nothing.
    ``installed``: what the driver needs is installed (an extension); ``window``:
    :func:`window_state` when the caller already read it."""
    spec = get(name)
    if spec is None or not supports(name, worker, has_switch=has_switch):
        return "unsupported"
    if spec.probe is BrowserProbe.EXTENSION:
        return BrowserState.READY.value if installed else BrowserState.SETUP_REQUIRED.value
    window = window or window_state(name)
    if window == "not_installed":
        return BrowserState.SETUP_REQUIRED.value
    return (BrowserState.CONNECTED if window == "running" else BrowserState.READY).value


# ── browsers ───────────────────────────────────────────────────────────────


def app_icon(app: str) -> str:
    """The icon of a browser APP (``chrome``, ``canary``, ``edge``…): what a row and the footer
    chip draw. A browser is shown as the browser it is, never as the driver that reaches it."""
    from flow_sdk.core.browser_profiles import app_def  # noqa: PLC0415

    found = app_def(app)
    return "chrome" if found is not None and found.kind == "chromium" else "globe"


def _managed_profile(driver: str, profile: str = "") -> str:
    """The profile of a browser Flowpad owns. Named after the driver: two managed drivers on
    "default" are two folders. :func:`driver_of` reads the driver back off it."""
    return f"{driver}-{profile or 'default'}"


def _browser_prefs() -> tuple[dict, dict, dict, dict, dict]:
    """What this machine keeps per browser — ``(names, errors, hidden, verified, checks)`` — in one file read. A key
    saved in the old kind form is read as the browser it named; what is saved in the new one wins."""
    from flow_sdk.preferences import read_instance_prefs  # noqa: PLC0415

    saved = read_instance_prefs({key: {} for key in _BROWSER_PREFS})

    def by_id(kept: object) -> dict:
        out: dict = {}
        for key, value in (kept.items() if isinstance(kept, dict) else ()):
            now = browser_id_of(key) or key
            if now == key or now not in out:
                out[now] = value
        return out

    return tuple(by_id(saved[key]) for key in _BROWSER_PREFS)  # type: ignore[return-value]


def _set_browser_pref(key: str, browser: str, value: Any) -> None:
    """Set (or, with a falsy value, drop) what this machine keeps about one browser under ``key``."""
    from flow_sdk.preferences import write_instance_pref  # noqa: PLC0415

    saved = _browser_prefs()[_BROWSER_PREFS.index(key)]
    browser = browser_id_of(browser) or browser
    if value:
        saved[browser] = value
    elif saved.pop(browser, None) is None:
        return
    write_instance_pref(key, saved)


def rename_browser(browser: str, name: str) -> None:
    """What a person calls the browser on this machine. For a browser of their own the name is
    also what sets it up (:func:`needs_name`), so it cannot be cleared (``ValueError``); "" on one
    of Flowpad's goes back to its title."""
    if not name.strip() and not owned_by_flowpad(browser):
        raise ValueError("a browser needs a name")
    _set_browser_pref(PREF_NAMES, browser, name.strip())


def owned_by_flowpad(browser: object) -> bool:
    """The browser is a profile of Flowpad's own (a managed driver's window), not the person's."""
    spec = get(driver_of(browser))
    return spec is not None and spec.managed


def setup_in_flowpad(browser: object) -> bool:
    """The browser's setup page opens as a Flowpad tab (its driver says so), not in its window."""
    spec = get(driver_of(browser))
    return spec is not None and spec.setup_in_flowpad


def needs_name(browser: object) -> bool:
    """A browser of the person's own that they have not named yet. Flowpad cannot tell their
    profiles apart (the browser's own list of names is not readable everywhere), so each is set
    up by hand: the person opens it, sees which one it is, and names it. Until then it is not offered."""
    value = browser_id_of(browser)
    return bool(value) and _unnamed(value, _browser_prefs()[0])


def _unnamed(browser: str, names: Mapping[str, Any]) -> bool:
    """The one rule behind :func:`needs_name`, for a caller that already read the saved names."""
    return not owned_by_flowpad(browser) and not names.get(browser)


def hide_browser(browser: str, hidden: bool) -> None:
    """Take the browser off this machine's list (or put it back). The browser itself is untouched."""
    _set_browser_pref(PREF_HIDDEN, browser, hidden)


def reset_browser(browser: str) -> None:
    """Forget everything this machine keeps about the browser (its name, hidden, its last error):
    a browser of the person's own is back to needing setup. The browser itself is untouched."""
    for key in _BROWSER_PREFS:
        _set_browser_pref(key, browser, None)


def report_error(browser: str, message: str, *, checked: bool = False) -> None:
    """A report that the browser is failing; "" clears it. ``checked``: Flowpad's own check of the browser
    found it (setup's round trip, the wrong profile), not a session's word about a page it worked on."""
    from flow_sdk.instances.model import utc_now_iso  # noqa: PLC0415

    text = message.strip()
    kept = {"message": text, "at": utc_now_iso()} if text else None
    if kept and checked:
        kept["checked"] = True
    _set_browser_pref(PREF_ERRORS, browser, kept)


def record_verified(browser: str, at: str) -> None:
    """Setup's round trip reached ``browser`` and found it is that profile: its proof, with no
    session. A failure reported before it is over."""
    _set_browser_pref(PREF_VERIFIED, browser, at)
    report_error(browser, "")


def record_check(browser: str, worker: str, *, ok: bool, at: str, error: str = "", report: str = "") -> None:
    """Setup's round trip to ``browser`` with ``worker`` ended: kept as that worker's result. A pass
    is the browser's proof (:func:`record_verified`); a failure shows on its row (``report``: the
    row's message, else ``error``)."""
    kept = dict(_browser_prefs()[_BROWSER_PREFS.index(PREF_CHECKS)].get(browser_id_of(browser) or browser) or {})
    kept[worker] = {"ok": ok, "at": at, "error": "" if ok else error}
    _set_browser_pref(PREF_CHECKS, browser, kept)
    if ok:
        record_verified(browser, at)
    else:
        report_error(browser, report or error, checked=True)


def worker_title(worker: str) -> str:
    """A worker type as a person reads it: the vendor's own name, else the type itself."""
    from flow_sdk.flowpad_types.vendors import vendor_or_none  # noqa: PLC0415

    vendor = vendor_or_none(worker)
    return vendor.label if vendor is not None else worker


def _checks_of(kept: object) -> list[BrowserWorkerCheckSpec]:
    return [
        BrowserWorkerCheckSpec(
            worker=worker, title=worker_title(worker),
            ok=bool(one.get("ok")), at=str(one.get("at") or ""), error=str(one.get("error") or ""),
        )
        for worker, one in (kept.items() if isinstance(kept, dict) else ())
        if isinstance(one, dict)
    ]


def list_browsers(*, scan: Any = None, unlisted: bool = False, proven: tuple[str, str] = ("", "")) -> list[BrowserSpec]:
    """Every browser on this machine, one per profile: the list a person sees in the footer menu
    and an agent reads with ``flow browser list``. A browser the person hid stays in it, marked
    ``hidden``. ``unlisted``: also the browsers no list shows (a driver with ``listed: false``) —
    for the one caller that resolves a browser by its id.

    A driver that rides a worker's extension reaches each real browser profile (``scan``:
    :func:`browser_profiles.scan_extension`); a managed driver reaches its own window, on the
    profile of Flowpad's it is configured with. ``proven``: ``(browser, at)`` — the browser a
    session proved it is in (it checked, or its last call there worked) and when: that browser is
    ``connected``, and a failure reported before it is over. Setup's round trip
    (:func:`record_verified`) proves a browser the same way."""
    from flow_sdk.core import agent_browser  # noqa: PLC0415
    from flow_sdk.core.browser_profiles import folder_times  # noqa: PLC0415

    names, errors, hidden, verified, checks = _browser_prefs()
    rows: list[BrowserSpec] = []
    for spec in list_drivers():
        if not (spec.listed or unlisted):
            continue
        if spec.probe is BrowserProbe.EXTENSION:
            for one in (scan.profiles if scan is not None else ()):
                profile = one.profile
                rows.append(BrowserSpec(
                    app=one.browser_id, profile=profile.id, name=profile.name, icon=app_icon(one.browser_id),
                    created=profile.created, last_used=profile.last_used, driver=spec.name, install_url=spec.install_url,
                    **({} if one.installed else {"state": BrowserState.SETUP_REQUIRED, "needs": "extension"}),
                ))
            continue
        folder, app, window = agent_browser.profile_dir(spec.name), agent_browser.app_for(spec.name), window_state(spec.name)
        rows.append(BrowserSpec(
            app=app, profile=_managed_profile(spec.name, read_config(spec.name).get("profile") or ""),
            owner="flowpad", name=spec.title or spec.name, icon=app_icon(app), driver=spec.name, install_url=spec.install_url,
            **folder_times(folder, folder / "Default" / "History"),
            **({"state": BrowserState.SETUP_REQUIRED, "needs": "app"} if window == "not_installed"
               else {"state": BrowserState.CONNECTED} if window == "running" else {}),
        ))

    def mine(row: BrowserSpec) -> BrowserSpec:
        """The browser as this machine keeps it: its own name for it, and a reported failure."""
        made: dict[str, Any] = {"name": names.get(row.id) or row.name, "hidden": bool(hidden.get(row.id)),
                                "checks": _checks_of(checks.get(row.id))}
        failure = errors.get(row.id) or {}
        if _unnamed(row.id, names):
            # Not named by the person yet: nothing else about it matters until they set it up.
            made.update(state=BrowserState.SETUP_REQUIRED, needs="name", install_url="")
        elif row.pickable:
            # Proven by a session's check, or by setup's round trip: the later one counts.
            proven_at = max(proven[1] if proven[0] == row.id else "", str(verified.get(row.id) or ""))
            if proven_at:
                made["state"] = BrowserState.CONNECTED
            if failure.get("message") and not proven_at > str(failure.get("at") or ""):
                # A session's word about a page, on Flowpad's own window that is running: the browser works,
                # the reason rides along as a warning. A failed check, or any other browser, is failing.
                made["error"] = str(failure["message"])
                if failure.get("checked") or row.owner != "flowpad" or row.state != BrowserState.CONNECTED:
                    made["state"] = BrowserState.FAILING
        return row.model_copy(update=made)

    return [mine(row) for row in rows]


if __name__ == "__main__":  # the launcher of :func:`opener_env`: open the page in the browser it names
    open_browser(os.environ[OPEN_IN], sys.argv[1])


def open_tabs(browser: str) -> list[dict[str, str]] | None:
    """The pages open in a browser of Flowpad's own, ``{host, title}`` each; None for a browser whose
    pages Flowpad cannot list (one of the person's own profiles)."""
    from flow_sdk.core import agent_browser  # noqa: PLC0415 — it imports this module

    spec = get(driver_of(browser))
    return agent_browser.tabs(driver=spec.name) if spec is not None and spec.managed else None

"""Setup's round trip: Flowpad reaches a browser through the transport its driver uses, opens its
own whoami page in it (``/api/v1/browser-setup/whoami?check=<token>``) and reads back which
browser answered. A match is the browser's proof (:func:`browser_drivers.record_verified`); any
other answer is reported on its row.

Two transports, one page:

* a window of Flowpad's own (``managed`` driver, e.g. ``chrome_debug``): the backend asks the
  window's debugging port for a new tab on the page (``PUT /json/new``) and closes it after;
* a browser of the person's own, reached by a worker's extension: only an agent session started
  with that extension can drive it, so one short headless turn of a small model opens the page.

The check is held in memory for this instance, one per browser; the proof it leaves is a preference.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import threading
import time
from typing import Optional

from flow_sdk.core import browser_drivers
from flow_sdk.schema.data_spec.browser_driver_spec import BrowserCheckSpec

logger = logging.getLogger(__name__)

#: How long the backend waits for a page it opened through a debugging port to answer.
PAGE_ANSWER_SECONDS = 10.0
#: The model of the one headless turn that drives an extension.
EXTENSION_MODEL = "haiku"

_lock = threading.Lock()
_checks: dict[str, BrowserCheckSpec] = {}
#: A running check's one-use token: the browser it checks, and the page's answer arriving.
_pending: dict[str, tuple[str, threading.Event]] = {}
#: The headless turn a check runs, by its process id: its session's own whoami answers the check.
_by_process: dict[str, str] = {}


def _current(browser: str) -> BrowserCheckSpec:
    return _checks.get(browser) or BrowserCheckSpec(browser=browser)


def status(browser: str) -> BrowserCheckSpec:
    """The browser's check as it stands; ``pending`` steps when none ran since this backend started."""
    with _lock:
        return _current(browser)


def _set(browser: str, **fields: object) -> None:
    with _lock:
        _checks[browser] = _current(browser).model_copy(update=fields)


def start(browser: str) -> BrowserCheckSpec:
    """Run the round trip for ``browser`` in the background; the answer comes as :func:`status`.
    A check already running is left to finish. Raises ``ValueError`` for a browser not on this
    computer."""
    from flow_sdk.instances.model import utc_now_iso  # noqa: PLC0415

    spec = browser_drivers.get(browser_drivers.driver_of(browser))
    if spec is None:
        raise ValueError(f"{browser!r} is not a browser on this computer")
    with _lock:
        running = _checks.get(browser)
        if running and "running" in (running.connect, running.verify):
            return running
        token = secrets.token_urlsafe(16)
        _pending[token] = (browser, threading.Event())
        _checks[browser] = BrowserCheckSpec(browser=browser, connect="running", at=utc_now_iso())
    run = (lambda: _run_window(browser, spec.name, token)) if spec.managed else (lambda: _run_extension(browser, token))

    def worker() -> None:
        try:
            run()
        except Exception as exc:  # noqa: BLE001 -- whatever broke ends the check, with its reason on the page
            logger.exception("browser-check: %s failed", browser)
            _give_up(browser, token, connect="no_answer", error=f"The check could not run: {exc}")

    threading.Thread(target=worker, name=f"browser-check:{browser}", daemon=True).start()
    return status(browser)


def whoami_url(token: str) -> str:
    """The page the transport opens. A page opened directly (a typed address, a tab the debugging
    port or an extension opens) passes the local gate as it is, so the link carries no gate token —
    a secret in a link an agent is told to open is what its permission check refuses."""
    from flow_sdk.cli.auth.cloud_urls import _desktop_base_url  # noqa: PLC0415

    return f"{_desktop_base_url()}{browser_drivers.SETUP_PATH}/whoami?check={token}"


def answered_by_process(process: str, found: Optional[str]) -> bool:
    """A session checked which browser its tab is in (``whoami?process=``); when that session is a
    check's turn, its answer is the check's answer."""
    with _lock:
        token = _by_process.pop(process, None)
    return answered(token, found) if token else False


def answered(token: str, found: Optional[str]) -> bool:
    """The whoami page opened, in browser ``found`` (None: one never set up here). Records the
    result on the check it was opened for; False for a token that names no running check."""
    from flow_sdk.builtin.agentic_process import browser_choice  # noqa: PLC0415
    from flow_sdk.instances.model import utc_now_iso  # noqa: PLC0415

    with _lock:
        browser, done = _pending.pop(token, (None, None))
    if browser is None:
        return False
    at = utc_now_iso()
    if found == browser:
        _set(browser, connect="ok", verify="ok", found=found, found_name=browser_drivers.name_of(found), error="", at=at)
        browser_drivers.record_verified(browser, at)
        if not browser_choice.selected_browser():
            browser_choice.set_selected_browser(browser)
    else:
        name = browser_drivers.name_of(found) if found else ""
        where = (name or found) if found else "a browser that was never set up here"
        _set(browser, connect="ok", verify="wrong_profile", found=found or "", found_name=name,
             error=f"The test page opened in {where}, not in this browser.", at=at)
        browser_drivers.report_error(browser, f"WRONG_PROFILE: setup's test page opened in {where}")
    done.set()
    return True


def _give_up(browser: str, token: str, **fields: object) -> bool:
    """The page never answered: the check ends with ``fields`` and its token is spent. False (and
    nothing written) when the page answered first."""
    with _lock:
        if _pending.pop(token, None) is None:
            return False
    _set(browser, **fields)
    return True


def _run_window(browser: str, driver: str, token: str) -> None:
    """A window of Flowpad's own: start it when it is not running, open the page through its port."""
    from flow_sdk.core import agent_browser  # noqa: PLC0415

    with _lock:
        done = _pending[token][1]
    try:
        port = agent_browser.ensure_running(driver=driver).port
    except Exception as exc:  # noqa: BLE001 -- the reason goes on the page
        _give_up(browser, token, connect="no_answer", error=str(exc))
        return
    _set(browser, connect="ok", verify="running")
    target = agent_browser.open_page(port, whoami_url(token))
    if not target:
        _give_up(browser, token, verify="failed", error=f"The window on port {port} did not open the test page.")
        return
    try:
        if not done.wait(PAGE_ANSWER_SECONDS):
            _give_up(browser, token, verify="failed", error="The test page did not answer.")
    finally:
        agent_browser.close_page(port, target)


def _run_extension(browser: str, token: str) -> None:
    """A browser of the person's own: the extension must be in that profile, then one headless turn
    of a small model with that browser opens the page."""
    from flow_sdk.builtin.agentic_process import browser_choice  # noqa: PLC0415

    row = next((one for one in browser_choice.machine_view() if one.id == browser), None)
    if row is None or row.needs == "extension":
        _give_up(browser, token, connect="missing", error="The Claude extension is not in this browser.")
        return
    _set(browser, verify="running")
    detail = asyncio.run(_open_through_extension(browser, token))
    # The turn ended and the page never said where it opened: the extension did not reach it.
    _give_up(browser, token, connect="no_answer", verify="pending",
             error=detail or "The Claude extension did not answer in this browser.")


async def _open_through_extension(browser: str, token: str) -> str:
    """One headless turn that only opens the check's page. A session given a browser checks which
    one its tab is in before anything else, and that answer counts too
    (:func:`answered_by_process`). What went wrong, "" when the turn finished."""
    from flow_sdk.core.headless_turn import HeadlessTurnRequest, headless_turn  # noqa: PLC0415

    request = HeadlessTurnRequest(
        worker="claude_code_cli", model=EXTENSION_MODEL, browser=browser,
        prompt=f"Open this page in the browser, in a new tab, and do nothing else: {whoami_url(token)}\nThen reply with the text the page shows.",
    )
    detail, process = "", ""
    started = time.monotonic()
    try:
        async for event in headless_turn(request):
            if event.get("kind") == "process":
                process = str(event["id"])[-36:]  # its uuid, as whoami is given it
                with _lock:
                    _by_process[process] = token
            if event.get("kind") == "done" and not event.get("ok"):
                detail = str(event.get("detail") or "")
    finally:
        with _lock:
            _by_process.pop(process, None)
    logger.info("browser-check: extension turn for %s took %.1fs", browser, time.monotonic() - started)
    return detail

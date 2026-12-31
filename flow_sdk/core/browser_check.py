"""Setup's round trip: Flowpad reaches a browser through the transport its driver uses, opens its
own whoami page in it (``/api/v1/browser-setup/whoami?check=<token>``) and reads back which
browser answered. A match is the browser's proof (:func:`browser_drivers.record_check`); any
other answer is reported on its row.

A browser is reached by a worker, and one worker can reach it where another cannot, so a check
is for ONE worker (:func:`workers` lists the ones that can be asked): one short headless turn of
that worker, given the browser, opens the page.

* a window of Flowpad's own (``managed`` driver, e.g. ``chrome_debug``) is started first when it
  is not running (``connect``); the worker's turn then opens the page in it (``verify``);
* a browser of the person's own needs the worker's extension in that profile first.

The check is held in memory for this instance, one per browser and worker; its result is kept on
the browser (:func:`browser_drivers.record_check`), so its row says which worker reaches it.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
import threading
import time
from typing import Iterator, Optional

from flow_sdk.core import browser_drivers
from flow_sdk.schema.data_spec.browser_driver_spec import BrowserCheckSpec

logger = logging.getLogger(__name__)

_lock = threading.Lock()
#: By ``(browser, worker type)``.
_checks: dict[tuple[str, str], BrowserCheckSpec] = {}
#: The workers a browser's check can be run with, as last found (:func:`choices`).
_choices: dict[str, list[dict[str, str]]] = {}
#: A running check's one-use token: the browser and the worker it checks.
_pending: dict[str, tuple[str, str]] = {}
#: The headless turn a check runs, by its process id: its session's own whoami answers the check.
_by_process: dict[str, str] = {}


def workers(browser: str) -> list[dict[str, str]]:
    """The workers installed here that the browser's driver supports — ``{id, title}``, the worker
    type and the vendor's own name: who a check can be run with."""
    from flow_sdk.builtin.agentic_process import browser_choice  # noqa: PLC0415
    from flow_sdk.builtin.agentic_process.cli_drivers.cli_worker_base_driver import worker_is_installed  # noqa: PLC0415
    from flow_sdk.flowpad_types.vendors import VENDORS  # noqa: PLC0415

    driver = browser_drivers.driver_of(browser)
    return [
        {"id": vendor.worker_type, "title": vendor.label}
        for vendor in VENDORS
        if not vendor.hidden and worker_is_installed(vendor.key)
        and browser_drivers.supports(driver, vendor.key, has_switch=browser_choice.has_switch(vendor.worker_type))
    ]


_title = browser_drivers.worker_title


def choices(browser: str) -> list[dict[str, str]]:
    """:func:`workers` as the setup page reads it while it polls: found once, and again at each
    check that starts."""
    with _lock:
        found = _choices.get(browser)
    if found is None:
        found = workers(browser)
        with _lock:
            _choices[browser] = found
    return found


def _current(browser: str, worker: str) -> BrowserCheckSpec:
    return _checks.get((browser, worker)) or BrowserCheckSpec(browser=browser, worker=worker)


def status(browser: str, worker: str = "") -> BrowserCheckSpec:
    """The browser's check with ``worker`` as it stands; with no worker, the one started last.
    ``pending`` steps when none ran since this backend started."""
    with _lock:
        if worker:
            return _current(browser, worker)
        ran = [check for (name, _), check in _checks.items() if name == browser]
    if ran:
        return max(ran, key=lambda check: check.at)
    # None ran yet: the one that would — the first worker that can use the browser.
    return BrowserCheckSpec(browser=browser, worker=next((one["id"] for one in choices(browser)), ""))


def _set(browser: str, worker: str, **fields: object) -> None:
    with _lock:
        _checks[(browser, worker)] = _current(browser, worker).model_copy(update=fields)


@contextlib.contextmanager
def _ending(browser: str, worker: str, **fields: object) -> Iterator[None]:
    """The check ends with ``fields`` after what is done inside, which saves its result: the page stops
    asking then, and reads what is saved. It ends even when that fails, or the page would ask forever."""
    try:
        yield
    finally:
        _set(browser, worker, **fields)


def start(browser: str, worker: str = "") -> BrowserCheckSpec:
    """Run the round trip for ``browser`` with ``worker`` (a worker type; none: the first of
    :func:`workers`) in the background; the answer comes as :func:`status`. A check already
    running is left to finish. Raises ``ValueError`` for a browser not on this computer."""
    from flow_sdk.instances.model import utc_now_iso  # noqa: PLC0415

    spec = browser_drivers.get(browser_drivers.driver_of(browser))
    if spec is None:
        raise ValueError(f"{browser!r} is not a browser on this computer")
    with _lock:
        _choices.pop(browser, None)  # a worker installed since the page opened can be asked now
    able = [one["id"] for one in choices(browser)]
    worker = worker or next(iter(able), "")
    at = utc_now_iso()
    if worker not in able:
        why = f"{_title(worker)} cannot use this browser on this computer." if worker else "No worker installed here can use this browser."
        _set(browser, worker, connect="no_answer", verify="pending", error=why, at=at)
        return status(browser, worker)
    with _lock:
        running = _checks.get((browser, worker))
        if running and "running" in (running.connect, running.verify):
            return running
        token = secrets.token_urlsafe(16)
        _pending[token] = (browser, worker)
        _checks[(browser, worker)] = BrowserCheckSpec(browser=browser, worker=worker, connect="running", at=at)

    def run() -> None:
        try:
            _run(browser, spec.managed, worker, token)
        except Exception as exc:  # noqa: BLE001 -- whatever broke ends the check, with its reason on the page
            logger.exception("browser-check: %s with %s failed", browser, worker)
            _give_up(token, connect="no_answer", verify="pending", error=f"The check could not run: {exc}")

    threading.Thread(target=run, name=f"browser-check:{browser}", daemon=True).start()
    return status(browser, worker)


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
        browser, worker = _pending.pop(token, ("", ""))
    if not browser:
        return False
    at = utc_now_iso()
    if found == browser:
        with _ending(browser, worker, connect="ok", verify="ok", found=found, found_name=browser_drivers.name_of(found), error="", at=at):
            browser_drivers.record_check(browser, worker, ok=True, at=at)
            browser_choice.select_if_none(browser)
    else:
        name = browser_drivers.name_of(found) if found else ""
        where = (name or found) if found else "a browser that was never set up here"
        error = f"The test page opened in {where}, not in this browser."
        with _ending(browser, worker, connect="ok", verify="wrong_profile", found=found or "", found_name=name, error=error, at=at):
            browser_drivers.record_check(browser, worker, ok=False, at=at, error=error,
                                         report=f"WRONG_PROFILE: setup's test page opened in {where}")
    return True


def _give_up(token: str, *, record: bool = True, **fields: object) -> bool:
    """The page never answered: the check ends with ``fields`` and its token is spent; the reason
    goes on the browser's row too (``record``: not when what is missing already shows there).
    False (and nothing written) when the page answered first."""
    from flow_sdk.instances.model import utc_now_iso  # noqa: PLC0415

    with _lock:
        browser, worker = _pending.pop(token, ("", ""))
    if not browser:
        return False
    at = utc_now_iso()
    with _ending(browser, worker, at=at, **fields):
        if record:
            error = str(fields.get("error") or "")
            browser_drivers.record_check(browser, worker, ok=False, at=at, error=error, report=f"{_title(worker)}: {error}")
    return True


def _run(browser: str, managed: bool, worker: str, token: str) -> None:
    """What must be there before the worker is asked — Flowpad's own window running (``managed``), or the
    worker's extension in the person's profile — then the worker's turn."""
    if managed:
        from flow_sdk.core import agent_browser  # noqa: PLC0415

        try:
            agent_browser.ensure_running(browser)
        except Exception as exc:  # noqa: BLE001 -- the reason goes on the page
            _give_up(token, connect="no_answer", error=str(exc))
            return
        _set(browser, worker, connect="ok", verify="running")
    else:
        from flow_sdk.builtin.agentic_process import browser_choice  # noqa: PLC0415

        row = next((one for one in browser_choice.machine_view() if one.id == browser), None)
        if row is None or row.needs == "extension":
            _give_up(token, record=False, connect="missing", error=f"The {_title(worker)} extension is not in this browser.")
            return
        _set(browser, worker, verify="running")
    detail = asyncio.run(_open_through_worker(browser, worker, token))
    # The turn ended and the page never said where it opened: the worker did not reach the browser.
    detail = detail or f"{_title(worker)} did not open the test page in this browser."
    if managed:
        _give_up(token, verify="failed", error=detail)
    else:
        _give_up(token, connect="no_answer", verify="pending", error=detail)


def _small_model(worker: str) -> Optional[str]:
    """The worker's small model, by its size name; None (the worker's own default) where the
    worker has no model for that size."""
    from flow_sdk.builtin.agentic_process import browser_choice  # noqa: PLC0415
    from flow_sdk.builtin.agentic_process.model_tiers import ModelTier  # noqa: PLC0415

    size = ModelTier.SM.value
    return size if browser_choice.worker_options(worker).MODEL_TIERS.get(size) else None


async def _open_through_worker(browser: str, worker: str, token: str) -> str:
    """One headless turn of ``worker`` that only opens the check's page. A session given a browser
    checks which one its tab is in before anything else, and that answer counts too
    (:func:`answered_by_process`). What went wrong, "" when the turn finished."""
    from flow_sdk.core.headless_turn import HeadlessTurnRequest, headless_turn  # noqa: PLC0415

    request = HeadlessTurnRequest(
        worker=worker, model=_small_model(worker), browser=browser,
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
    logger.info("browser-check: %s turn for %s took %.1fs", worker, browser, time.monotonic() - started)
    return detail

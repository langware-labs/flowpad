"""The browsers a session can be given on this machine — the public Python entry point.

One list, the one the footer menu shows and ``flow browser list`` prints: one :class:`BrowserSpec`
per browser profile, each with the ways it is reached (``transports``).

    from flow_sdk import browsers

    for browser in browsers.list_browsers():
        print(browser.id, browser.name, [t.status for t in browser.transports])
    browsers.hide_browser("chrome:Profile 3", True)

Everything here reads files and probes ports, so call it off the event loop
(``asyncio.to_thread``). Nothing here starts a browser except :func:`open_browser`. Which browser
a session gets is ``flow_sdk.builtin.agentic_process.browser_choice``.
"""
from __future__ import annotations

from typing import Any, Optional

from flow_sdk.core.browser_drivers import hide_browser, open_browser, rename_browser, reset_browser, setup_url
from flow_sdk.core.browser_drivers import report_error as report_browser_error
from flow_sdk.schema.data_spec.browser_driver_spec import (
    BrowserConnection,
    BrowserScope,
    BrowserSetup,
    BrowserSpec,
    BrowserStatus,
    BrowserTransportSpec,
    browser_id_of,
)

__all__ = [
    "BrowserConnection", "BrowserScope", "BrowserSetup", "BrowserSpec", "BrowserStatus", "BrowserTransportSpec",
    "browser_id_of", "get_browser", "hide_browser", "list_browsers", "open_browser", "rename_browser", "report_browser_error", "reset_browser", "setup_url",
]


def list_browsers(worker_type: object = None, *, include_hidden: bool = False, **session: Any) -> list[BrowserSpec]:
    """Every browser this machine offers a session of ``worker_type`` (None: the default worker).
    A browser the person hid is left out unless ``include_hidden``. ``session``: what one session
    knows — ``in_use``, ``chosen``, ``last_use`` (``browser_choice.machine_view``)."""
    from flow_sdk.builtin.agentic_process.browser_choice import machine_view  # noqa: PLC0415

    return [browser for browser in machine_view(worker_type, **session) if include_hidden or not browser.hidden]


def get_browser(browser: str, worker_type: object = None) -> Optional[BrowserSpec]:
    """One browser by its id (a value stored in the old kind form names the same browser), hidden
    or not; None when this machine has no such browser."""
    wanted = browser_id_of(browser)
    return next((row for row in list_browsers(worker_type, include_hidden=True) if row.id == wanted), None)

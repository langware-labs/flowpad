"""The browsers a session can be given on this machine — the public Python entry point.

One list, the one the footer menu shows and ``flow browser list`` prints: one :class:`BrowserSpec`
per browser profile, each with one word for where it stands (``state``).

    from flow_sdk import browsers

    for browser in browsers.list_browsers():
        print(browser.id, browser.name, browser.state)
    browsers.hide_browser("chrome:Profile 3", True)

    burner = browsers.create_browser("Burner")   # Flowpad's own, with an empty profile of its own
    browsers.open_browser(burner.id, "https://web.telegram.org")
    browsers.rename_browser(burner.id, "Test phone")
    await browsers.delete_browser(burner.id)     # closed, and its profile is gone

Every change shows in every open Flowpad window at once, from a script too. Everything here reads files
and probes ports, so call it off the event loop (``asyncio.to_thread``). Nothing here starts a browser
except :func:`open_browser`. Which browser a session gets is
``flow_sdk.builtin.agentic_process.browser_choice``.
"""
from __future__ import annotations

from typing import Any, Optional

from flow_sdk.core.browser_drivers import hide_browser, open_browser, rename_browser, reset_browser, setup_url
from flow_sdk.core.browser_drivers import report_error as report_browser_error
from flow_sdk.core.own_browsers import create_browser, delete_browser
from flow_sdk.schema.data_spec.browser_driver_spec import BrowserSpec, BrowserState, browser_id_of

__all__ = [
    "BrowserSpec", "BrowserState",
    "browser_id_of", "create_browser", "delete_browser", "get_browser", "hide_browser", "list_browsers", "open_browser", "rename_browser",
    "report_browser_error", "reset_browser", "setup_url",
]


def list_browsers(*, include_hidden: bool = False, **view: Any) -> list[BrowserSpec]:
    """Every browser in this machine's list, the same for every worker. A browser the person hid
    is left out unless ``include_hidden``. ``view``: ``unlisted`` and ``proven``
    (``browser_choice.machine_view``)."""
    from flow_sdk.builtin.agentic_process.browser_choice import machine_view  # noqa: PLC0415

    return [browser for browser in machine_view(**view) if include_hidden or not browser.hidden]


def get_browser(browser: str) -> Optional[BrowserSpec]:
    """One browser by its id (a value stored in the old kind form names the same browser), hidden
    or not, in the list or not; None when this machine has no such browser."""
    wanted = browser_id_of(browser)
    return next((row for row in list_browsers(include_hidden=True, unlisted=True) if row.id == wanted), None)

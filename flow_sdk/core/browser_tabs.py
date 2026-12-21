"""The one place a ``BrowserTab`` moves through its life cycle: open → init → ready → terminating.

A tab of a MANAGED browser (``BrowserDriverSpec.managed``: Flowpad's own window on a debugging port) is
found, created, made current and closed here, over that port — never brought in front of the person:
nothing here activates the window. A tab of any other driver (the person's own Chrome through the
extension) cannot be reached from here: its row only records what the worker reports, and
terminating it forgets the row.
"""

from __future__ import annotations

import json
import logging
import urllib.request
from typing import Any, Optional
from urllib.parse import urlsplit

from flow_sdk.core import agent_browser, browser_drivers

logger = logging.getLogger(__name__)


def host_of(url: str) -> str:
    return urlsplit(url).netloc.lower()


def _managed(driver: str) -> bool:
    spec = browser_drivers.get(driver)
    return bool(spec is not None and spec.managed)


def _page_hosts(port: int) -> dict[str, str]:
    """Every page of the window, target id → host."""
    return {str(p.get("id") or ""): host_of(str(p.get("url") or "")) for p in agent_browser._pages(port)}


def _close(port: int, target: str) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/close/{target}", timeout=1) as resp:  # noqa: S310 -- our own port
            return resp.status == 200
    except OSError:
        return False


def create_in_background(port: int, url: str) -> str:
    """A new tab on ``url`` that does not come to the front (``Target.createTarget`` with ``background``);
    its target id, "" when the window cannot be asked."""
    from websockets.sync.client import connect  # noqa: PLC0415

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1) as resp:  # noqa: S310
            endpoint = json.loads(resp.read())["webSocketDebuggerUrl"]
        with connect(endpoint, open_timeout=2, max_size=None) as ws:
            ws.send(json.dumps({"id": 1, "method": "Target.createTarget", "params": {"url": url, "background": True}}))
            while True:
                answer = json.loads(ws.recv(timeout=5))
                if answer.get("id") == 1:
                    return str((answer.get("result") or {}).get("targetId") or "")
    except (OSError, ValueError, KeyError, TimeoutError) as exc:
        logger.info("browser tab: could not open %s in the background: %s", url, exc)
        return ""


async def _others_targets(row: Any) -> set[str]:
    """The tabs other owners hold in the same browser: never adopted, never closed as extra."""
    from flow_sdk.builtin.browser_tab import BrowserTab  # noqa: PLC0415

    rows = await BrowserTab.get_all() or []
    return {r.target for r in rows if r.browser == row.browser and r.owner != row.owner and r.target}


async def acquire(browser: str, owner: str, url: str, *, name: str = "") -> Any:
    """The owner's tab in ``browser`` on ``url``'s site, made ready: its own tab when it is still there,
    else a tab already on the site that no one else holds (adopted), else a new one opened in the
    background. The owner's other tabs on the site are closed — they are the dead ones a site that allows
    one tab leaves behind. Raises ``RuntimeError`` when the browser is not running."""
    from flow_sdk.builtin.browser_tab import BrowserTab  # noqa: PLC0415

    driver = browser_drivers.driver_of(browser)
    site = host_of(url)
    row = await BrowserTab.find_for(browser, owner)
    if row is None:
        row = BrowserTab(name=name or site, browser=browser, driver=driver, owner=owner, site=site, url=url, state="open")
    row.site, row.url, row.driver = site, url, driver
    if not _managed(driver):
        # The person's own browser: the worker's extension owns its tabs; the row only records the owner.
        row.state, row.detail = "ready", ""
        await row.save()
        return row
    port = agent_browser.ensure_running(driver=driver).port
    if not port:
        raise RuntimeError(f"{browser} is not running")
    pages = _page_hosts(port)
    taken = await _others_targets(row)
    if row.target not in pages or pages.get(row.target) != site:
        row.state = "open"
        row.target = next((t for t, h in pages.items() if h == site and t not in taken), "")
        if not row.target:
            row.target = create_in_background(port, url)
            if not row.target:
                row.state, row.detail = "open", "The browser did not open the tab"
                await row.save()
                return row
            pages[row.target] = site
    for target, host in pages.items():
        if host == site and target != row.target and target not in taken:
            _close(port, target)
    row.state, row.detail = "ready", ""
    await row.save()
    return row


async def mark(row: Any, state: str, detail: str = "") -> Any:
    """Move a tab to ``state`` (``init`` while its site loads; ``ready`` once usable), with why."""
    row.state, row.detail = state, detail
    await row.save()
    return row


async def terminate(row: Any) -> None:
    """The owner let the tab go, or it died: close it (a managed browser), then forget the row."""
    row.state = "terminating"
    await row.save()
    if _managed(row.driver) and row.target:
        port = agent_browser.status(driver=row.driver).port
        if port:
            _close(port, row.target)
    await row.delete()


def target_of(browser: str, url: str, owner_target: str = "") -> Optional[str]:
    """The tab to show for ``url`` in a managed browser: the owner's own when it is still open, else the
    first one on the site; None when the site has no tab."""
    driver = browser_drivers.driver_of(browser)
    port = agent_browser.status(driver=driver).port
    if not port:
        return None
    pages = _page_hosts(port)
    if owner_target and owner_target in pages:
        return owner_target
    site = host_of(url)
    return next((t for t, h in pages.items() if h == site), None)

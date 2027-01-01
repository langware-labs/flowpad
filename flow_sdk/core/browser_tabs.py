"""The one place a ``BrowserTab`` moves through its life cycle: open → init → ready → terminating.

A tab of a MANAGED browser (``BrowserDriverSpec.managed``: Flowpad's own window on a debugging port) is
found, created, made current and closed here, over that port — never brought in front of the person:
nothing here activates the window. A tab of any other driver (the person's own Chrome through the
extension) cannot be reached from here: its row only records what the worker reports, and
terminating it forgets the row.
"""

from __future__ import annotations

import asyncio
import json
import logging
import urllib.request
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urldefrag, urlsplit

from flow_sdk.core import agent_browser, browser_drivers
from flow_sdk.utils.loop_locks import keyed_loop_lock, new_registry

logger = logging.getLogger(__name__)


def tab_file(process: Any) -> Path:
    """Where a process's tab is written for its browser server (``agent_browser.current_tab``)."""
    from flow_sdk.graph_workflow_manager.manager import execution_base  # noqa: PLC0415

    return execution_base(process) / "browser_tab"


def hand_to(process: Any, target: str, *, quiet: bool = False) -> None:
    """Give the process's browser server ``target`` ("" = no tab); its next tool call is on it. ``quiet``: for a run
    that only looks (``one_tab_cdp``)."""
    path = tab_file(process)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(target + agent_browser.QUIET if quiet else target)


def host_of(url: str) -> str:
    return urlsplit(url).netloc.lower()


def _web_url(url: str) -> str:
    """``url``, or "" for a page with no web address (a blank tab)."""
    return url if url.startswith(("https://", "http://")) else ""


def _managed(driver: str) -> bool:
    spec = browser_drivers.get(driver)
    return bool(spec is not None and spec.managed)


def _page_hosts(port: int) -> dict[str, str]:
    """Every page of the window, target id → host."""
    return {str(p.get("id") or ""): host_of(str(p.get("url") or "")) for p in agent_browser._pages(port)}


def _close(port: int, target: str) -> bool:
    """Close the tab and return once the browser says it is gone. A close only starts it (`/json/close` and
    `Target.closeTarget` both answer first), and a closing tab is still listed: `acquire` would hand it back."""
    from websockets.sync.client import connect  # noqa: PLC0415

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1) as resp:  # noqa: S310 -- our own port
            endpoint = json.loads(resp.read())["webSocketDebuggerUrl"]
        with connect(endpoint, open_timeout=1, max_size=None) as ws:
            ws.send(json.dumps({"id": 1, "method": "Target.setDiscoverTargets", "params": {"discover": True}}))
            ws.send(json.dumps({"id": 2, "method": "Target.closeTarget", "params": {"targetId": target}}))
            while True:
                msg = json.loads(ws.recv(timeout=1))
                if msg.get("id") == 2 and not msg.get("result", {}).get("success", "error" not in msg):
                    return False
                if msg.get("method") == "Target.targetDestroyed" and msg["params"]["targetId"] == target:
                    return True
    except (OSError, TimeoutError, KeyError, ValueError):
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


def rest(browser: str, target: str, url: str) -> None:
    """Load ``url`` in a tab whose run has ended, so nothing the run opened stays open. A tab that is not there any
    more has nothing open."""
    from websockets.exceptions import WebSocketException  # noqa: PLC0415
    from websockets.sync.client import connect  # noqa: PLC0415

    port = agent_browser.status(browser).port
    if not port:
        return
    try:
        with connect(f"ws://127.0.0.1:{port}/devtools/page/{target}", open_timeout=1, max_size=None) as ws:
            ws.send(json.dumps({"id": 1, "method": "Page.navigate", "params": {"url": url}}))
            while json.loads(ws.recv(timeout=5)).get("id") != 1:
                pass
    except (OSError, WebSocketException) as exc:
        logger.info("browser tab: %s was left as its run left it: %s", target, exc)


async def _others_targets(row: Any) -> set[str]:
    """The tabs other owners hold in the same browser: never adopted, never closed as extra."""
    from flow_sdk.builtin.browser_tab import BrowserTab  # noqa: PLC0415

    rows = await BrowserTab.get_all({"browser": row.browser}) or []
    return {r.target for r in rows if r.owner != row.owner and r.target}


#: One change at a time, by key: a browser (who holds which of its tabs), a tab (its claim), a session (its tab).
_locks = new_registry()


def one_at_a_time(key: str) -> asyncio.Lock:
    return keyed_loop_lock(_locks, key)


async def acquire(browser: str, owner: str, url: str, *, name: str = "") -> Any:
    """:func:`_acquire`, one at a time per browser: two runs of a channel at once (a read and a reply) get its
    one tab, and two channels never adopt the same free one."""
    async with one_at_a_time(browser):
        return await _acquire(browser, owner, url, name=name)


async def _acquire(browser: str, owner: str, url: str, *, name: str = "") -> Any:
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
    # Starting a browser and closing tabs wait on the browser: off the event loop.
    port = (await asyncio.to_thread(agent_browser.ensure_running, browser)).port
    if not port:
        raise RuntimeError(f"{browser} is not running")
    pages = _page_hosts(port)
    taken = await _others_targets(row)
    if row.target not in pages or pages.get(row.target) != site:
        row.state = "open"
        row.target = next((t for t, h in pages.items() if h == site and t not in taken), "")
        if not row.target:
            row.target = await asyncio.to_thread(create_in_background, port, url)
            if not row.target:
                row.state, row.detail = "open", "The browser did not open the tab"
                await row.save()
                return row
            pages[row.target] = site
    extra = [t for t, h in pages.items() if h == site and t != row.target and t not in taken]
    await asyncio.gather(*(asyncio.to_thread(_close, port, t) for t in extra))
    row.state, row.detail = "ready", ""
    await row.save()
    return row


async def _open_page(browser: str, url: str) -> str:
    """A new tab of Flowpad's own ``browser``, in the background on ``url`` (a blank page when none): its target id.
    The browser is started when it is down. Raises ``RuntimeError`` when it did not open the tab."""
    port = (await asyncio.to_thread(agent_browser.ensure_running, browser)).port
    target = await asyncio.to_thread(create_in_background, port, url or "about:blank") if port else ""
    if not target:
        raise RuntimeError(f"{browser} did not open the tab")
    return target


async def create(browser: str, url: str = "", *, owner: str = "", name: str = "") -> Any:
    """A new tab in ``browser``, opened in the background on ``url`` (a blank page when none), and its row,
    ready. ``owner`` "" = nobody holds it yet (``AgenticProcess.use_tab`` gives it one). Raises ``RuntimeError``
    for a browser Flowpad cannot open tabs in (the person's own Chrome, through the extension)."""
    from flow_sdk.builtin.browser_tab import BrowserTab  # noqa: PLC0415

    driver = browser_drivers.driver_of(browser)
    if not _managed(driver):
        raise RuntimeError("Flowpad cannot open tabs in this browser")
    target = await _open_page(browser, url)
    row = BrowserTab(name=name or host_of(url) or "New tab", browser=browser, driver=driver, owner=owner,
                     site=host_of(url), url=url, target=target, state="ready")
    await row.save()
    return row


async def refresh(row: Any) -> None:
    """``row`` as its tab is now: the address, site and title its page has moved to. A tab that is not open any more
    is opened again, in the background, on its last address. A tab of the person's own browser is left as it is: it
    cannot be read from here. Raises ``RuntimeError`` when the browser does not answer or did not open it."""
    if not _managed(row.driver):
        return
    port = (await asyncio.to_thread(agent_browser.ensure_running, row.browser)).port
    pages = await asyncio.to_thread(agent_browser._listed, port) if port else None
    if pages is None:  # not the same as a closed tab: a second one would be opened
        raise RuntimeError(f"{row.browser} does not answer")
    page = next((p for p in pages if p.get("id") == row.target), None)
    if page is None:
        row.target = await _open_page(row.browser, row.url)
    elif page.get("url"):  # none yet while a new tab loads: its row already says where it goes
        row.url = _web_url(page["url"])
        row.site = host_of(row.url)
        row.name = page.get("title") or row.site or "New tab"
    await mark(row, "ready")


async def reopen(row: Any, browser: str) -> Any:
    """The page ``row``'s tab is on, in ``browser`` for the same owner: its tab still open on that page there, else a
    new one. The old tab stays open. A browser of the person's own opens it in their window, and its row only records
    the owner. Raises ``RuntimeError`` when the browser did not open it."""
    from flow_sdk.builtin.browser_tab import BrowserTab  # noqa: PLC0415
    from flow_sdk.core.browser_profiles import BrowserProfileError  # noqa: PLC0415

    url = next((t["url"] for t in await asyncio.to_thread(tabs_of, row.browser) if t["target"] == row.target), row.url)
    if _managed(browser_drivers.driver_of(browser)):
        mine = {t.target: t for t in await BrowserTab.owned_by(row.owner) if t.browser == browser}
        there = await asyncio.to_thread(tabs_of, browser) if mine else []
        same = (mine[t["target"]] for t in there if t["target"] in mine and urldefrag(t["url"]).url == urldefrag(url).url)
        return next(same, None) or await create(browser, url, owner=row.owner)
    url = _web_url(url)  # a blank tab: the window alone
    try:
        await asyncio.to_thread(browser_drivers.open_browser, browser, url)
    except BrowserProfileError as exc:
        raise RuntimeError(str(exc)) from exc
    return await acquire(browser, row.owner, url, name=host_of(url) or "New tab")


def tabs_of(browser: str) -> list[dict]:
    """The browser's open tabs, ``{target, title, url, host}`` each; empty when it is not running."""
    port = agent_browser.status(browser).port
    if not port:
        return []
    return [{"target": str(p.get("id") or ""), "title": str(p.get("title") or ""), "url": str(p.get("url") or ""),
             "host": host_of(str(p.get("url") or ""))} for p in agent_browser._pages(port)]


async def claim(tab_id: str, owner: str) -> Any:
    """``owner`` takes the tab ``tab_id``: its row, now held by ``owner``. Raises ``ValueError`` when there is
    no such tab or another owner holds it — read again under the tab's lock, so of two claims at once one wins."""
    from flow_sdk.builtin.browser_tab import BrowserTab  # noqa: PLC0415

    async with one_at_a_time(tab_id):
        row = await BrowserTab.get_by_id(tab_id)
        if row is None:
            raise ValueError(f"no browser tab {tab_id}")
        if row.owner and row.owner != owner:
            raise ValueError(f"that tab is used by {row.owner}")
        if row.owner != owner:
            row.owner = owner
            await row.save()
        return row


async def row_for(browser: str, target: str) -> Any:
    """The row of the open tab ``target`` in ``browser``: its own, else a new one held by nobody — once, however
    many ask at the same time. Raises ``ValueError`` when the browser has no such tab."""
    from flow_sdk.builtin.browser_tab import BrowserTab  # noqa: PLC0415

    async with one_at_a_time(browser):
        if all(t["target"] != target for t in await asyncio.to_thread(tabs_of, browser)):
            raise ValueError("that tab is not open any more")
        held = await BrowserTab.get_all({"browser": browser, "target": target}) or []
        if held:
            return held[0]
        row = BrowserTab(browser=browser, driver=browser_drivers.driver_of(browser), owner="", target=target, state="ready")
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
        port = agent_browser.status(row.browser).port
        if port:
            await asyncio.to_thread(_close, port, row.target)
    await row.delete()


async def let_go(row: Any) -> None:
    """The tab is over while its owner goes on (released, or closed by hand): a session that works in it has no
    tab from now on, then :func:`terminate`."""
    from flow_sdk.builtin.agentic_process.agentic_process import AgenticProcess  # noqa: PLC0415
    from flow_sdk.builtin.browser_tab import BrowserTab  # noqa: PLC0415

    row = await BrowserTab.get_by_id(row.id) or row  # who holds it now, not when the caller read it
    owner = await BrowserTab.get_by_typeid(row.owner) if row.owner else None
    if isinstance(owner, AgenticProcess) and owner.browser_tab == row.id:
        await owner.use_tab(None)
    await terminate(row)


def target_of(browser: str, url: str, owner_target: str = "") -> Optional[str]:
    """The tab to show for ``url`` in a managed browser: the owner's own when it is still open, else the
    first one on the site; None when the site has no tab."""
    port = agent_browser.status(browser).port
    if not port:
        return None
    pages = _page_hosts(port)
    if owner_target and owner_target in pages:
        return owner_target
    site = host_of(url)
    return next((t for t, h in pages.items() if h == site), None)

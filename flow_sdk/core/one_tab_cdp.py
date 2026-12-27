"""A debugging-port endpoint that shows ONE tab of a browser — what a run with its own ``BrowserTab`` attaches
its browser tools to.

Playwright MCP attached to the whole browser takes the first page it sees as its current tab and, to use
another, selects it — ``page.bringToFront()``, which raises the window over the person's work. Attached
through this endpoint it sees only the run's tab: that tab is current from the first call, and no other tab
(another channel's, a person's) can be selected, read or closed.

Everything passes through unchanged except the browser-level news of OTHER pages: their attach events are
dropped (a page that waits for its debugger is let run, then let go), and target lists leave them out. A new
page would be one of those, so asking for one is refused: unseen, it would only stay behind in the window.

``quiet``: the page is told nobody is at it: it has no focus, and hears of no mouse movement and no key (a click still
works). The browser tools make every page believe it has focus, and a messenger takes an open chat as read by the person
once its page has focus, or the mouse moves over it, or a key is pressed. The page is loaded once so that it starts out
told: one told later has already taken itself for watched.
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Callable
from typing import Any

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

#: Ids this endpoint uses for its own requests upstream; their answers are not passed on.
_OWN_IDS = 10**9

#: Run in a quiet tab's every page before the page's own code.
_NOBODY = """
Object.defineProperty(Document.prototype, 'hasFocus', {value: () => false, configurable: true, writable: true});
addEventListener('focus', e => e.target === window && e.stopImmediatePropagation(), true);
for (const type of ['mousemove', 'keydown']) addEventListener(type, e => e.stopImmediatePropagation(), true);
"""


def _other_page(info: Any, target: str) -> bool:
    return isinstance(info, dict) and info.get("type") == "page" and info.get("targetId") != target


def _new_page(said: dict) -> bool:
    return said.get("method") == "Page.frameNavigated" and not said["params"]["frame"].get("parentId")


async def _unheard(page: Any) -> None:
    """Take what the page says and drop it: a line nobody reads fills up and is lost."""
    async for _ in page:
        pass


class OneTab:
    """Serves ``ws://127.0.0.1:<port>/`` for the browser at ``upstream`` (its browser websocket),
    showing only ``target``; ``quiet``: as a page nobody is at."""

    def __init__(self, upstream: str, target: str, *, quiet: bool = False) -> None:
        self.upstream, self.target, self.quiet = upstream, target, quiet
        self.port = 0
        self._ready = threading.Event()
        self._next = _OWN_IDS

    def start(self) -> int:
        """The port it serves on; 0 when it could not be got ready."""
        threading.Thread(target=self._run, daemon=True).start()
        self._ready.wait(10)
        return self.port

    def _run(self) -> None:
        try:
            asyncio.run(self._main())
        finally:
            self._ready.set()  # it ended before it served: whoever waits is told now

    async def _main(self) -> None:
        if self.quiet:
            await self._tell_nobody()
        async with serve(self._client, "127.0.0.1", 0, max_size=None) as server:
            self.port = server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
            self._ready.set()
            await asyncio.Future()

    async def _tell_nobody(self) -> None:
        """A quiet tab's own line to its page, held as long as this endpoint: the browser forgets the script with it."""
        page = await connect(f"{self.upstream.split('/devtools/')[0]}/devtools/page/{self.target}", max_size=None)

        async def heard(last: Callable[[dict], bool]) -> None:
            while True:
                said = json.loads(await page.recv())
                if "error" in said:
                    raise RuntimeError(f"the page could not be told nobody is at it: {said['error'].get('message')}")
                if last(said):
                    return

        # One at a time: the browser reloads at once, ahead of what a page still opening has yet to hear.
        for method, params in (("Page.enable", {}), ("Page.addScriptToEvaluateOnNewDocument", {"source": _NOBODY})):
            await page.send(self._own(method, params))
            await heard(lambda said: said.get("id") == self._next)
        await page.send(self._own("Page.reload", {}))
        await heard(_new_page)  # until then the page is one that was not told
        self._line = asyncio.create_task(_unheard(page))

    def _own(self, method: str, params: dict, session: str = "") -> str:
        self._next += 1
        msg: dict = {"id": self._next, "method": method, "params": params}
        if session:
            msg["sessionId"] = session
        return json.dumps(msg)

    def _filter(self, raw: str) -> tuple[str | None, list[str]]:
        """What to pass to the client (None: nothing) and what to send upstream on its behalf."""
        msg = json.loads(raw)
        if isinstance(msg.get("id"), int) and msg["id"] > _OWN_IDS:
            return None, []
        method, params = msg.get("method"), msg.get("params") or {}
        if method == "Target.attachedToTarget" and not msg.get("sessionId") and _other_page(params.get("targetInfo"), self.target):
            session = str(params.get("sessionId") or "")
            replies = [self._own("Runtime.runIfWaitingForDebugger", {}, session)] if params.get("waitingForDebugger") else []
            return None, [*replies, self._own("Target.detachFromTarget", {"sessionId": session})]
        if method in ("Target.targetCreated", "Target.targetInfoChanged", "Target.targetDestroyed", "Target.detachedFromTarget"):
            info = params.get("targetInfo") or {"type": "page", "targetId": params.get("targetId", self.target)}
            if not msg.get("sessionId") and _other_page(info, self.target) and method != "Target.detachedFromTarget":
                return None, []
        result = msg.get("result")
        if isinstance(result, dict) and isinstance(result.get("targetInfos"), list):
            result["targetInfos"] = [t for t in result["targetInfos"] if not _other_page(t, self.target)]
            return json.dumps(msg), []
        return raw, []

    async def _client(self, client: Any) -> None:
        async with connect(self.upstream, max_size=None) as up:

            async def down() -> None:
                async for raw in up:
                    passed, extra = self._filter(raw)
                    for line in extra:
                        await up.send(line)
                    if passed is not None:
                        await client.send(passed)

            async def upward() -> None:
                async for raw in client:
                    msg = json.loads(raw)
                    if msg.get("method") == "Target.createTarget":
                        refused = {"code": -32000, "message": "this run has its own tab and opens no other"}
                        await client.send(json.dumps({"id": msg["id"], "error": refused}))
                        continue
                    await up.send(raw)

            tasks = [asyncio.create_task(down()), asyncio.create_task(upward())]
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in tasks:
                task.cancel()

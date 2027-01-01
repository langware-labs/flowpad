"""BrowserTab — one real tab in a browser, used by ONE owner.

A browser (``BrowserSpec``: an app and one profile, reached by one ``BrowserDriver``) holds tabs; a
``BrowserTab`` row names one of them and what uses it — a channel's data source now, a session or an
agent later — so a run never guesses its tab by the site's address and never takes another's.

Life cycle (``state``), every move made by ``flow_sdk/core/browser_tabs.py``:
``open`` (the tab exists: adopted or created in the background) → ``init`` (going to its site) →
``ready`` (on its site and usable) → ``terminating`` (its owner let it go, or it died: closed, or the
site moved to another tab); then the row is deleted. A browser restart loses the tab's ``target``:
the row goes back to ``open`` and the tab is found again by its site.
"""

from typing import Literal, Optional

from flow_sdk.api.api_types.api_field import APIField
from flow_sdk.responses.response import ApiSuccessResponse
from flow_sdk.core import Entity, action
from flow_sdk.schema.types import EntityType

BrowserTabState = Literal["open", "init", "ready", "terminating"]
STATES: tuple[str, ...] = ("open", "init", "ready", "terminating")


class BrowserTab(Entity):
    """One tab in one browser, and the one owner using it."""

    type: str = APIField(default=EntityType.BROWSER_TAB.value)
    browser: str = APIField(description="The browser's id, <app>:<profile> (BrowserSpec.id)")
    driver: str = APIField(default="", description="The BrowserDriver that reaches it: chrome_debug, agent, extension")
    owner: str = APIField(description="The TypeId of what uses the tab: a data_source, an agentic_process, an agent")
    site: str = APIField(default="", description="The host the tab is meant to be on (web.whatsapp.com); a session's: where its page was last read")
    url: str = APIField(default="", description="Where the owner opens it (the channel's sign-in page); a session's: its page's last read address")
    target: str = APIField(default="", description="The tab's id in the browser; empty when it is not known")
    state: str = APIField(default="open", description="open, init, ready or terminating")
    detail: str = APIField(default="", description="Why it is not ready, in a few words")

    @classmethod
    async def find_for(cls, browser: str, owner: str) -> Optional["BrowserTab"]:
        """The tab ``owner`` holds in ``browser``, or None."""
        return next((t for t in await cls.owned_by(owner) if t.browser == browser), None)

    @classmethod
    async def owned_by(cls, owner: str) -> list["BrowserTab"]:
        """Every tab ``owner`` (a TypeId string) holds."""
        return await cls.get_all({"owner": owner}) or []

    @action.post(action_name="release")
    async def release(self) -> ApiSuccessResponse:
        """``POST /browser_tab/<id>/release`` — close the tab and forget it (``terminating``, then gone)."""
        from flow_sdk.core import browser_tabs  # noqa: PLC0415

        await browser_tabs.let_go(self)
        return ApiSuccessResponse(data={"released": self.id})

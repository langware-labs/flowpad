"""The routes of a page (``flow_sdk/core/webapp``): its key, its permission to use Flowpad, and what a nano-app is and
opens on.

``/api/v1/page-state`` mints a page's key and reads back what a key stands for. Minting is for machine callers only
(``flow show``, agents through the CLI): the app and every page it shows run with the app's key, which mints nothing,
so a page cannot hand itself, or another page, more reach.

``/api/v1/page-access`` is a page Flowpad did not open asking to use it, and the user's answer. ``ask`` and ``wait``
are the page's, and the only API calls that need no key (both gates let them through by path). The rest are App
access's, in Flowpad's own window.

``/api/v1/nano-app`` is one page that is a whole app: which app a file is, the key a message's app is opened with, the
value its key names, and what an app keeps for its next visit.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field

from flow_sdk.api.api_types.identifier import is_valid_entity_id
from flow_sdk.core.webapp import nano, page_access, page_key
from flow_sdk.fs_store.path_utils import canonical_posix_path
from flow_sdk.responses.response import ApiSuccessResponse
from flow_sdk.schema.data_spec.nano_app_spec import NanoAppData
from flow_sdk.schema.data_spec.page_state_spec import PageAccessAnswer, PageState
from flow_sdk.schema.data_spec.spec import DataSpec

router = APIRouter()

#: What an app may keep in one conversation, in characters: a browser's own limit for a site. The app can be anybody's.
KEPT_AT_MOST = 5_000_000


@router.post("/api/v1/page-state")
async def mint_page_state(request: Request, body: PageState):
    if not page_key.may_mint(request):
        raise HTTPException(status_code=403, detail="Only Flowpad on this computer may open a page with a key of its own.")
    return ApiSuccessResponse(data={"key": page_key.mint(body.model_copy(update={"grant": "page"}))})


@router.get("/api/v1/page-state")
async def read_page_state(request: Request, probe: str | None = None):
    """What the key you hold stands for (``state``) and, when asked, what ANOTHER key stands for (``probed``).

    The app asks about the key a tab was opened with before it mounts the page, and an unknown key must not
    answer 403 — that would make the app's own window report a refusal it never suffered.
    """
    held, probed = page_key.state_of(request), page_key.lookup(probe)
    return ApiSuccessResponse(
        data={
            "enforced": page_key.enforced(),
            "state": held.model_dump(mode="json") if held else None,
            "probed": probed.model_dump(mode="json") if probed else None,
        }
    )


class AskBody(DataSpec):
    #: ``location.pathname``, shown beside the page.
    path: str = Field(default="", max_length=2000)
    #: The person pressed the page's Request again button.
    again: bool = False


class WaitBody(DataSpec):
    ticket: str = Field(max_length=64)


class DecideBody(DataSpec):
    decision: page_access.Decision


def _origin(request: Request) -> str:
    origin = page_access.asking_origin(request)
    if origin is None:
        raise HTTPException(status_code=403, detail="Only a page on this computer, on another port, may ask to use Flowpad.")
    return origin


def _the_user(request: Request) -> None:
    if not page_access.may_decide(request):
        raise HTTPException(status_code=403, detail="Answer this in Flowpad itself.")


@router.post(page_access.ASK_PATH)
async def ask(request: Request, body: AskBody, origin: str = Depends(_origin)):
    if page_key.lookup(page_key.presented_key(request)):
        answer = PageAccessAnswer(status="allowed")  # it holds a key; the call that failed did so for another reason
    else:
        # Printable ASCII without spaces: a path can hold no sentence, and nothing that reorders the text around it.
        path = re.sub(r"[^!-~]", "", body.path)[:200]
        answer = await page_access.ask(origin, path, again=body.again)
    return ApiSuccessResponse(data=answer.model_dump(mode="json"))


@router.post(page_access.WAIT_PATH)
async def wait(body: WaitBody, origin: str = Depends(_origin)):
    return ApiSuccessResponse(data=page_access.wait(origin, body.ticket).model_dump(mode="json"))


@router.get("/api/v1/page-access", dependencies=[Depends(_the_user)])
async def pages():
    return ApiSuccessResponse(data=[page.model_dump(mode="json") for page in await page_access.pages()])


class OpenBody(DataSpec):
    path: str
    allow: page_access.Allow | None = None


@router.post("/api/v1/page-access/open", dependencies=[Depends(_the_user)])
async def open_page(body: OpenBody):
    """The key an ``.html`` file a link named runs with; null when the person has to be asked (``page_access.open_page``).
    ``app`` names the folder app the file is of, which is what an Always is then said to, and ``lasts`` how long it does."""
    key = await page_access.open_page(body.path, body.allow)
    app = None if key else await nano.folder_app_of(Path(canonical_posix_path(body.path)))
    asked = {"app": page_access.title_of(app), "lasts": page_access.lasts_of(app)} if app else {"app": "", "lasts": "change"}
    return ApiSuccessResponse(data={"key": key, **asked})


@router.post("/api/v1/page-access/{request_id}", dependencies=[Depends(_the_user)])
async def decide(request_id: str, body: DecideBody):
    page = await page_access.decide(request_id, body.decision)
    if page is None:
        raise HTTPException(status_code=404, detail="This request is no longer open.")
    return ApiSuccessResponse(data=page.model_dump(mode="json"))


@router.get("/api/v1/nano-app")
async def get_nano_app(path: str):
    """The nano-app the ``.html`` file at ``path`` is, as ``{typeid, title, icon, icon_pack}``; null for any other file."""
    found = await nano.app_at(path)
    if found is None:
        return ApiSuccessResponse(data=None)
    app, said = found
    shown = said if app.is_nano else app
    return ApiSuccessResponse(data={
        "typeid": str(app.typeid), "title": page_access.title_of(shown), "icon": shown.icon or "", "icon_pack": shown.icon_pack or "",
    })


class MessageBody(DataSpec):
    message: str


@router.post("/api/v1/nano-app/key")
async def key_of_a_message(request: Request, body: MessageBody):
    """The key a message's nano-app is opened with (``nano.key_for_message``). For the app shell and callers on this
    machine: a page's own key opens no other page."""
    from flow_sdk.builtin.flow_message import FlowMessage  # noqa: PLC0415

    if not page_key.may_mint(request, app_shell=True):
        raise HTTPException(status_code=403, detail="Only Flowpad on this computer may open a message's app.")
    message = await FlowMessage.get_by_id(body.message)
    if message is None or message.app is None:
        raise HTTPException(status_code=404, detail="This message carries no app.")
    return ApiSuccessResponse(data={"key": nano.key_for_message(str(message.typeid))})


async def _page_of(
    request: Request, conversation: str = "", app: str = Query("", max_length=100, pattern=r"^[a-z0-9_-]*$"),
) -> Path | None:
    """The app the call is for: the one its KEY names -- a message's, or the ``app.html`` an agent showed -- so a page
    never chooses. Flowpad's own window, which runs a conversation's ``app``, names it."""
    if not conversation:
        # Looked up here, not read off the middleware: a server that does not demand keys still knows them.
        return await nano.page_named_by(page_key.lookup(page_key.presented_key(request)))
    from flow_sdk.builtin.conversation import Conversation  # noqa: PLC0415

    if not page_key.may_mint(request, app_shell=True):
        raise HTTPException(status_code=403, detail="Only Flowpad itself may say which conversation an app is in.")
    talk = await Conversation.get_by_id(conversation) if app and is_valid_entity_id(conversation) else None
    if talk is None:
        raise HTTPException(status_code=404, detail="There is no such conversation on this computer.")
    return talk.app_page(app)


@router.get("/api/v1/nano-app/data")
def read_app_data(page: Path | None = Depends(_page_of)):  # reads files, so not on the event loop
    """What the app opens on: ``{input, saved}``, both null when there is neither."""
    return ApiSuccessResponse(data=(nano.read_app_data(page) if page else NanoAppData()).model_dump(mode="json"))


class SavedBody(DataSpec):
    #: The app's own JSON, kept for its next visit.
    saved: Any


@router.post("/api/v1/nano-app/data")
def save_app_data(body: SavedBody, conversation: str = "", page: Path | None = Depends(_page_of)):
    if page is None:
        raise HTTPException(status_code=400, detail="Only a page opened on a value can keep something.")
    if conversation and len(json.dumps(body.saved)) > KEPT_AT_MOST:
        raise HTTPException(status_code=413, detail="This is more than an app may keep.")
    nano.save_app_data(page, body.saved)
    return ApiSuccessResponse(data={})

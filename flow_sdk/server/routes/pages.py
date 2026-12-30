"""The routes of a page's permission to use Flowpad (``flow_sdk/core/webapp``: ``page_key``, ``page_access``).

``/api/v1/page-state`` mints a page's key and reads back what a key stands for. Minting is for machine callers only
(``flow show``, agents through the CLI): the app and every page it shows run with the app's key, which mints nothing,
so a page cannot hand itself, or another page, more reach.

``/api/v1/page-access`` is a page Flowpad did not open asking to use it, and the user's answer. ``ask`` and ``wait``
are the page's, and the only API calls that need no key (both gates let them through by path). The rest are App
access's, in Flowpad's own window.
"""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field

from flow_sdk.core.webapp import page_access, page_key
from flow_sdk.responses.response import ApiSuccessResponse
from flow_sdk.schema.data_spec.page_state_spec import PageAccessAnswer, PageState
from flow_sdk.schema.data_spec.spec import DataSpec

router = APIRouter()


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
    return ApiSuccessResponse(data=[page.model_dump(mode="json") for page in page_access.pages()])


@router.post("/api/v1/page-access/{request_id}", dependencies=[Depends(_the_user)])
async def decide(request_id: str, body: DecideBody):
    page = await page_access.decide(request_id, body.decision)
    if page is None:
        raise HTTPException(status_code=404, detail="This request is no longer open.")
    return ApiSuccessResponse(data=page.model_dump(mode="json"))

"""``/api/v1/page-access`` — a page Flowpad did not open asks to use it, and the user answers.

``ask`` and ``wait`` are the page's, and the only API calls that need no state key (both gates let them
through by path). The rest are the card's in Flowpad's own window. The rules: ``flow_sdk/server/page_access.py``.
"""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field

from flow_sdk.responses.response import ApiSuccessResponse
from flow_sdk.schema.data_spec.page_state_spec import PageAccessAnswer
from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.server import page_access, page_state

router = APIRouter()


class AskBody(DataSpec):
    #: ``location.pathname``, for the card.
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


def _found(request) -> ApiSuccessResponse:
    if request is None:
        raise HTTPException(status_code=404, detail="This request is no longer open.")
    return ApiSuccessResponse(data=request.model_dump(mode="json"))


@router.post(page_access.ASK_PATH)
async def ask(request: Request, body: AskBody, origin: str = Depends(_origin)):
    if page_state.lookup(page_state.presented_key(request)):
        answer = PageAccessAnswer(status="allowed")  # it holds a key; the call that failed did so for another reason
    else:
        # Printable ASCII without spaces: a path can hold no sentence, and nothing that reorders the text around it.
        path = re.sub(r"[^!-~]", "", body.path)[:200]
        answer = await page_access.ask(origin, path, again=body.again)
    return ApiSuccessResponse(data=answer.model_dump(mode="json"))


@router.post(page_access.WAIT_PATH)
async def wait(body: WaitBody, origin: str = Depends(_origin)):
    return ApiSuccessResponse(data=page_access.wait(origin, body.ticket).model_dump(mode="json"))


@router.get("/api/v1/page-access/{request_id}", dependencies=[Depends(_the_user)])
async def read(request_id: str):
    return _found(page_access.read(request_id))


@router.post("/api/v1/page-access/{request_id}", dependencies=[Depends(_the_user)])
async def decide(request_id: str, body: DecideBody):
    return _found(page_access.decide(request_id, body.decision))

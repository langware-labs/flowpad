"""Profiles — several accounts on one machine (``flow_sdk/profiles``), under ``/api/v1/profiles``.

* ``GET    /``                    — ``{enabled, profiles}``
* ``POST   /``                    — add: a new empty profile, started, its browser sign-in opened
* ``GET    /{instance}/sign-in``  — ``waiting`` | ``ready`` | ``duplicate``
* ``GET    /{instance}/enter``    — start it if needed; the URL that opens it in this window
* ``PATCH  /{instance}``          — rename
* ``DELETE /{instance}``          — remove (also: cancel an add)
"""

import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from flow_sdk import profiles
from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse

router = APIRouter(prefix="/api/v1/profiles")

_NOT_FOUND = ("not_found", "not_available")


class RenameBody(BaseModel):
    name: str = ""


def _listing() -> dict:
    enabled = profiles.available()
    return {"enabled": enabled, "profiles": profiles.list_profiles() if enabled else []}


def _guarded(fn, *args):
    if not profiles.available():
        raise profiles.ProfileError("not_available", "Profiles are not available here")
    return fn(*args)


async def _call(fn, *args):
    try:
        return ApiSuccessResponse(data=await asyncio.to_thread(_guarded, fn, *args))
    except profiles.ProfileError as exc:
        body = ApiFailResponse(message=str(exc), data={"code": exc.code}).model_dump(mode="json")
        return JSONResponse(body, 404 if exc.code in _NOT_FOUND else 400)


@router.get("")
async def list_all():
    return ApiSuccessResponse(data=await asyncio.to_thread(_listing))


@router.post("")
async def add():
    return await _call(profiles.add_profile)


@router.get("/{instance}/sign-in")
async def sign_in(instance: str):
    return await _call(profiles.sign_in_state, instance)


@router.get("/{instance}/enter")
async def enter(instance: str):
    return await _call(profiles.enter_profile, instance)


@router.patch("/{instance}")
async def rename(instance: str, body: RenameBody):
    return await _call(profiles.rename_profile, instance, body.name)


@router.delete("/{instance}")
async def remove(instance: str):
    return await _call(profiles.remove_profile, instance)

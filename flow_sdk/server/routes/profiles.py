"""Profiles — several accounts on one machine (``flow_sdk/profiles``), under ``/api/v1/profiles``.

* ``GET    /``                    — ``{enabled, profiles}``
* ``POST   /``                    — add: a new empty profile, started, its browser sign-in opened
* ``GET    /{instance}/sign-in``  — ``waiting`` | ``ready`` | ``duplicate``
* ``GET    /{instance}/enter``    — start it if needed; the URL that opens it in this window
* ``PATCH  /{instance}``          — rename
* ``DELETE /{instance}``          — remove (also: cancel an add)
"""

import asyncio
from typing import TYPE_CHECKING

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse

if TYPE_CHECKING:
    from flow_sdk.profiles import ProfileError

router = APIRouter(prefix="/api/v1/profiles")


class RenameBody(BaseModel):
    name: str = ""


def _enabled() -> bool:
    """Profiles exist on a person's own machine: not on a box the hub runs, not on another kind of instance."""
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415
    from flow_sdk.instance_settings.runtime import get_assigned_compute_node, own_sandbox_id  # noqa: PLC0415
    from flow_sdk.profiles import is_profile  # noqa: PLC0415

    return is_profile(get_instance_settings().instance_name) and not (own_sandbox_id() or get_assigned_compute_node())


def _fail(exc: "ProfileError", status: int) -> JSONResponse:
    return JSONResponse(ApiFailResponse(message=str(exc), data={"code": exc.code}).model_dump(mode="json"), status)


async def _call(fn, *args):
    from flow_sdk.profiles import ProfileError  # noqa: PLC0415

    if not _enabled():
        return _fail(ProfileError("not_available", "Profiles are not available here"), 404)
    try:
        return ApiSuccessResponse(data=await asyncio.to_thread(fn, *args))
    except ProfileError as exc:
        return _fail(exc, 404 if exc.code == "not_found" else 400)


@router.get("")
async def list_all():
    from flow_sdk import profiles  # noqa: PLC0415

    if not _enabled():
        return ApiSuccessResponse(data={"enabled": False, "profiles": []})
    return ApiSuccessResponse(data={"enabled": True, "profiles": await asyncio.to_thread(profiles.list_profiles)})


def _add() -> dict:
    from flow_sdk import profiles  # noqa: PLC0415

    instance = profiles.create_profile()
    try:
        profiles.start_profile(instance)
        _start_sign_in(instance)
    except Exception:
        profiles.remove_profile(instance)
        raise
    return {"instance": instance, "status": "waiting"}


def _start_sign_in(instance: str) -> None:
    """Ask the new profile's own backend to open its sign-in, asking for a different account."""
    import httpx  # noqa: PLC0415

    from flow_sdk import profiles  # noqa: PLC0415
    from flow_sdk.instance_settings.cookie_gate import _HEADER_NAME  # noqa: PLC0415

    token = profiles.gate_token(instance)
    try:
        response = httpx.post(
            f"http://127.0.0.1:{profiles.profile_port(instance)}/api/v1/cloud/login",
            params={"fresh_account": "true"},
            headers={_HEADER_NAME: token} if token else {},
            timeout=30.0,
        )
    except httpx.HTTPError as exc:
        raise profiles.ProfileError("sign_in_failed", f"The new profile could not start its sign-in: {exc}") from exc
    if response.status_code >= 400:
        raise profiles.ProfileError(
            "sign_in_failed", f"The new profile could not start its sign-in: {response.text[:300]}"
        )


def _enter(instance: str) -> dict:
    from urllib.parse import urlencode  # noqa: PLC0415

    from flow_sdk import profiles  # noqa: PLC0415
    from flow_sdk.instance_settings.cookie_gate import _QUERY_NAME  # noqa: PLC0415
    from flow_sdk.server.grants import GATE_PATH  # noqa: PLC0415

    if instance != profiles.DEFAULT_PROFILE:
        profiles.start_profile(instance)
    base = f"http://localhost:{profiles.profile_port(instance)}"
    token = profiles.gate_token(instance)
    query = urlencode({**({_QUERY_NAME: token} if token else {}), "next": "/"})
    return {"instance": instance, "url": f"{base}{GATE_PATH}?{query}"}


@router.post("")
async def add():
    return await _call(_add)


@router.get("/{instance}/sign-in")
async def sign_in(instance: str):
    from flow_sdk import profiles  # noqa: PLC0415

    return await _call(profiles.sign_in_state, instance)


@router.get("/{instance}/enter")
async def enter(instance: str):
    return await _call(_enter, instance)


@router.patch("/{instance}")
async def rename(instance: str, body: RenameBody):
    from flow_sdk import profiles  # noqa: PLC0415

    return await _call(profiles.rename_profile, instance, body.name)


@router.delete("/{instance}")
async def remove(instance: str):
    from flow_sdk import profiles  # noqa: PLC0415

    return await _call(profiles.remove_profile, instance)

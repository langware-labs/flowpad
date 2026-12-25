"""CloudDriver — the indexed row of a cloud driver (``agentic-assets/cloud_driver/<name>/``).

The run-time side is ``flow_sdk/core/cloud_drivers.py``. The row's actions are what the footer's
key menu calls: the command line's sign-in on this machine, and signing it in or out.
"""
from __future__ import annotations

import asyncio
from typing import ClassVar, Optional

from flow_sdk.api.api_types.api_field import APIField, Sharing
from flow_sdk.core import Entity, cloud_drivers
from flow_sdk.core import action as core_action
from flow_sdk.core.cloud_drivers import AccessChange
from flow_sdk.schema.data_spec.secret_manager_spec import OsCommandsSpec
from flow_sdk.schema.types import EntityType


class CloudDriver(Entity):
    """The ROW; its shape on disk is ``CloudDriverSpec`` (``TypeInfo.asset_spec``)."""

    type: str = APIField(default=EntityType.CLOUD_DRIVER.value)

    # A folder-backed asset owns its path. PRIVATE: the path is this machine's.
    asset_ref: Optional[str] = APIField(None, sharing=Sharing.PRIVATE)

    title: str = APIField(default="")
    description: str = APIField(default="")
    icon: str = APIField(default="")
    # The manifest's commands, held on the row because the spec IS the field list.
    login: OsCommandsSpec = APIField(default_factory=OsCommandsSpec)
    logout: str = APIField(default="")
    status: str = APIField(default="")
    account: str = APIField(default="")
    browser_env: str = APIField(default="")
    console_url: str = APIField(default="")

    _api_visible: ClassVar[bool] = True

    async def _access(self, change: Optional[AccessChange] = None, *, known: bool = False):
        from flow_sdk.responses.response import ApiFailResponse, ApiSuccessResponse  # noqa: PLC0415

        try:
            if change is None:
                access = known and cloud_drivers.last_access(self.name or "") or await cloud_drivers.access_of(self.name or "")
            else:
                access = await cloud_drivers.change_access(self.name or "", change)
        except cloud_drivers.UnknownCloudDriver as exc:
            return ApiFailResponse(message=str(exc), status_code=404)
        return ApiSuccessResponse(data=access.model_dump(mode="json"))

    @core_action.get(action_name="access")
    async def access_action(self, known: bool = False):
        """`GET /cloud_driver/<id>/access` — signed in or not on this machine, and as whom. Never prompts. ``known``:
        the last answer, when there is one — for a window told that it changed: the tool is not run again."""
        return await self._access(known=known)

    @core_action.post(action_name="login")
    async def login_action(self):
        """`POST /cloud_driver/<id>/login` — sign the command line in; answers once the person finished."""
        return await self._access(AccessChange.LOGIN)

    @core_action.post(action_name="logout")
    async def logout_action(self):
        """`POST /cloud_driver/<id>/logout` — sign it out, for every terminal on this machine."""
        return await self._access(AccessChange.LOGOUT)

    @core_action.post(action_name="cancel")
    async def cancel_action(self):
        """`POST /cloud_driver/<id>/cancel` — stop a login that waits for the person."""
        return await self._access(AccessChange.CANCEL)

    @core_action.post(action_name="browser")
    async def browser_action(self, browser: str = ""):
        """`POST /cloud_driver/<id>/browser {browser}` — the browser its login opens in, on this
        machine; "" is the default browser. Answers the access after."""
        from flow_sdk.responses.response import ApiFailResponse  # noqa: PLC0415

        try:
            await asyncio.to_thread(cloud_drivers.link_browser, self.name or "", browser)
        except cloud_drivers.UnknownCloudDriver as exc:
            return ApiFailResponse(message=str(exc), status_code=404)
        except ValueError as exc:
            return ApiFailResponse(message=str(exc), status_code=400)
        return await self._access()

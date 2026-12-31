"""``subscription*`` actions — an organization's paid plan, hub-only.

Registered for the reason ``budgets_action.py`` gives: an unregistered segment is dropped by the path parser. The TS
SDK (``subscription-service.ts``) reflects every call to the hub; these bodies run only when it was not (offline,
signed out) and fail with 409 rather than fake-success.
"""

from __future__ import annotations

from fastapi import HTTPException

from flow_sdk.actions import action
from flow_sdk.core.entity.entity_model import Entity

_OFFLINE_DETAIL = "Plans require Flowpad Cloud; you're offline or signed out."


@action.get(action_name="subscription", types=["organization"])
async def subscription(self: Entity):
    """The organization's plan and its dates."""
    raise HTTPException(status_code=409, detail=_OFFLINE_DETAIL)


@action.post(action_name="subscription-code", types=["organization"])
async def subscription_code(self: Entity):
    """Email the owner a code for one billing action."""
    raise HTTPException(status_code=409, detail=_OFFLINE_DETAIL)


@action.post(action_name="subscription-checkout", types=["organization"])
async def subscription_checkout(self: Entity):
    """The Stripe page to buy a plan on."""
    raise HTTPException(status_code=409, detail=_OFFLINE_DETAIL)


@action.post(action_name="subscription-portal", types=["organization"])
async def subscription_portal(self: Entity):
    """The Stripe page to replace the card on."""
    raise HTTPException(status_code=409, detail=_OFFLINE_DETAIL)


@action.post(action_name="subscription-preview", types=["organization"])
async def subscription_preview(self: Entity):
    """What a change of plan costs now, and when it starts."""
    raise HTTPException(status_code=409, detail=_OFFLINE_DETAIL)


@action.post(action_name="subscription-change", types=["organization"])
async def subscription_change(self: Entity):
    """Move to another plan."""
    raise HTTPException(status_code=409, detail=_OFFLINE_DETAIL)


@action.post(action_name="subscription-cancel", types=["organization"])
async def subscription_cancel(self: Entity):
    """End the plan with the paid period."""
    raise HTTPException(status_code=409, detail=_OFFLINE_DETAIL)


@action.post(action_name="subscription-resume", types=["organization"])
async def subscription_resume(self: Entity):
    """Take back a cancellation or a planned change."""
    raise HTTPException(status_code=409, detail=_OFFLINE_DETAIL)


@action.get(action_name="subscription-invoices", types=["organization"])
async def subscription_invoices(self: Entity):
    """The latest invoices."""
    raise HTTPException(status_code=409, detail=_OFFLINE_DETAIL)

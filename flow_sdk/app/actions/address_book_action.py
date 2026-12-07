"""Address-book actions: the user's own contacts.

* ``POST /api/v1/graph/contact-add`` — the user adds a contact (optionally trusted).
* ``POST /api/v1/graph/user/<id>/trust`` / ``add-profile`` — the user trusts a contact, or adds a way to reach them.
* ``GET  /api/v1/graph/user/<id>/conversations`` — the contact card's Conversations tab: the conversations
  the contact is in (and their rosters learned on the way, through the ONE learner
  :func:`flow_sdk.app.actions.flow_message_action._learn_address_book`).
"""
from __future__ import annotations

import logging

from flow_sdk.actions import action
from flow_sdk.app.actions.flow_message_action import (
    _learn_normalized_members,
    _normalize_members,
    _participant_value,
)
from flow_sdk.builtin.conversation import Conversation
from flow_sdk.builtin.user import User
from flow_sdk.request_context.methods import get_current_request_info
from flow_sdk.responses.response import ApiFailResponse, ApiResponse, ApiSuccessResponse
from flow_sdk.schema.data_spec.contact_profile_spec import ContactProfile

logger = logging.getLogger(__name__)


def _participant_matches(participant: dict, tokens: set[str]) -> bool:
    """True when a (normalized) conversation participant refers to a contact
    whose identity tokens are ``tokens`` (``User.identity_tokens()``) — compares
    the participant's user_id / email against the token set. ``name`` is
    intentionally excluded: it identifies a *contact* for display, not a person.
    """
    if not tokens:
        return False
    for value in (
        _participant_value(participant, "user_id"),
        _participant_value(participant, "email", "user_email"),
    ):
        if value and value.strip().lower() in tokens:
            return True
    return False


async def scan_address_book(user_tokens: set[str] | None = None) -> dict:
    """Walk every local conversation and upsert its roster into the address book.

    ``user_tokens`` scopes the scan to a single contact (rule 6): only
    conversations that contain a matching participant are learned/returned. None
    → global scan (rule 5). Returns counts plus, when scoped, the matching
    conversations as lightweight dicts for the Conversations tab.
    """
    convs = await Conversation.get_all({})
    upserted = 0
    scanned = 0
    matched: list[dict] = []
    for conv in convs or []:
        roster = list(getattr(conv, "members", None) or [])
        if not roster:
            continue
        norm = _normalize_members(roster)  # normalize once; reused below
        if user_tokens is not None:
            if not any(_participant_matches(p, user_tokens) for p in norm):
                continue
            matched.append(
                {
                    "id": conv.id,
                    "title": getattr(conv, "title", None),
                    "updated_date": (
                        conv.updated_date.isoformat() if getattr(conv, "updated_date", None) else None
                    ),
                }
            )
        scanned += 1
        upserted += await _learn_normalized_members(norm)
    result = {"scanned_conversations": scanned, "upserted": upserted}
    if user_tokens is not None:
        result["conversations"] = matched
    return result


async def _body() -> dict:
    info = get_current_request_info()
    body = await info.get_post_data() if info is not None else None
    return body if isinstance(body, dict) else {}


def _text(body: dict, key: str) -> str:
    value = body.get(key)
    return value.strip() if isinstance(value, str) else ""


@action.post(action_name="contact-add", types=None)
async def contact_add() -> ApiResponse:
    """The user adds a contact: a name with a profile (``channel`` + ``address``), an ``email`` or a hub
    ``user_id``. ``trusted: true`` also trusts them — the participants line's "Trust" on somebody new."""
    body = await _body()
    channel, address = _text(body, "channel"), _text(body, "address")
    profile = ContactProfile(channel=channel, address=address, name=_text(body, "name") or None) if channel and address else None
    contact = await User.upsert_contact(user_id=_text(body, "user_id") or None, email=_text(body, "email") or None,
                                        name=_text(body, "name") or None, profile=profile)
    if contact is None:
        return ApiFailResponse(message="A contact needs an address, an email or a user id.", status_code=400)
    if body.get("trusted") is True:
        contact = await contact.set_trusted(True)
    return ApiSuccessResponse(data=contact.model_dump(mode="json"))


@action.post(action_name="trust", types=["user"])
async def user_trust(self: User) -> ApiResponse:
    """The user trusts this contact, or stops (``trusted``). Trusting runs the messages held from them."""
    trusted = (await _body()).get("trusted")
    if not isinstance(trusted, bool):
        return ApiFailResponse(message="trusted must be true or false.", status_code=400)
    return ApiSuccessResponse(data=(await self.set_trusted(trusted)).model_dump(mode="json"))


@action.post(action_name="add-profile", types=["user"])
async def user_add_profile(self: User) -> ApiResponse:
    """The user adds a way to reach this contact: ``channel`` and ``address``."""
    body = await _body()
    try:
        contact = await self.add_profile(_text(body, "channel"), _text(body, "address"), _text(body, "name") or None)
    except ValueError as error:
        return ApiFailResponse(message=str(error), status_code=400)
    return ApiSuccessResponse(data=contact.model_dump(mode="json"))


@action.get(action_name="conversations", types=["user"])
async def user_conversations(self: User) -> ApiResponse:
    """Rule 6 — the contact-detail Conversations tab. Runs the SAME scan scoped
    to this contact: upserts the rosters of the contact's conversations and
    returns those conversations."""
    try:
        data = await scan_address_book(user_tokens=self.identity_tokens())
        return ApiSuccessResponse(data=data.get("conversations", []))
    except Exception as e:  # noqa: BLE001
        logger.error("[address_book_action] user_conversations error: %s", e, exc_info=True)
        return ApiFailResponse(message=f"Failed: {e}")

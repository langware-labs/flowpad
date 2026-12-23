"""Unlocking and locking this machine's Remote control, apart from how the request arrived.

Two doors lead here: the machine's own routes (``server/routes/remote_control``: the person at the machine) and the
worker socket (``compute/user_machine/worker``: the owner's phone, relayed by the hub). The machine is the authority
on both: it makes the challenge, checks the passkey's answer with the public key it accepted, and opens the window.
The hub carries the frames and decides nothing.

The two doors differ in one thing: an unlock that arrives over the socket (``device_id`` given) must come from a
device on this machine's list -- it names the device, and the device signs the challenge with its own key, beside
the passkey's answer. The machine's own turn-on and confirm need no device: the person is at the machine.

Nothing here talks to the hub: ``web`` (the hub's web URL, origin and host -- where the passkey prompt runs and
its RP ID) is passed in, and the caller reports the changed state to the node.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from flow_sdk.core.compute import access_key_verify, access_keys, device_keys

logger = logging.getLogger(__name__)

CHECK_FAILED = "the fingerprint check failed"
REQUEST_EXPIRED = "this request expired, turn on again"
NO_KEY = "add an access key first"
DEVICE_NOT_APPROVED = "device_not_approved"

#: ``(the hub web URL, its origin, its host)``.
Web = tuple[str, str, str]


class Refused(Exception):
    """The request is refused; ``message`` is what the asker is told (never the reason a check failed)."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


class NoHub(Refused):
    """No hub web address is known here, so there is nowhere the passkey prompt could have run."""

    def __init__(self) -> None:
        super().__init__("remote control is unavailable: private", 409)


def switch(state: dict, now: datetime) -> tuple[bool, int]:
    """``(on, accepted key count)``: what the hub node is told when either moves."""
    return access_keys.is_on(state, now), access_keys.accepted_count(state)


def parse_assertion(value: Any) -> dict | None:
    """The assertion as an object: given as one, as its JSON text, or as base64url of that text (the address form)."""
    if isinstance(value, dict):
        return value
    if not isinstance(value, str) or not value:
        return None
    text = value.strip()
    try:
        if not text.startswith("{"):
            raw = access_key_verify.base64url_bytes(text)
            if raw is None:
                return None
            text = raw.decode("utf-8")
        parsed = json.loads(text)
    except ValueError:  # not UTF-8, or not JSON
        return None
    return parsed if isinstance(parsed, dict) else None


def challenge(
    hours: Any, *, web: Optional[Web], now: datetime, device_id: Any = None, remote: bool = False,
    path: Path | None = None,
) -> dict:  # fmt: skip
    """A five-minute, single-use unlock challenge and what a browser needs to answer it with a passkey:
    ``{challenge, hours, expires_at, rp_id, origin, credential_ids}``.

    ``remote`` is the socket's door: the challenge is made for ``device_id`` alone, and refused with
    :data:`DEVICE_NOT_APPROVED` unless that device is on the list.

    Raises :class:`Refused` for hours outside the options, with no accepted key, and :class:`NoHub`.
    """
    try:
        hours = access_keys.checked_hours(hours)
    except access_keys.BadHours:
        raise Refused(f"hours: one of {', '.join(map(str, access_keys.HOURS_OPTIONS))}") from None
    if web is None:
        raise NoHub()
    if remote and (not isinstance(device_id, str) or not device_id):
        raise Refused(DEVICE_NOT_APPROVED, 409)
    try:
        made = access_keys.new_turn_on(hours, now, device_id=device_id if remote else None, path=path)
    except access_keys.DeviceNotApproved:
        raise Refused(DEVICE_NOT_APPROVED, 409) from None
    except access_keys.NoAcceptedKey:
        raise Refused(NO_KEY, 409) from None
    return {
        **made,
        "rp_id": web[2],
        "origin": web[1],
        "credential_ids": [str(key["credential_id"]) for key in access_keys.machine_access_keys(path)],
    }


def unlock(
    assertion: Any,
    state: dict,
    *,
    web: Optional[Web],
    now: datetime,
    remote: bool = False,
    device_id: Any = None,
    device_signature: Any = None,
    path: Path | None = None,
) -> tuple[tuple[bool, int], dict]:
    """Check a passkey's answer to one of this machine's live challenges and open the window for its hours.

    ``state`` is the store as just read. Answers ``(the switch before, the state after)``. Raises
    :class:`Refused` with :data:`CHECK_FAILED` or :data:`REQUEST_EXPIRED` (why stays in the log), :class:`NoHub`.

    ``remote`` is the socket's door, and asks for two proofs: the passkey's answer AND ``device_signature``, the
    ES256 signature of the device ``device_id`` over the same challenge. The device must be on the list
    (:data:`DEVICE_NOT_APPROVED`) and the challenge the one made for it.
    """
    device = None
    if remote:
        device = state["devices"].get(device_id) if isinstance(device_id, str) else None
        if access_keys.device_state(state, device_id, now) != access_keys.DEVICE_APPROVED:
            raise Refused(DEVICE_NOT_APPROVED, 409)
    assertion = parse_assertion(assertion)
    if assertion is None:
        logger.warning("remote control: unlock refused: the assertion is not a JSON object")
        raise Refused(CHECK_FAILED)
    challenges = access_keys.live_challenges(state, now)
    if not challenges:
        raise Refused(REQUEST_EXPIRED)
    key = state["keys"].get(str(assertion.get("id") or ""))
    if not key or key.get("state") != access_keys.ACCEPTED:
        logger.warning("remote control: unlock refused: the key that answered is not accepted on this machine")
        raise Refused(CHECK_FAILED)
    if web is None:
        raise NoHub()
    before = switch(state, now)
    try:
        answered, sign_count = access_key_verify.verify_passkey_assertion(
            key, assertion, challenges=challenges, rp_id=web[2], origins=[web[1]]
        )
        if device is not None and not device_keys.verify_signature(device["public_key"], answered, device_signature):
            logger.warning("remote control: unlock refused: the device's signature over the challenge did not verify")
            raise Refused(CHECK_FAILED)
        after = access_keys.open_with(
            answered,
            now,
            credential_id=key["credential_id"],
            sign_count=sign_count,
            device_id=device["device_id"] if device is not None else None,
            path=path,
        )
    except access_key_verify.AssertionRefused as e:  # the reason stays in the log, never in the answer
        logger.warning("remote control: unlock refused (rp id %s, origin %s): %s", web[2], web[1], e)
        expired = e.reason == access_key_verify.NO_LIVE_CHALLENGE
        raise Refused(REQUEST_EXPIRED if expired else CHECK_FAILED) from None
    except access_keys.ChallengeGone:
        raise Refused(REQUEST_EXPIRED) from None
    except access_keys.DeviceNotApproved:
        logger.warning("remote control: unlock refused: the challenge was not made for this device")
        raise Refused(CHECK_FAILED) from None
    except access_keys.NoAcceptedKey as e:
        logger.warning("remote control: unlock refused: %s", e)
        raise Refused(CHECK_FAILED) from None
    return before, after


def device_offer(body: dict, *, now: datetime, path: Path | None = None) -> dict:
    """A device offers its public key against a device request of this machine: ``{pending, code}``.

    It can only make the device PENDING (``pending`` is false for a device already on the list): approving is the
    machine's own action. Raises :class:`Refused` for anything but a live request and the device's own key.
    """
    try:
        device = access_keys.offer_device(
            body.get("request_id"), body.get("device_id"), body.get("public_key"), body.get("label"), body.get("kind"),
            now=now, path=path,
        )  # fmt: skip
    except access_keys.DeviceOfferRefused as e:
        raise Refused(str(e)) from None
    return {"pending": device["state"] == access_keys.DEVICE_PENDING, "code": device["code"]}


def remote_status(state: dict, *, now: datetime, chat: dict | None = None, device_id: Any = None) -> dict:
    """What the owner's phone is told about this machine (the ``rc_status`` answer). ``device`` is where the
    asking device stands: ``approved``, ``pending`` or ``unknown`` (also when it did not name itself)."""
    on = access_keys.is_on(state, now)
    return {
        "device": access_keys.device_state(state, device_id, now),
        "devices_count": len(access_keys.approved_devices(state)),
        "locked_node": access_keys.is_locked_node(state),
        "open": on,
        "open_until": state["open_until"] if on else None,
        "hours": state["hours"],
        "hours_options": list(access_keys.HOURS_OPTIONS),
        # How it last closed, in the machine's own words: "expired" (the time ended) or "locked" (someone locked it).
        "last_off": None if on else state.get("last_off"),
        "has_key": access_keys.accepted_count(state) > 0,
        "running": bool((chat or {}).get("running")),
        "last_answer": (chat or {}).get("last_answer"),
        "pending_question": (chat or {}).get("pending_question"),
    }

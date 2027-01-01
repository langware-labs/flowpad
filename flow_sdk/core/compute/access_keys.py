"""Remote control on this machine: its access keys and the window it is open for.

One machine is one hub ComputeNode, so the store is per MACHINE, not per instance:
``<flow home>/remote_control.json`` (0600). Every change is one read-modify-write under a cross-process lock,
which is what makes "on needs an accepted key" hold whichever instance, CLI or agent writes.

Remote control is off unless the owner's passkey answered a challenge this machine made (:func:`new_turn_on`,
then :func:`open_with` once the answer was verified), and then only until ``open_until``. There is no stored
"on": it is derived (:func:`is_on`), so nothing can leave it on past the deadline.

A key the hub lists is **accepted** on its own only when it was added through a request this machine made
(:func:`new_request`) for this machine's node. Any other key is **pending** for ten minutes, waits for
:func:`allow`, and is then dropped — and stays dropped until the person asks again.

A node set up from Remote control is **locked** (``locked``, set once by :func:`set_node`): it serves only the
Remote control conversation, and that only while the window is open (:func:`is_locked_node`). A machine connected
with ``flow connect`` never sets it.

**Devices.** The owner's phone unlocks this machine from afar only when it is on the machine's list of allowed
devices. A device offers its own public key (``core/compute/device_keys``) against a ten-minute device request this
machine made (:func:`new_device_request`, :func:`offer_device`): that only makes it **pending**. It is allowed by
:func:`approve_device`, which only the machine's own routes call -- a person at the machine. The passkey made
through the same request is accepted with it. Removing the last allowed device closes the window.

Nothing here talks to the hub or reads a clock on its own: callers pass the hub's key list and ``now``.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional, TypeVar

from flow_sdk.instances.atomic import locked, read_json, write_json_atomic

STORE_FILE = "remote_control.json"
MACHINE_ID_FILE = "remote_control_machine_id"
REQUEST_TTL = timedelta(minutes=10)
PENDING_TTL = timedelta(minutes=10)
CHALLENGE_TTL = timedelta(minutes=5)
#: How long a turn-on may keep remote control open, in hours. The first is the default the UI selects.
HOURS_OPTIONS = (1, 3, 10, 24)
#: Turn-on challenges kept at once; an older one gives way to a new one.
MAX_CHALLENGES = 8

EXPIRED = "expired"
LOCKED = "locked"

ACCEPTED = "accepted"
PENDING = "pending"

DEVICE_APPROVED = "approved"
DEVICE_PENDING = "pending"
DEVICE_UNKNOWN = "unknown"
#: A device's label is the person's own text (``iPhone · Safari``): kept short.
DEVICE_LABEL_MAX = 80
#: Devices waiting to be approved at once; an older offer gives way to a new one.
MAX_PENDING_DEVICES = 8
#: ``label`` is the name the person gave the device ("Dana's phone"); ``kind`` is what the browser says it is
#: ("Android · Chrome").
DEVICE_FIELDS = ("device_id", "public_key", "label", "kind", "code", "state", "added_at", "expires_at", "request_id")

#: What a key record keeps of the hub's row. ``public_key`` and ``algorithm`` are what a signature is checked with.
#: A record also keeps ``sign_count``: the counter of the last passkey answer this machine verified.
KEY_FIELDS = ("credential_id", "kind", "label", "code", "public_key", "algorithm", "request_id")

T = TypeVar("T")


class NoAcceptedKey(Exception):
    """Remote control cannot be turned on: this machine has accepted no access key."""


class BadHours(ValueError):
    """The window asked for is not one of :data:`HOURS_OPTIONS`."""


class ChallengeGone(Exception):
    """The turn-on challenge is not live: it was used, its five minutes ran out, or it was never made here."""


class DeviceNotApproved(Exception):
    """The device is not on this machine's list of allowed devices (unknown, or still waiting to be approved)."""


class DeviceOfferRefused(Exception):
    """A device's offer is not taken: no live device request of this machine, or a key that is not the device's."""


def store_path() -> Path:
    """This instance's store: Remote control is the instance's, never every instance's on the computer."""
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    return get_instance_settings().instance_dir / STORE_FILE


def machine_id() -> str:
    """The id this instance registers on the hub with: each instance is its own machine there."""
    from flow_sdk.core.compute import hub_node  # noqa: PLC0415
    from flow_sdk.instance_settings import get_instance_settings  # noqa: PLC0415

    return hub_node.machine_id(get_instance_settings().instance_dir / MACHINE_ID_FILE)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat()


def _is_live(expires_at: Any, now: datetime) -> bool:
    try:
        return datetime.fromisoformat(str(expires_at)) > now
    except (ValueError, TypeError):  # TypeError: a stored time without a zone cannot be compared
        return False


# ── the file ─────────────────────────────────────────────────────────────


def _hours(value: Any) -> Optional[int]:
    return value if type(value) is int and value in HOURS_OPTIONS else None


def checked_hours(value: Any) -> int:
    """``value`` when it is one of :data:`HOURS_OPTIONS`. Raises :class:`BadHours` otherwise."""
    if _hours(value) is None:
        raise BadHours(f"hours must be one of {', '.join(map(str, HOURS_OPTIONS))}")
    return value


def _normalized(raw: dict) -> dict:
    """The state in the store's shape. ``on`` is never read from the file: it is derived (:func:`is_on`)."""
    keys = raw.get("keys")
    requests = raw.get("requests")
    dropped = raw.get("dropped")
    challenges = raw.get("challenges")
    open_until = raw.get("open_until")
    last_off = raw.get("last_off")
    devices = raw.get("devices")
    device_requests = raw.get("device_requests")
    return {
        "node_typeid": raw.get("node_typeid") or None,
        "node_name": raw.get("node_name") or None,
        "locked": raw.get("locked") is True,
        "open_until": open_until if isinstance(open_until, str) and open_until else None,
        "hours": _hours(raw.get("hours")),
        "last_off": last_off if last_off in (EXPIRED, LOCKED) else None,
        "challenges": [
            {
                "challenge": c["challenge"],
                "hours": c["hours"],
                "expires_at": c.get("expires_at"),
                # The device a remote unlock was asked for; None for a turn-on made at the machine.
                "device_id": c["device_id"] if isinstance(c.get("device_id"), str) and c["device_id"] else None,
            }
            for c in (challenges if isinstance(challenges, list) else [])
            if isinstance(c, dict) and isinstance(c.get("challenge"), str) and _hours(c.get("hours"))
        ],
        "keys": {k: dict(v) for k, v in keys.items() if isinstance(v, dict)} if isinstance(keys, dict) else {},
        "dropped": [str(c) for c in dropped] if isinstance(dropped, list) else [],
        "requests": {str(k): str(v) for k, v in requests.items()} if isinstance(requests, dict) else {},
        "devices": {
            str(k): {field: v.get(field) for field in DEVICE_FIELDS}
            for k, v in (devices.items() if isinstance(devices, dict) else ())
            if isinstance(v, dict)
            and v.get("device_id") == k
            and isinstance(v.get("public_key"), dict)
            and v.get("state") in (DEVICE_APPROVED, DEVICE_PENDING)
        },
        "device_requests": (
            {str(k): str(v) for k, v in device_requests.items()} if isinstance(device_requests, dict) else {}
        ),
    }


def read_state(path: Path | None = None) -> dict:
    """The stored state; a missing or unreadable file is a machine with no keys and remote control off."""
    return _normalized(read_json(path or store_path()))


def _update(change: Callable[[dict], T], path: Path | None, now: datetime | None = None) -> tuple[T, dict]:
    """One locked read-modify-write. Answers ``(what the change answered, the state as written)``."""
    path = path or store_path()
    with locked(path.with_name(path.name + ".lock")):
        state = read_state(path)
        result = change(state)
        _settle(state, now or utc_now())
        write_json_atomic(path, state)
    return result, state


def _device_live(device: dict, now: datetime) -> bool:
    """On the list, or offered and its ten minutes not over."""
    return device.get("state") == DEVICE_APPROVED or _is_live(device.get("expires_at"), now)


def _accepted(state: dict) -> list[dict]:
    return [key for key in state["keys"].values() if key.get("state") == ACCEPTED]


def _settle(state: dict, now: datetime) -> None:
    """The invariants of every write: no accepted key, no remote control; and only live challenges are kept."""
    state["challenges"] = [c for c in state["challenges"] if _is_live(c.get("expires_at"), now)][-MAX_CHALLENGES:]
    state["device_requests"] = {rid: exp for rid, exp in state["device_requests"].items() if _is_live(exp, now)}
    state["devices"] = {
        device_id: device
        for device_id, device in state["devices"].items()
        if _device_live(device, now)
    }
    if not _accepted(state):
        state["open_until"] = None
        state["last_off"] = None
        state["challenges"] = []


# ── keys ─────────────────────────────────────────────────────────────────


def _key_record(source: dict) -> dict:
    return {field: source.get(field) for field in KEY_FIELDS}


def _sign_count(key: dict) -> int:
    count = key.get("sign_count")
    return count if type(count) is int and count >= 0 else 0


def set_machine_access_key(record: dict, *, now: datetime | None = None, path: Path | None = None) -> dict:
    """Accept ``record`` (``credential_id`` required) as an access key of this machine. Answers the stored record."""
    credential_id = str(record.get("credential_id") or "")
    if not credential_id:
        raise ValueError("an access key needs a credential_id")
    stored = {
        **_key_record(record),
        "credential_id": credential_id,
        "state": ACCEPTED,
        "accepted_at": _iso(now or utc_now()),
        "expires_at": None,
        "sign_count": _sign_count(record),
    }

    def change(state: dict) -> dict:
        state["keys"][credential_id] = stored
        if credential_id in state["dropped"]:
            state["dropped"].remove(credential_id)
        return stored

    return _update(change, path, now)[0]


def machine_access_keys(path: Path | None = None) -> list[dict]:
    """The keys this machine accepted, oldest first."""
    return sorted(_accepted(read_state(path)), key=lambda key: str(key.get("accepted_at") or ""))


def remove_machine_access_key(credential_id: str, *, now: datetime | None = None, path: Path | None = None) -> bool:
    """:func:`remove`, answering whether there was such a key."""
    return remove(credential_id, now=now, path=path) is not None


def remove(credential_id: str, *, now: datetime | None = None, path: Path | None = None) -> dict | None:
    """Forget a key (accepted or pending). The last accepted key going turns remote control off.

    The request it came in through is forgotten with it, so while the hub still lists the key it can only
    come back as pending — never accepted on its own a second time. Answers the new state, None for no such key.
    """

    def change(state: dict) -> bool:
        key = state["keys"].pop(credential_id, None)
        if key is None:
            return False
        state["requests"].pop(str(key.get("request_id") or ""), None)
        if credential_id not in state["dropped"]:
            state["dropped"].append(credential_id)
        return True

    removed, state = _update(change, path, now)
    return state if removed else None


def allow(credential_id: str, *, now: datetime | None = None, path: Path | None = None) -> dict | None:
    """Accept a pending key. Answers the new state; None for no such pending key, or one whose ten minutes ran out."""
    now = now or utc_now()

    def change(state: dict) -> bool:
        key = state["keys"].get(credential_id)
        if not key or key.get("state") != PENDING or not _is_live(key.get("expires_at"), now):
            return False
        key.update(state=ACCEPTED, accepted_at=_iso(now), expires_at=None)
        return True

    allowed, state = _update(change, path, now)
    return state if allowed else None


# ── the window and the node ──────────────────────────────────────────────


def is_on(state: dict, now: datetime) -> bool:
    """Remote control is on only while ``now`` is before ``open_until``, and only with an accepted key."""
    return bool(_accepted(state)) and _is_live(state["open_until"], now)


def live_challenges(state: dict, now: datetime) -> list[str]:
    """The turn-on challenges a passkey answer may still be for."""
    return [c["challenge"] for c in state["challenges"] if _is_live(c.get("expires_at"), now)]


def new_turn_on(hours: Any, now: datetime, *, device_id: str | None = None, path: Path | None = None) -> dict:
    """A five-minute, single-use challenge for turning remote control on: ``{challenge, hours, expires_at}``.

    ``challenge`` is 32 random bytes, base64url. Raises :class:`BadHours` for hours outside
    :data:`HOURS_OPTIONS`, and :class:`NoAcceptedKey` (in the same write) when there is no key to answer it.

    ``device_id`` is the device a REMOTE unlock is asked for: the challenge is then that device's alone, and
    :class:`DeviceNotApproved` is raised (in the same write) unless it is on the list. None is a turn-on made at
    the machine, which needs no device.
    """
    made = {
        "challenge": secrets.token_urlsafe(32),
        "hours": checked_hours(hours),
        "expires_at": _iso(now + CHALLENGE_TTL),
    }

    def change(state: dict) -> dict:
        if device_id is not None and device_state(state, device_id, now) != DEVICE_APPROVED:
            raise DeviceNotApproved("device_not_approved")
        if not _accepted(state):
            raise NoAcceptedKey("add an access key first")
        state["challenges"].append({**made, "device_id": device_id})
        return made

    return _update(change, path, now)[0]


def open_with(
    challenge: str,
    now: datetime,
    *,
    credential_id: str,
    sign_count: int | None = None,
    device_id: str | None = None,
    path: Path | None = None,
) -> dict:
    """Use up a live challenge and open remote control for its hours. Answers the new state.

    Call it only after the passkey answer to ``challenge`` was verified. ``credential_id`` is the accepted key
    that answered; its ``sign_count`` is stored with the same write. Raises :class:`ChallengeGone` when the
    challenge is not live (so one answer opens once), :class:`NoAcceptedKey` when that key is no longer accepted.

    ``device_id`` is the device a REMOTE unlock came from (its signature over ``challenge`` already verified):
    the challenge must be the one made for it and the device must still be on the list, else
    :class:`DeviceNotApproved` -- and the challenge is not used up. None is the machine's own confirm.
    """

    def change(state: dict) -> None:
        found = next(
            (c for c in state["challenges"] if c["challenge"] == challenge and _is_live(c.get("expires_at"), now)),
            None,
        )
        if found is None:
            raise ChallengeGone("this request expired, turn on again")
        if device_id is not None and (
            found.get("device_id") != device_id or device_state(state, device_id, now) != DEVICE_APPROVED
        ):
            raise DeviceNotApproved("device_not_approved")
        key = state["keys"].get(credential_id)
        if not key or key.get("state") != ACCEPTED:
            raise NoAcceptedKey("the key that answered is not accepted on this machine")
        if sign_count is not None:
            key["sign_count"] = sign_count
        state["challenges"].remove(found)
        state.update(open_until=_iso(now + timedelta(hours=found["hours"])), hours=found["hours"], last_off=None)

    return _update(change, path, now)[1]


def lock(now: datetime, *, path: Path | None = None) -> dict:
    """Turn remote control off at once, and forget every unanswered turn-on. Answers the new state."""

    def change(state: dict) -> None:
        if state["open_until"]:
            state["last_off"] = LOCKED if is_on(state, now) else EXPIRED
        state["open_until"] = None
        state["challenges"] = []

    return _update(change, path, now)[1]


def expire_if_due(now: datetime, *, path: Path | None = None) -> tuple[dict, bool]:
    """Record that the window ran out. Answers ``(the state, expired)``.

    ``expired`` is true exactly once per window: for the call that turned it off.
    """
    state = read_state(path)
    if not _due(state, now):  # the common case writes nothing
        return state, False

    def change(state: dict) -> bool:
        if not _due(state, now):
            return False
        state.update(open_until=None, last_off=EXPIRED)
        return True

    expired, state = _update(change, path, now)
    return state, expired


def _due(state: dict, now: datetime) -> bool:
    return bool(state["open_until"]) and not _is_live(state["open_until"], now)


def is_locked_node(state: dict) -> bool:
    """This machine's node was set up from Remote control: it takes no privileged access but the Remote control
    conversation, and that only while :func:`is_on`."""
    return state.get("locked") is True


_locked_seen: dict[str, tuple[tuple[int, int] | None, bool]] = {}


def this_machine_locked(path: Path | None = None) -> bool:
    """Whether this machine's node was set up from Remote control. Reads the store only when the file changed;
    an unreadable store is a machine that is not set up."""
    path = path or store_path()
    try:
        stat = path.stat()
        stamp: tuple[int, int] | None = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        stamp = None
    seen = _locked_seen.get(str(path))
    if seen is not None and seen[0] == stamp:
        return seen[1]
    try:
        locked = stamp is not None and is_locked_node(read_state(path))
    except Exception:  # noqa: BLE001 — unreadable: not set up
        locked = False
    _locked_seen[str(path)] = (stamp, locked)
    return locked


def set_node(node_typeid: str, node_name: str | None, *, locked: bool = False, path: Path | None = None) -> None:
    """Remember the hub node that stands for this machine. ``locked`` marks it a Remote control node; it is only
    ever set here, never cleared."""

    def change(state: dict) -> None:
        state["node_typeid"] = node_typeid
        state["node_name"] = node_name or None
        if locked:
            state["locked"] = True

    _update(change, path)


# ── requests ─────────────────────────────────────────────────────────────


def new_request(*, now: datetime | None = None, path: Path | None = None) -> dict:
    """A ten-minute request id for adding a key from this machine: ``{id, expires_at}``.

    Asking again also lifts the drop on keys whose ten minutes ran out, so they are offered once more.
    """
    now = now or utc_now()
    request = {"id": secrets.token_urlsafe(24), "expires_at": _iso(now + REQUEST_TTL)}

    def change(state: dict) -> dict:
        state["requests"] = {rid: exp for rid, exp in state["requests"].items() if _is_live(exp, now)}
        state["requests"][request["id"]] = request["expires_at"]
        state["dropped"] = []
        return request

    return _update(change, path, now)[0]


# ── devices ──────────────────────────────────────────────────────────────


def device_state(state: dict, device_id: Any, now: datetime) -> str:
    """``approved``, ``pending`` (offered, its ten minutes not over) or ``unknown``."""
    device = state["devices"].get(device_id) if isinstance(device_id, str) else None
    if not device or not _device_live(device, now):
        return DEVICE_UNKNOWN
    return DEVICE_APPROVED if device.get("state") == DEVICE_APPROVED else DEVICE_PENDING


def approved_devices(state: dict) -> list[dict]:
    """The devices allowed to unlock this machine from afar, oldest first."""
    allowed = [device for device in state["devices"].values() if device.get("state") == DEVICE_APPROVED]
    return sorted(allowed, key=lambda device: str(device.get("added_at") or ""))


def new_device_request(*, now: datetime | None = None, path: Path | None = None) -> dict:
    """A ten-minute request id for adding a device from this machine: ``{id, expires_at}``.

    It is NOT a key request: the passkey made through it is accepted only when the device is approved.
    """
    now = now or utc_now()
    request = {"id": secrets.token_urlsafe(24), "expires_at": _iso(now + REQUEST_TTL)}

    def change(state: dict) -> dict:
        state["device_requests"][request["id"]] = request["expires_at"]
        return request

    return _update(change, path, now)[0]


def offer_device(
    request_id: Any,
    device_id: Any,
    public_key: Any,
    label: Any = None,
    kind: Any = None,
    *,
    now: datetime | None = None,
    path: Path | None = None,
) -> dict:
    """Take a device's offer against a live device request of this machine. Answers the stored device record.

    The device becomes PENDING, never more: only :func:`approve_device` allows it. ``public_key`` must be a P-256
    public JWK that hashes to ``device_id``. A new offer for the same request replaces the one waiting; a device
    already on the list stays on it. Raises :class:`DeviceOfferRefused` otherwise, and nothing is stored.
    """
    from flow_sdk.core.compute import device_keys  # noqa: PLC0415

    now = now or utc_now()
    jwk = device_keys.public_jwk(public_key)
    if jwk is None:
        raise DeviceOfferRefused("public_key: a P-256 public key (JWK)")
    if not isinstance(device_id, str) or not device_id or device_keys.device_id_of(jwk) != device_id:
        raise DeviceOfferRefused("device_id is not this key's")
    code = device_keys.code_of(jwk)
    label, kind = (" ".join(str(text or "").split())[:DEVICE_LABEL_MAX] or None for text in (label, kind))

    def change(state: dict) -> dict:
        expires_at = state["device_requests"].get(request_id) if isinstance(request_id, str) else None
        if not _is_live(expires_at, now):
            raise DeviceOfferRefused("no such device request on this machine")
        known = state["devices"].get(device_id)
        if known and known.get("state") == DEVICE_APPROVED:
            return known
        waiting = {
            did: device
            for did, device in state["devices"].items()
            if device.get("state") == DEVICE_PENDING and device.get("request_id") != request_id
        }
        approved = {did: device for did, device in state["devices"].items() if device.get("state") == DEVICE_APPROVED}
        made = {
            "device_id": device_id,
            "public_key": jwk,
            "label": label,
            "kind": kind,
            "code": code,
            "state": DEVICE_PENDING,
            "added_at": None,
            "expires_at": expires_at,
            "request_id": request_id,
        }
        kept = dict(list(waiting.items())[-(MAX_PENDING_DEVICES - 1) :])
        state["devices"] = {**approved, **kept, device_id: made}
        return made

    return _update(change, path, now)[0]


def approve_device(device_id: str, *, now: datetime | None = None, path: Path | None = None) -> dict | None:
    """Put a pending device on the list. Answers the new state; None for no such device waiting.

    Called by the machine's own routes only: nothing the hub sends leads here. The device request is used up as a
    KEY request, so the passkey the device made through it is accepted too: one already seen (pending) at once,
    one the hub lists later by the accept rule (:func:`accept_hub_keys`).
    """
    now = now or utc_now()

    def change(state: dict) -> bool:
        device = state["devices"].get(device_id)
        if not device or device.get("state") != DEVICE_PENDING or not _device_live(device, now):
            return False
        request_id = str(device.get("request_id") or "")
        expires_at = state["device_requests"].pop(request_id, None)
        device.update(state=DEVICE_APPROVED, added_at=_iso(now), expires_at=None)
        taken = False
        for key in state["keys"].values():
            if key.get("state") == PENDING and request_id and key.get("request_id") == request_id:
                if _is_live(key.get("expires_at"), now):
                    key.update(state=ACCEPTED, accepted_at=_iso(now), expires_at=None)
                    taken = True
        if request_id and not taken and _is_live(expires_at, now):
            state["requests"][request_id] = expires_at
        return True

    approved, state = _update(change, path, now)
    return state if approved else None


def deny_device(device_id: str, *, now: datetime | None = None, path: Path | None = None) -> dict | None:
    """Drop a pending device and the request it came through. Answers the new state; None for no such device."""

    def change(state: dict) -> bool:
        device = state["devices"].get(device_id)
        if not device or device.get("state") != DEVICE_PENDING:
            return False
        del state["devices"][device_id]
        state["device_requests"].pop(str(device.get("request_id") or ""), None)
        return True

    denied, state = _update(change, path, now)
    return state if denied else None


def remove_device(device_id: str, *, now: datetime | None = None, path: Path | None = None) -> dict | None:
    """Take a device off the list (or drop one waiting). Answers the new state; None for no such device.

    The last allowed device going closes the window and forgets every unanswered turn-on: nobody is left to
    unlock from afar, and the machine stays locked.
    """
    now = now or utc_now()

    def change(state: dict) -> bool:
        device = state["devices"].pop(device_id, None)
        if device is None:
            return False
        state["device_requests"].pop(str(device.get("request_id") or ""), None)
        state["challenges"] = [c for c in state["challenges"] if c.get("device_id") != device_id]
        if device.get("state") == DEVICE_APPROVED and not approved_devices(state):
            if state["open_until"]:
                state["last_off"] = LOCKED if is_on(state, now) else EXPIRED
            state["open_until"] = None
            state["challenges"] = []
        return True

    removed, state = _update(change, path, now)
    return state if removed else None


# ── the accept rule ──────────────────────────────────────────────────────


def accept_hub_keys(state: dict, hub_keys: list[dict], node_typeid: str | None, now: datetime) -> dict:
    """The next state given the hub's key list. Pure: nothing is read or written.

    * a stored key the hub no longer lists is removed;
    * a pending key past its ten minutes is dropped, and not offered again until :func:`new_request`;
    * a new key is accepted when it names a live request of this machine AND this machine's node — the request
      is used up by it; any other new key is pending for ten minutes.
    """
    state = _normalized(state)
    listed = {str(key["credential_id"]): key for key in hub_keys if isinstance(key, dict) and key.get("credential_id")}
    requests = {rid: exp for rid, exp in state["requests"].items() if _is_live(exp, now)}
    dropped = [cid for cid in state["dropped"] if cid in listed]
    keys: dict[str, dict] = {}
    for credential_id, key in state["keys"].items():
        if credential_id not in listed:
            continue
        if key.get("state") == PENDING and not _is_live(key.get("expires_at"), now):
            dropped.append(credential_id)
            continue
        hub_key = listed[credential_id]
        keys[credential_id] = {**key, "label": hub_key.get("label"), "code": hub_key.get("code")}
    for credential_id, hub_key in listed.items():
        if credential_id in keys or credential_id in dropped:
            continue
        request_id = str(hub_key.get("request_id") or "")
        own = bool(node_typeid) and hub_key.get("request_node") == node_typeid and request_id in requests
        if own:
            del requests[request_id]
            keys[credential_id] = {
                **_key_record(hub_key), "state": ACCEPTED, "accepted_at": _iso(now), "expires_at": None,
                "sign_count": 0,
            }  # fmt: skip
        else:
            keys[credential_id] = {
                **_key_record(hub_key), "state": PENDING, "accepted_at": None, "expires_at": _iso(now + PENDING_TTL),
                "sign_count": 0,
            }  # fmt: skip
    state.update(keys=keys, dropped=dropped, requests=requests)
    _settle(state, now)
    return state


def apply_hub_keys(hub_keys: list[dict], node_typeid: str | None, now: datetime, *, path: Path | None = None) -> dict:
    """Apply :func:`accept_hub_keys` to the store in one locked write. Answers the new state."""

    def change(state: dict) -> None:
        state.update(accept_hub_keys(state, hub_keys, node_typeid, now))

    return _update(change, path, now)[1]


# ── what the UI is told ──────────────────────────────────────────────────


def accepted_count(state: dict) -> int:
    return len(_accepted(state))


def machine_name(state: dict, hostname: str | None = None) -> str:
    """What this machine is called: the name its node carries on the hub (without the "@"), else the host's."""
    if hostname is None:
        import platform  # noqa: PLC0415

        hostname = platform.node().split(".")[0] or "my-machine"
    return (state["node_name"] or "").lstrip("@") or hostname


def status_view(state: dict, *, reason: Optional[str], hostname: str | None = None, now: datetime) -> dict:
    """The ``Status`` the local routes answer. ``reason`` is why remote control is unavailable here, or None.

    A window whose deadline passed reads as off and expired here, whether or not :func:`expire_if_due` ran yet.
    """
    on = is_on(state, now)
    ran_out = _due(state, now)
    keys = [
        {
            "credential_id": key.get("credential_id"),
            "label": key.get("label"),
            "code": key.get("code"),
            "kind": key.get("kind"),
            "state": key.get("state"),
            "accepted_at": key.get("accepted_at"),
            "expires_at": key.get("expires_at"),
        }
        for key in state["keys"].values()
        if key.get("state") == ACCEPTED or _is_live(key.get("expires_at"), now)
    ]
    keys.sort(key=lambda key: (key["state"] != ACCEPTED, str(key["accepted_at"] or key["expires_at"] or "")))
    live = sorted((exp, rid) for rid, exp in state["requests"].items() if _is_live(exp, now))
    devices = [
        {
            "device_id": device.get("device_id"),
            "label": device.get("label"),
            "kind": device.get("kind"),
            "code": device.get("code"),
            "state": device.get("state"),
            "added_at": device.get("added_at"),
        }
        for device in state["devices"].values()
        if _device_live(device, now)
    ]
    devices.sort(key=lambda device: (device["state"] != DEVICE_APPROVED, str(device["added_at"] or "")))
    live_devices = sorted((exp, rid) for rid, exp in state["device_requests"].items() if _is_live(exp, now))
    return {
        "available": reason is None,
        "reason": reason,
        "on": on,
        "open_until": state["open_until"] if on else None,
        "hours": state["hours"],
        "last_off": EXPIRED if ran_out else state["last_off"],
        "hours_options": list(HOURS_OPTIONS),
        "node_typeid": state["node_typeid"],
        "machine_name": machine_name(state, hostname),
        "keys": keys,
        "request": {"id": live[-1][1], "expires_at": live[-1][0]} if live else None,
        "locked_node": is_locked_node(state),
        "devices": devices,
        "device_request": ({"id": live_devices[-1][1], "expires_at": live_devices[-1][0]} if live_devices else None),
    }

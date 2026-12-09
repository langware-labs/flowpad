"""Live-session settings that travel between tiers."""

from typing import ClassVar, Optional

from flow_sdk.schema.data_spec.spec import DataSpec


class SessionStartSettings(DataSpec, frozen=True):
    """Settings the guest proposes on the prompt that OPENS a session.

    Rides the starting prompt's ``remote_worker_session-<id>`` carrier as
    ``prompt_preview = {"session_start": {...}}`` — a hub-known Attachment
    field, so it survives the hub round-trip untouched. The host adopts it
    fill-only; afterwards the session's own ``reply_policy`` is authoritative.
    """

    spec_kind: ClassVar[str] = "session.start"

    reply_policy: str = "auto"
    # 1 = a prompt request (the host ends the session after one answered
    # prompt); None = a live session, no limit.
    prompt_limit: Optional[int] = None
    # The kinds of turn the guest asks to run (``TurnKind`` values). None = prompts
    # only, which is also what a peer that predates the field sends.
    turn_kinds: Optional[list[str]] = None
    # Hours the request waits for Approve (the guest's preference).
    invite_valid_hours: Optional[int] = None

"""Where a message channel's hub claims hand their messages, and who answers them — pure reads over claim dicts,
split out of ``data_source.py``. The hub calls that fetch the claims stay with ``DataSource``."""

from __future__ import annotations

from typing import Optional


def _claims_for(claims: list[dict], source_id: str) -> list[dict]:
    """The claims that deliver to the channel ``source_id`` (one per place it is delivered to), oldest first."""
    found = [c for c in claims if str((c.get("target") or {}).get("data_source_id") or "") == source_id]
    return sorted(found, key=lambda c: (float(c.get("proven_at") or 0), str(c.get("id") or "")))


#: What a cloud route place is named by on the hub: its machine, or a private deployment (it has none of its own).
_CLOUD_PLACE = ("node_typeid", "deployment_typeid")


def _place_of(claim: dict, places: list[dict], instance: str) -> Optional[dict]:
    """The route place ``claim`` delivers to (``this`` computer, or the cloud place it targets), or None
    when it is none of them (another computer, nowhere yet)."""
    if _routed(claim, instance) == "this":
        return next((p for p in places if p["key"] == "this"), None)
    target = claim.get("target") or {}
    # Its deployment first, as the hub delivers it: that deployment's machine now. The machine it named may be gone.
    placed = str(target.get("deployment_typeid") or "").removeprefix("deployment-")
    node = target.get("node_typeid")
    return next((p for p in places if placed and p["key"] == placed), None) or next(
        (p for p in places if node and p.get("node_typeid") == node), None
    )


def answered_by(source) -> str:
    """Who answers a message source's messages: a ``deployment`` (it has an answer place), an ``agent``
    (an Agent owns it), or ``nobody`` (a person's own channel — they read and answer it themselves)."""
    owner = str(getattr(source, "owner", "") or "")  # a TypeId on the row
    return (
        "deployment" if getattr(source, "answer_place", None) else "agent" if owner.startswith("agent-") else "nobody"
    )


def _channel_row(claim: Optional[dict], instance: str, source=None, *, by_hub: bool = False) -> dict:
    """One MessageChannel row: the source here (if any), the claim that delivers to it, and who answers it."""
    return {
        "source_id": str(getattr(source, "id", "") or ""),
        "name": str((source.name or source.provider) if source is not None else (claim or {}).get("name") or ""),
        "provider": str(getattr(source, "provider", "") or ""),
        "channel": str(getattr(source, "channel", "") or (claim or {}).get("provider") or ""),
        "claim": claim,
        "routed": _routed(claim, instance, by_hub=by_hub),
        "answered_by": "" if source is None else answered_by(source),
    }


def _parent_rank(claim: dict, instance: str) -> tuple:
    """Which of several claims a part (a group) chains under: the one the vendor's deliveries reach first — routed
    HERE, then routed anywhere at all (a claim left with no target delivers nothing, so a part under it would never
    be reached) — then the oldest."""
    routed = _routed(claim, instance)
    return (
        routed != "this",
        routed in ("nowhere", "polls"),
        float(claim.get("proven_at") or 0),
        str(claim.get("id") or ""),
    )


def _routed(claim: Optional[dict], instance: str, *, by_hub: bool = False) -> str:
    """Where a claim hands its messages, from this instance's point of view."""
    if claim is None:
        return "unclaimed" if by_hub else "polls"
    target = claim.get("target") or {}
    kind = target.get("kind")
    if kind == "desktop":
        return "this" if target.get("instance_id") == instance else "instance"
    if kind == "node":
        return "node"
    return "nowhere"

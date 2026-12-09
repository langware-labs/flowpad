"""Check a timeline chart folder before it is shown.

Usage: python3 -I check_timeline.py <chart folder> [<chart folder> ...]

Checks each folder's timeline.json against chartit.timeline: a valid `start`, unique lane ids, known kinds
and statuses, every event on a lane that exists, every time readable and not before the start, `seconds`
not negative, every phase ending after it begins, every status with a `note`, and no unknown fields (the
editor owns the look). Warns on a label past 28 characters, past 8 lanes and past 300 events. Prints one
JSON line per folder and exits 1 when any folder has an error. Standard library only.
"""

import json
import re
import sys
from datetime import datetime
from pathlib import Path

# Mirrors the chartit.timeline* data_schema kinds (schema/…/data_schema/chartit/) — keep them in step.
LANE_KINDS = {"person", "agent", "tool", "model", "system"}
EVENT_KINDS = {"action", "reply", "work", "wait", "milestone"}
STATUSES = {"problem", "slow"}
FIELDS = {
    "chart": {"title", "start", "lanes", "phases", "events"},
    "lane": {"id", "label", "kind", "note"},
    "phase": {"label", "from", "to", "note"},
    "event": {"at", "lane", "label", "kind", "seconds", "status", "note"},
}
MAX_LABEL, MAX_LANES, MAX_EVENTS = 28, 8, 300
CLOCK = re.compile(r"^(?:(\d+):)?(\d{1,2}):(\d{2}(?:\.\d+)?)$")


def parse_start(value: object) -> datetime:
    """The chart's start: an ISO date-time with its offset."""
    if not isinstance(value, str):
        raise ValueError("start must be an ISO date-time")
    start = datetime.fromisoformat(value)
    if start.tzinfo is None:
        raise ValueError("start needs its offset (e.g. +00:00)")
    return start


def seconds_from(value: object, start: datetime) -> float:
    """A time as seconds from the start: `M:SS`, `H:MM:SS` or a full ISO date-time."""
    if not isinstance(value, str):
        raise ValueError(f"{value!r} is not a time")
    m = CLOCK.match(value.strip())
    if m:
        h, mm, ss = m.groups()
        return int(h or 0) * 3600 + int(mm) * 60 + float(ss)
    at = datetime.fromisoformat(value)
    if at.tzinfo is None:
        raise ValueError(f"{value!r} needs its offset")
    return (at - start).total_seconds()


def check(folder: Path) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    try:
        data = json.loads((folder / "timeline.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return {"chart": str(folder), "ok": False, "errors": [f"timeline.json: {e}"], "warnings": []}

    def extra(kind: str, obj: dict, at: str) -> None:
        for key in sorted(set(obj) - FIELDS[kind]):
            errors.append(f"{at}: unknown field '{key}' (the editor owns the look)")

    def label(obj: dict, at: str) -> None:
        if not isinstance(obj.get("label"), str) or not obj["label"].strip():
            errors.append(f"{at}: needs a label")
        elif len(obj["label"]) > MAX_LABEL:
            warnings.append(f"{at}: label past {MAX_LABEL} characters; put the detail in note")

    extra("chart", data, "chart")
    try:
        start = parse_start(data.get("start"))
    except ValueError as e:
        return {"chart": str(folder), "ok": False, "errors": [f"chart: {e}"], "warnings": []}

    lanes = data.get("lanes") or []
    ids: set[str] = set()
    for i, lane in enumerate(lanes):
        at = f"lanes[{i}]"
        extra("lane", lane, at)
        label(lane, at)
        if lane.get("id") in ids:
            errors.append(f"{at}: id '{lane.get('id')}' is used twice")
        ids.add(lane.get("id"))
        if lane.get("kind") is not None and lane["kind"] not in LANE_KINDS:
            errors.append(f"{at}: kind '{lane['kind']}' is not one of {sorted(LANE_KINDS)}")
    if not lanes:
        errors.append("chart: no lanes")
    if len(lanes) > MAX_LANES:
        warnings.append(f"chart: {len(lanes)} lanes, past {MAX_LANES}")

    for i, phase in enumerate(data.get("phases") or []):
        at = f"phases[{i}]"
        extra("phase", phase, at)
        label(phase, at)
        try:
            if seconds_from(phase.get("to"), start) <= seconds_from(phase.get("from"), start):
                errors.append(f"{at}: ends before it begins")
        except ValueError as e:
            errors.append(f"{at}: {e}")

    events = data.get("events") or []
    for i, ev in enumerate(events):
        at = f"events[{i}]"
        extra("event", ev, at)
        label(ev, at)
        if ev.get("lane") not in ids:
            errors.append(f"{at}: lane '{ev.get('lane')}' is not a lane")
        try:
            if seconds_from(ev.get("at"), start) < 0:
                errors.append(f"{at}: before the start")
        except ValueError as e:
            errors.append(f"{at}: {e}")
        if ev.get("kind") is not None and ev["kind"] not in EVENT_KINDS:
            errors.append(f"{at}: kind '{ev['kind']}' is not one of {sorted(EVENT_KINDS)}")
        if ev.get("seconds") is not None and (not isinstance(ev["seconds"], (int, float)) or ev["seconds"] < 0):
            errors.append(f"{at}: seconds must be a number, 0 or more")
        if ev.get("status") is not None:
            if ev["status"] not in STATUSES:
                errors.append(f"{at}: status '{ev['status']}' is not one of {sorted(STATUSES)}")
            if not (ev.get("note") or "").strip():
                errors.append(f"{at}: a status needs a note saying why, with its evidence")
    if not events:
        errors.append("chart: no events")
    if len(events) > MAX_EVENTS:
        warnings.append(f"chart: {len(events)} events, past {MAX_EVENTS}; split it by stage")
    return {"chart": str(folder), "ok": not errors, "errors": errors, "warnings": warnings}


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__.splitlines()[2])
        return 2
    bad = False
    for arg in argv:
        out = check(Path(arg).resolve())
        bad = bad or not out["ok"]
        print(json.dumps(out, ensure_ascii=False))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

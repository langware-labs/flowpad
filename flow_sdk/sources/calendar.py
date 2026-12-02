"""Calendar invites over mail (iTIP, RFC 5546): read a ``METHOD:REQUEST`` and write its ``METHOD:REPLY``.

An invite is a ``text/calendar`` part of a message; answering it is a mail to the organizer carrying a
``METHOD:REPLY`` that repeats the event's identity (UID, SEQUENCE, ORGANIZER, times) and states one
attendee's PARTSTAT. Calendar servers (Google, Outlook) apply it on arrival, so the protocol is the
channel's mail, not a calendar API: a mail source only sends what ``reply_ics`` writes (``InviteAnswering``).
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import ClassVar, Literal, Optional

from flow_sdk.schema.data_spec.spec import DataSpec
from flow_sdk.sources.charsets import decode_text

Answer = Literal["accepted", "declined", "tentative"]
ANSWERS: tuple[Answer, ...] = ("accepted", "declined", "tentative")

#: The event lines a reply repeats verbatim, so the organizer's server finds the event and occurrence.
_KEPT = ("UID", "SEQUENCE", "ORGANIZER", "DTSTART", "DTEND", "RECURRENCE-ID", "SUMMARY")


class CalendarInvite(DataSpec):
    """One event of a calendar message: who organizes it, who is asked, and the lines a reply repeats."""

    spec_kind: ClassVar[str] = "calendar.invite"

    method: str = ""
    uid: str = ""
    organizer: str = ""
    summary: str = ""
    #: Address → PARTSTAT, lower-cased (``needs-action``, ``accepted``, ``declined``, ``tentative``).
    attendees: dict[str, str] = {}
    #: The ``_KEPT`` content lines, unfolded and as written (parameters such as TZID included).
    lines: tuple[str, ...] = ()
    #: The VTIMEZONE components, verbatim: a reply naming a TZID carries its definition (RFC 5545 3.6.5).
    timezones: tuple[str, ...] = ()


def _address(value: str) -> str:
    return re.sub(r"^mailto:", "", value.strip(), flags=re.IGNORECASE).strip().lower()


def _split(line: str) -> tuple[str, str, str]:
    """``(NAME, ;params, value)`` of a content line; a quoted parameter may hold ``:``."""
    head, value, quoted = "", "", False
    for index, char in enumerate(line):
        if char == '"':
            quoted = not quoted
        elif char == ":" and not quoted:
            head, value = line[:index], line[index + 1:]
            break
    name, _, params = head.partition(";")
    return name.upper(), params, value


def _param(params: str, key: str) -> str:
    match = re.search(rf'(?:^|;){key}=("[^"]*"|[^;]*)', params, re.IGNORECASE)
    return match.group(1).strip('"') if match else ""


def parse_invite(data: bytes, charset: Optional[str] = None) -> Optional[CalendarInvite]:
    """The first event of a calendar body, or None when it holds none."""
    text = re.sub(r"\r?\n[ \t]", "", decode_text(data, charset or "utf-8"))
    method, event, zones, zone = "", None, [], None
    for line in text.splitlines():
        name, params, value = _split(line)
        if zone is not None:
            zone.append(line)
            if name == "END" and value.strip().upper() == "VTIMEZONE":
                zones.append("\r\n".join(zone))
                zone = None
            continue
        if name == "BEGIN" and value.strip().upper() == "VTIMEZONE":
            zone = [line]
        elif name == "METHOD" and not method:
            method = value.strip().upper()
        elif name == "BEGIN" and value.strip().upper() == "VEVENT" and event is None:
            event = {"lines": [], "attendees": {}, "organizer": "", "uid": "", "summary": ""}
        elif event is not None and name == "END" and value.strip().upper() == "VEVENT":
            break
        elif event is not None and name in ("BEGIN", "END"):
            continue  # a VALARM inside the event: none of its lines are the event's
        elif event is not None:
            if name in _KEPT:
                event["lines"].append(line)
            if name == "ATTENDEE":
                event["attendees"][_address(value)] = (_param(params, "PARTSTAT") or "NEEDS-ACTION").lower()
            elif name == "ORGANIZER":
                event["organizer"] = _address(value)
            elif name == "UID":
                event["uid"] = value.strip()
            elif name == "SUMMARY":
                event["summary"] = value.replace("\\,", ",").replace("\\;", ";").replace("\\n", "\n").strip()
    if event is None or not event["uid"]:
        return None
    return CalendarInvite(
        method=method, uid=event["uid"], organizer=event["organizer"], summary=event["summary"],
        attendees=event["attendees"], lines=tuple(event["lines"]), timezones=tuple(zones),
    )


def reply_ics(invite: CalendarInvite, attendee: str, answer: Answer) -> str:
    """The ``METHOD:REPLY`` body that tells ``invite``'s organizer ``attendee``'s answer."""
    if answer not in ANSWERS:
        raise ValueError(f"an invite is answered with one of {', '.join(ANSWERS)}, not {answer!r}")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR", "PRODID:-//Flowpad//Invite reply//EN", "VERSION:2.0", "METHOD:REPLY", *invite.timezones, "BEGIN:VEVENT",
        *invite.lines, f"DTSTAMP:{stamp}", f"ATTENDEE;PARTSTAT={answer.upper()}:mailto:{attendee}",
        "END:VEVENT", "END:VCALENDAR",
    ]
    return "\r\n".join(lines) + "\r\n"


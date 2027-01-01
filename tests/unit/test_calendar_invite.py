"""Calendar invites over mail: reading a REQUEST and writing the iTIP REPLY that answers it."""
from __future__ import annotations

import pytest

from flow_sdk.sources.calendar import parse_invite, reply_ics

# Outlook's shape: the zone first (with its own DTSTART), a folded UID, a Hebrew summary.
OUTLOOK = (
    "BEGIN:VCALENDAR\r\nMETHOD:REQUEST\r\nBEGIN:VTIMEZONE\r\nTZID:Israel Standard Time\r\nBEGIN:STANDARD\r\n"
    "DTSTART:16010101T020000\r\nTZOFFSETFROM:+0300\r\nTZOFFSETTO:+0200\r\nEND:STANDARD\r\nEND:VTIMEZONE\r\n"
    "BEGIN:VEVENT\r\nORGANIZER;CN=\"Farbstein, Itay\":mailto:itay@example.com\r\n"
    "ATTENDEE;ROLE=REQ-PARTICIPANT;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:Eran@Example.com\r\n"
    "UID:040000008200E00074C5B7101A82E0080000\r\n 00005D8EDDA1\r\nSUMMARY;LANGUAGE=he-IL:ערן - איתי\r\n"
    "DTSTART;TZID=Israel Standard Time:20261202T143000\r\nDTEND;TZID=Israel Standard Time:20261202T150000\r\n"
    "SEQUENCE:1\r\nBEGIN:VALARM\r\nTRIGGER:-PT15M\r\nEND:VALARM\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
).encode()


def test_an_outlook_request_reads_as_its_event_not_its_zone():
    invite = parse_invite(OUTLOOK)
    assert (invite.method, invite.uid, invite.organizer, invite.summary) == (
        "REQUEST", "040000008200E00074C5B7101A82E008000000005D8EDDA1", "itay@example.com", "ערן - איתי"
    )
    assert invite.attendees == {"eran@example.com": "needs-action"}
    assert "DTSTART;TZID=Israel Standard Time:20261202T143000" in invite.lines
    assert not any(line.startswith("TRIGGER") for line in invite.lines)


@pytest.mark.parametrize("answer", ["accepted", "declined", "tentative"])
def test_the_reply_repeats_the_event_and_states_one_answer(answer):
    reply = reply_ics(parse_invite(OUTLOOK), "eran@example.com", answer)
    lines = reply.split("\r\n")
    assert "METHOD:REPLY" in lines and "SEQUENCE:1" in lines
    assert "UID:040000008200E00074C5B7101A82E008000000005D8EDDA1" in lines
    assert f"ATTENDEE;PARTSTAT={answer.upper()}:mailto:eran@example.com" in lines
    # The TZID the times name travels with its definition, ahead of the event.
    assert lines.index("BEGIN:VTIMEZONE") < lines.index("BEGIN:VEVENT")


def test_a_calendar_without_an_event_is_no_invite_and_a_bad_answer_is_refused():
    assert parse_invite(b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n") is None
    with pytest.raises(ValueError):
        reply_ics(parse_invite(OUTLOOK), "eran@example.com", "yes")  # type: ignore[arg-type]

---
id: 1cd44208-6d4e-411f-92ef-15ee0b6d6396
---

# Calendar sources — the Calendar page, filled by a stand-in Google

precondition: a test instance is up and signed in to a hub, with no calendar source of its own. No Google account is
used: `tests/e2e/calendar_double.py` (started by the automation) answers as Google Calendar, plants the machine's
calendar sign-in and removes it again.

Automated (`calendar_sources.md.ts`). Every test also fails on a console error or a failed request.

test 1: nothing connected
- [browser] the rail shows Calendar right under Stream Inbox; press it
- [browser] Upcoming: "Nothing coming up" with "Connect Google Calendar" and "Connect Outlook Calendar"; the bar has the Flowpad and Automations marks
- [browser] + offers calendar sources only: Google Calendar and Outlook Calendar, no Slack or Gmail

test 2: add it, finish the sign-in later
- [browser] Connect Google Calendar: name and calendar, no "Saved for"; add
- [browser] the setup asks to sign in to Google; Finish later
- [browser] the bar counts it in the yellow chip ("1 calendar needs attention"); the list is not replaced

test 3: signed in, the entries arrive by day
- [browser] with the sign-in there, open the setup from the chip: it closes itself once all is set up
- [browser] with no refresh pressed, the entries are listed under their days; an unanswered one says so; the past is under Past

test 4: one entry
- [browser] press it: its time, place, people and answers, its source, Join meeting and Open in Google
- [browser] refresh keeps it open; Back closes it; an unknown entry says it is no longer on the calendar

test 5: answer an invitation
- [browser] not answered: two meetings today, one in two days, one in eight days. The rail's Calendar counts 4
- [browser] the bar says "4 pending events"; it lists the four by time, each with its day, and a line opens its event; in Day, on that event's day. A line pointed at has Yes / No / Maybe, Later and Dismiss, as in "Events need you"
- [browser] open one, press Maybe: it is marked, the row says Maybe, the counter says 3; still so after Refresh and a reload
- [browser] No on the other one of today: the counter says 2
- [browser] No on next week's, in the pending list itself: its line leaves the list and the counter says 1; with none left the counter and the button are gone

test 6: what changes in Google changes here
- [browser] one event renamed, one moved, one deleted, one added; Refresh shows exactly that, no duplicates

test 7: failures keep the entries
- [browser] Google down: the entries stay and the calendar's mark says why; the sign-in refused: it is in the chip

test 8: a second calendar
- [browser] pick "Team" in the form; its entry joins the list; removing it removes only its entry
- [api] the three answers of test 5 are all that was written to the stand-in

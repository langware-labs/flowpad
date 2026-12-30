# Outlook Calendar

The events of one Outlook calendar, Microsoft 365 or Outlook.com, read as calendar entries: the past 30 days and the
next 90. They show on the **Calendar** page, below Stream Inbox. The only thing Flowpad changes in Outlook is your own
answer to an invitation.

## What you need

A **Microsoft sign-in**. It is the one Outlook mail and Teams use: connecting the calendar asks Microsoft for the
calendar permissions only, and keeps what you allowed before. A company account may need its administrator to allow it.

## Connect

Calendar → **+** → Outlook Calendar, or Data Sources → New source → Outlook Calendar:

* **Calendar** — empty is your main calendar. Pick another one to read that instead; picking it again clears it.
  One source reads one calendar: add a source per calendar.

Then press **Connect Microsoft**. The source is always yours (Me), never a project's.

## How it behaves

* A repeating event is one entry per occurrence.

* Every pass lists the whole window again. An entry that moved, was renamed or was cancelled is updated in
  place; one deleted in Outlook, or older than 30 days, leaves Flowpad.

* A meeting its organizer called off stays, marked **Cancelled**, until you remove it in Outlook.

* A pass that fails removes nothing: an outage is retried by itself, a refused sign-in waits for you.

* **Yes / No / Maybe** on an invitation sets your answer in Outlook, and Outlook tells the organizer. On a repeating
  meeting you choose: this event, or all events. Only on your main calendar: on any other, the answer would be somebody else's.
  Outlook takes a meeting you answered **No** off your calendar.

* Outlook tells you what the other people answered only on meetings you organize.

* Rooms are not listed among the people.

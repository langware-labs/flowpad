---
id: 7f904690-bd56-4077-99db-26f80b07db8f
---
# Google Calendar

The events of one Google calendar, read as calendar entries: the past 30 days and the next 90. They show on
the **Calendar** page, below Stream Inbox. The only thing Flowpad changes in Google is your own answer to an invitation.

## What you need

A **Google sign-in** for Google Calendar. It is its own sign-in (the `calendar` group): connecting Google Drive
does not connect the calendar. The permission Google shows also covers creating and changing events; Flowpad does not use that.

## Connect

Calendar → **+** → Google Calendar, or Data Sources → New source → Google Calendar:

* **Calendar** — empty is your main calendar. Pick another one to read that instead; picking it again clears it.
  One source reads one calendar: add a source per calendar.

Then press **Connect Google**. The source is always yours (Me), never a project's.

## How it behaves

* A repeating event is one entry per occurrence.

* Every pass lists the whole window again. An entry that moved, was renamed or was cancelled is updated in
  place; one deleted in Google, or older than 30 days, leaves Flowpad.

* A meeting its organizer called off stays, marked **Cancelled**. One you removed from your own
  calendar is gone.

* An event you may only see as busy has no title; it shows as **Untitled event**.

* A pass that fails removes nothing: an outage is retried by itself, a refused sign-in waits for you.

* **Yes / No / Maybe** on an invitation sets your answer in Google. On a repeating meeting you choose: this event, or
  all events. The organizer sees it. Only on your main calendar: on any other, the answer would be somebody else's.

* Rooms are not listed among the people.

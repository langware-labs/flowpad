---
id: ffd6a310-a664-4151-88e8-70f057a71134
---
# "Needs you": one list for chats, messages, events and tasks

What waits for the person is in one of four lists. Each has a counter on its icon, and **a counter is the length of
its list**, never a number of its own. The app's Dock icon shows the four added together. A list shows its first ten;
its last row says how many more there are, and brings ten of them at each press.

| List | Where | On it | Leaves it when |
|---|---|---|---|
| Chats | the rail's Chats | a session whose backend flag `needs_you` is on ([statuses](agent/agentic_process_statuses.md)) | the person answers or dismisses it, or its status moves on |
| Messages | the rail's Stream Inbox | a conversation whose `needs_you_message` names a message (below) | that message is read or answered |
| Events | the rail's Calendar, red while a meeting is on | a meeting on now, and every invitation with no answer that is not over, however far ahead | it is answered, or over |
| Tasks | the raised hand in the top bar, on the hub's pages too | what waits on the person: `waitsOn(...).needs` ([ask for help](collab/ask-for-help.md)) | they answer, hand it on, or it is done |

One thing is on one list: a conversation that belongs to a task or an event on its own list is not under Messages too,
nor is the mail that brought an event's invitation.

A session whose agent asks permission to run something shows the command. It is answered in its terminal only: the row
opens it and offers no reply, and a message sent to the session meanwhile waits in its queue.

## Which message waits

Narrower than unread, and decided by the backend alone: `message_needing_you` (`flow_sdk/stream_inbox/__init__.py`),
stored as `Conversation.needs_you_message` by the same recount that stores `is_unread`. No model is asked.

- A pending invitation waits.
- Else, in the person's own Stream Inbox, the newest unread message waits when a **person they trust** wrote it. Trust is
  read as it is now: trusting someone brings their unread message in.
- In a room (a group, a channel) only a message that **tags** the person waits, however much was said after it
  (`FlowMessage.mentions`).
- Never: what Flowpad writes itself (automations, App access), an agent's message, a channel's own notice.
- Nor mail from an address nobody writes from (`no-reply@`, `acme-notifications@`: `MessageSender.is_automatic`), trusted
  or not. A shared mailbox (`info@`, `support@`) may have a person behind it, so it counts.

The cases are rows of `tests/fixtures/stream_inbox_unread_truth_table.json` (`facets.needsYou`).

## A repeating event

Several dates of one series with no answer are one row, at the next date, and its answer is for all of them. When only
one date waits (it was moved, say), the answer is for that date alone, so a No never takes back the others.

## Dismiss and Remind me

**Dismiss** takes a thing off its list as it is now; something new brings it back. Nothing else changes: a dismissed
message is still unread, a dismissed task is still on My tasks. A session keeps its own dismissal
(`AgenticProcess.dismiss`). The rest have one `NeedsYouMark` each (`flow_sdk/builtin/needs_you_mark.py`), which holds
while the thing is still what it was (`basis`: the message, the event's hours, the task's status, owner and message
count).

**Remind me** (the clock, "Later") does the same now and brings the thing back at a time, by the same rules for all four
kinds (`flow_sdk/builtin/reminder.py`):

- It is a one-time schedule trigger with the action `remind`, and that trigger is its only clock: it survives a restart,
  and one that came due while the app was closed fires at the next start.
- It always comes back, on top of its list, even if the person opened it meanwhile. Only what is finished stays away: a
  done task, an event that is over or answered, an answered invitation, a deleted thing.
- It stays on top until the person opens or dismisses it (`NeedsYouMark.due`, a session's `remind_due`).
- One waits per thing: a new one takes the place of the old. Dismissing a thing that came back by itself leaves its
  reminder waiting.
- It is the person's, not an automation: it is on Calendar, and under its list in the "2 waiting" line, which the
  counter leaves out. There the clock changes the time and Dismiss removes the reminder. The Automations page does not
  list it, and a session is not told of one on it ([callbacks](automations.md) are its own).
- A session's, set in its tab's card, may carry a prompt: it is sent then, as the person's words.

Both are this computer's own. The hub shows only the Tasks list, with no Dismiss or Remind me, and reads nothing for the
others.

## A task's recap

A task is said by its recap, with the recap's actions as its answers. While a task is on the list and has no recap, or
one that is out of date, the app asks for one by itself, once per change. A run that failed is not tried again by
itself. The server runs a few at a time (`flow_sdk/tasks/recap.py`).

## In the code

`ui/src/components/needs-you/`:

| File | What it is |
|---|---|
| `item.ts` | `NeedsYouItem`: a mark, a name, a line, a time, the answers. All that the list knows |
| `NeedsYouList.tsx` | the list: its title and count, one line per item. `NeedsYouRows` is the lines alone, for Calendar's "pending events" button |
| `chat-items`, `message-items`, `event-items`, `task-items` | each kind as such items |
| `ToneButton.tsx` | the buttons, one size: blue answers, green dismisses, white is the rest (Reply, Later) |
| `use-marks.ts`, `use-reminders.ts` | what was put off, and the reminders that wait |
| `waiting-items.tsx` | a waiting reminder as such an item, for the "waiting" line |
| `NeedsYouRemind.tsx` | the reminder's form, in a session's tab card and on Calendar |
| `use-needs-you.tsx` | `NeedsYouProvider` reads the four once for the app; `useNeedsYou()` is what every counter and list reads |
| `NeedsYouRailItem.tsx` | a rail icon with its list: hover shows it, a click on the open page pins it |

**Pointing at the list never moves a line.** An item's answers, a reply and the times of Later take the end of its own
line, so what is under the pointer stays there (`ui/tests/browser_render/needs-you-rows.spec.ts` measures it). They wait
until the pointer rests on the line, so a quick press always opens the thing; the keyboard has them at once.

An answer that did not go through leaves the item on the list, with the error's chip ("Yes not sent") in the place of
the answers; pressing it opens the error's card under the line ([errors](errors.md)).

A new kind of thing is a new `*-items` file and a line in the provider.

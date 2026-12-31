---
release: 0.2.309
from: v0.2.308
to: HEAD
source_hash: f32c2e96e1d5b484
---

# Flowpad 0.2.309

*Released Dec 30, 2026*

## New
- **Automations on a tag** — beside the form of a message automation you see what the tag already starts, when it last ran, and open it to change it.
- **Pull requests in automations** — a message automation can first find the pull request the message links to, and hand it to the agent.
- **Automation answers** — an answer shows its automation, its session and the message it is about in a Related panel beside it.
- **Screen recordings** — send a finished recording to a new session in one click.

## Improved
- **Google Calendar** — Flowpad asks Google only for your events and the list of calendars, not for full control. A calendar connected before asks you to sign in once more.
- **Needs you** — answers are blue, Dismiss is green, Reply and Later are white, and they show at the end of the item's own line.
- **Search from agents** — `flow record search` needs only the words, takes any time window, and says so when a search failed.

## Fixed
- **Chats need you** — a chat that is still working is no longer listed as waiting for you after Claude compacts it.
- **Needs you** — pointing at the list no longer moves the lines under the pointer.
- **Forks** — a fork opens right after the session it came from.
- **Search** — words with an apostrophe or a comma are found, and a failed search no longer answers "0 results".
- All fixes in this release: [BUG_FIXES.md](BUG_FIXES.md)

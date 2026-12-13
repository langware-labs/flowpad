---
release: 0.2.284
from: v0.2.283
to: HEAD
source_hash: 1f8de586d9cabc6e
---

# Flowpad 0.2.284

*Released Dec 1, 2026*

## New
- **Help desk agents** — a desk can have two agents with a trust boundary between them: a support agent that talks to the customer and only posts screened guest messages, and a team agent that works the ticket with the staff. Agents draft answers for a person to send, a reply mode decides when a turn's text goes out, and the team can steer an agent through the hub.
- **Help desk onboarding** — a new sign-up's welcome is a ticket on the welcome desk, answered by the desk's agent; closing it onboards the person.
- **@mentions** — tag a conversation member, and they get an email.
- **Telegram Web** — a channel read and answered through a browser.
- **Plain git to the hub** — `git` signs in to the Flowpad hub with your Flowpad login, with `flow git setup / status / clear` and a Settings row.
- **Stream Inbox tags** — a tag's rule in three moves (+ on the tag, IF tag THEN Mark as read, Run on existing), a hover card on a message's tag, tag chips that show their automations, and "No tag fits" offers to suggest a new tag.
- **Home Agents** — a List / Table switch, with keyboard rows and shared quick search.

## Improved
- **Markdown editor** — each paragraph takes the direction of most of its words (Hebrew and English mix correctly), and a markdown tab keeps its scroll position across a tab switch.
- **Message rules** — channels are one pill with a checkbox list of the Stream Inbox's listening channels.
- **Browsers** — one row per browser profile, with its setup and connection state.
- **Messages** — a long web address shows as a labelled link.
- **Channels** — "Open to all" is offered on every channel that answers.
- **Live session** — the host's banner says "waiting for instructions".

## Fixed
- Dataset row work no longer freezes the server.
- Removing a conversation's last session un-files it from its project.
- A worker in a hidden project shows its terminal, not an empty page.
- A closed help desk ticket gets nothing more sent into it.
- A sequence chart keeps its left-to-right layout on a Hebrew page.
- All fixes in this release: [BUG_FIXES.md](BUG_FIXES.md)

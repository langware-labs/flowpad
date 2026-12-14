---
release: 0.2.268
from: v0.2.267
to: v0.2.268
source_hash: ed511f9da710ac10
---

# Flowpad 0.2.268 — bug fixes

- **Projects** — projects in a non-prod instance's own workspace were never indexed, so Customize showed "Default home" for a project with a home page set. Fixed: the instance's workspace is indexed. (`ac5321746`)
- **Sandbox access** — opening a visitor link in a signed-in browser was refused with "link is for visitors". Fixed: a signed-in browser is admitted like any invitee. (`c9f53543e`)
- **Teams** — the Teams tab's rows did not add up to the org's spend: spend no team accounts for (an agent's visitors, a budget handed out straight from the org) was missing. Fixed: it gets its own "Agent visitors / outside teams" row. (`fc9396e7d`)
- **Stream inbox** — a pending project/team/org invite threaded into a conversation counted on the badge but the Unread view showed nothing. Fixed: that conversation's row is unread. (`37591b120`)
- **Stream inbox** — a box signed in as an agent Identity showed a "Login required" overlay over a data source's inbox. Fixed: being signed in as anyone removes it. (`ce9448683`)
- **Conversations** — dates with a time zone were stored as their wall clock and read back as UTC, so mail sent from east of UTC put its conversation hours in the future ("just now") and senders west of UTC sank hours early. Fixed: dates are converted to UTC when stored, and a one-time pass re-derives the recency of conversations already written wrong (69 on a copy of prod). (`15cd6e582`)
- **Vibe** — the Chats icon in Vibe went to the no-process landing or resumed the last chat, which redirected straight back to its Vibe display. Fixed: it opens the tabs view. (`1d08ddb90`)
- **Updates** — the version popover could show an older ready engine update beside a newer one on PyPI for up to 20 minutes, with "Update available" next to "Update ready", and a post-boot check re-checked the engine on the next tick. Fixed: it looks for the newer engine at once, "Update ready" is the one badge, and the check starts the engine's own clock. (`5d32dafb6`)
- **Updates** — while the desktop update feed failed, its backoff also starved the engine check (35 hours of ERR_NETWORK_CHANGED, 0.2.261 waiting while 0.2.263 was out); a waiting engine update was never replaced by a newer one; the popover offered two engine actions. Fixed: the engine checks on its own clock, a newer engine quietly replaces the waiting one, and there is one engine action. (`d2821e7dd`)
- **Projects** — deleting a project always deleted its folder on disk, including uncommitted Git changes. Fixed: the folder is kept unless "Also delete the project folder" is ticked, and a folder shared with another project or protected is refused. (`0354a39ee`)
- **Projects** — a project whose folder was deleted outside Flowpad stayed in the database and kept blocking its name and path, and cleanup could not remove it when its path was outside every workspace. Fixed: the footer warns about such projects and cleanup removes the row. (`4f13e4e1e`)

---
release: 0.2.267
from: v0.2.266
to: v0.2.267
source_hash: 35f520d2d7470825
---

# Flowpad 0.2.267 — bug fixes

- **Stream inbox** — clearing a channel filter remembered on this machine did nothing: the URL never changed and the list stayed filtered. Fixed: clearing always takes effect, and the whole Showing chip clears it. Since: 0.2.265. (`38b4a4992`)
- **Home page picker** — the picker read "Default home" while the manifest was still loading. Fixed: it shows a spinner. (`3cc98c05f`)
- **Display** — an Open externally button over a web page or app did nothing. Fixed: the dead button is gone and history joins the viewer's address bar. (`2ef2e6e9f`)
- **Terminal** — Hebrew copied from Claude Code on Windows pasted backwards. Fixed: it pastes in the order it was written. (`a016414d1`)
- **Stream inbox** — with a channel filter on, the Unread pill showed the all-channel total (45 over an empty list). Fixed: it hides the total and the empty state says "in this channel". (`d1a4c7723`)
- **Vibe** — a vibe-only chat had no tab strip and no way to leave it. Fixed: a Close button closes its tabs and goes Home. (`4ced694f4`)
- **Vibe** — Chats from inside the last chat was a dead click, leaving the user stuck. Fixed: it opens the Past builds landing. (`1a7f4dee2`)
- **Chat** — replying to a message opened a thread, so a plain two-message exchange was hidden behind "1 earlier in this thread". Fixed: a reply only quotes. (`35d187603`)
- **Help desk** — a just-sent reply lost its text when the hub confirmed it, and staff got a desk's tickets only after a restart. Fixed: the reply keeps its text and tickets arrive as soon as the membership lands. (`c67b56272`)

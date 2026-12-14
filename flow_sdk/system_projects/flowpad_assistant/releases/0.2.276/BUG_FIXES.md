---
release: 0.2.276
from: v0.2.275
to: v0.2.276
source_hash: 5cf41e9794e4e22d
---

# Flowpad 0.2.276 — bug fixes

- **Updates** — the top bar's "Update ready" pill text was hard to read. Fixed: the pill is solid primary. (`b52cd3bf2`)
- **Hosted apps** — apps whose process died (e.g. since a reboot) showed as Running for days, since nothing rewrites the saved record when a process dies. Fixed: the list shows only apps whose pids are alive and ports answer. (`6834c48a4`)
- **Data sources** — a setup check that failed on the credential itself (a dead token, a missing scope) left the source retrying the stored value, and Set up again never asked for a new one. Fixed: such a source is marked access_denied and setup asks for the credential again. (`76ce45715`)
- **Stream Inbox** — the filter line scrolled away with the list. Fixed: it stays pinned. (`9bd87743c`)
- **Pages** — with the server offline, a page was blocked by the Allow card. Fixed: the page loads and a small closeable "Flowpad isn't running" tag shows. (`7a1acd32c`)
- **Project picker** — search missed a project whose name differs from its folder (gtm-studio in .../marketing). Fixed: it matches the project's own name. (`7030421fe`)
- **Stream Inbox classification** — Apply failed on real data for a message the person sent themselves. Fixed: a ground-truth row is written for it. (`568e3ab30`)
- **Pages** — every navigation minted a new page key for each open app, leaving a live frame and a WebSocket behind each time (63 sockets and a 2 GB renderer in the reported hang). Fixed: the app runs on one key minted at startup and navigation carries it. Since: 0.2.274. (`45c3615f9`)

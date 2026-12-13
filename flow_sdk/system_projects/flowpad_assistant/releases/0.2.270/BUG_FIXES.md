---
release: 0.2.270
from: v0.2.269
to: v0.2.270
source_hash: 99eca4b243af5625
---

# Flowpad 0.2.270 — bug fixes

- **Agent browser** — every session popped a Chrome window at start, even one that never browsed. Fixed: the window opens on the first browser tool call. (`a77f8d234`)
- **Stream inbox** — the empty state showed while rows were still loading. Fixed: it shows only once the list is known to be empty. (`ea915dcbe`)
- **Agent browser (Windows)** — the agent_browser server exited at once on Windows ("agent_browser (CONNECTION_CLOSED)", no browser tools), and an unquoted npx path made cmd run `C:\Program`. Fixed: the server stays up and runs Playwright MCP as a child. (`5733e2944`)

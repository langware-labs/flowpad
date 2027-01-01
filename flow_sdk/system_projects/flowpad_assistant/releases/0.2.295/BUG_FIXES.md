---
release: 0.2.295
from: v0.2.294
to: HEAD
source_hash: 2aaec963e5b8b9d7
---

# Flowpad 0.2.295 — bug fixes

- **flow task status** — a task opened with `flow conversation send --task` was not found ("no task for conversation"). Fixed: any task of the conversation is used when it has no help task. (`5a6916ff6`)
- **Worker history** — naming each row searched every project folder, 3–46 s per request. Fixed: the transcript the scan found is read. (`fd7506b7e`)
- **WebSocket requests** — a slow call held every later request on the same socket (a terminal open waited 4.1 s). Fixed: each request runs on its own. (`d0d47933f`)
- **Temp-folder projects** — thousands of eval projects stalled the event loop. Fixed. (`4b3d309a3`)
- **Project name validation** — a spaced name read as taken on a fresh box. Fixed. (`24184b072`)
- **Received tasks** — a saved received task lost its description. Fixed. (`cb5d60838`)
- **Message links** — a link under the cursor detached on re-render. Fixed. (`9d17a4137`)
- **Agent publish** — a lost hub answer let the echo overwrite the agent's file. Fixed. (`e419cfd0e`)

---
release: 0.2.269
from: v0.2.268
to: v0.2.269
source_hash: f26aa085a127bc34
---

# Flowpad 0.2.269 — bug fixes

- **Monitoring** — a resolved issue's "Resolved: …" follow-up repeated the issue card in the conversation. Fixed: one card per issue, and the follow-up arrives read. (`3caf2fd65`)
- **Data sources** — a source whose login was refused (access_denied) retried the same refused credential values forever on Set up again. Fixed: the credential is marked rejected and its values are asked for again. (`746698c61`)
- **Automations** — a session's own next message in a conversation woke its `--on-reply` wait as if it were the reply, spending the wait. Fixed: the session is linked to its message before it is announced. Since: 0.2.265. (`98892bf13`)
- **Git dependency wizard** — registering the project failed with a 403, because the agent was told to call the API directly and the cookie gate refused it. Fixed: the agent uses `flow project register`. (`a8e0e96f7`)
- **Git setup wizard** — the same 403 when registering the project. Fixed: the agent uses `flow project register`. (`b17b8ffa7`)
- **Agents** — opening an agent started a new chat every time instead of reopening the last one (104 chats across 13 workers on a stress run), because the turn's save wrote the chat's last-active time back to empty. Fixed: it is kept on save. (`0b5b3323c`)
- **Ask for help** — pressing Send again (when the first answer was lost) started a second diagnosis, so the helper got two diagnosis messages and a second agent ran for minutes. Fixed: a repeat Send never starts another diagnosis. (`5510103da`)

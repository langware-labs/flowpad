---
release: 0.2.272
from: v0.2.271
to: v0.2.272
source_hash: a3162c0218f7c1ba
---

# Flowpad 0.2.272 — bug fixes

- **Classification settings** — a non-boolean `enabled` (e.g. the string "false") was coerced with bool() and turned the classifier rule on. Fixed: anything but true/false is refused with a 400. (`a59a05363`)
- **Message tags** — a click inside a portaled menu over a message also selected the message bubble behind it. Fixed: the click stays in the menu. (`e2e34b673`)
- **Ticket page** — the customer side drew alone and every row shifted when the team's notes landed, because a team side that had not answered was merged as if it had no notes. Fixed: the timeline places nothing until both sides are loaded, and the team lookup starts on open. (`26ea8b96b`)
- **Files** — a .docx outside a docs folder (a message attachment, a file in the tree) opened in the code editor as raw zip bytes. Fixed: .docx opens in a document viewer by its extension, like PDF and images. (`1c822d44c`)
- **Conversations** — an email delivered as HTML showed as raw markup in the message bubble. Fixed: it renders as its page in a sandboxed frame. (`ac0a6e0f0`)
- **Agent page** — an agent made with "Make an agent" (personal space) showed a bare "Request failed with status code 400" because its packages were asked under the open project. Fixed: they are asked under the agent's own project, and a refusal shows the server's reason. (`051b0ca78`)
- **Workers** — a worker that ended on its own error line (a refusal, a 429) was reported to every caller as "the worker exited without finishing its turn". Fixed: the error raises with the worker's own line. (`d3e29c2cd`)
- **Trust** — a project dependency that is its own git repository kept Claude's "Adding a new directory" prompt when it sat under a trusted folder (langware-os under a trusted Flowpad workspace). Fixed: a folder is skipped only when it is trusted itself. (`8985dcf1f`)
- **Live sessions** — a turn refused by the model (or ended on stop_sequence / max_tokens) read as WORKING, as a worker that died mid-turn, and the guest was told "the worker exited without finishing its turn"; a shown folder opened as an empty file with its parent listed. Fixed: such a turn is ERROR, the guest gets the transcript's reason, and a folder opens in the folder browser. (`373f48a18`)

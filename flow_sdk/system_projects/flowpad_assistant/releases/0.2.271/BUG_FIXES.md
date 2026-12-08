---
release: 0.2.271
from: v0.2.270
to: v0.2.271
source_hash: 6fb142970af270ce
---

# Flowpad 0.2.271 — bug fixes

- **Sessions** — Claude Code 2.1.326 asked to trust every folder Flowpad mounts (the assistant project, its skill views, the records folder, the project's dependencies) at each launch, and the launch card's Trust button did not recognise the new prompt. Fixed: Flowpad trusts its own folders before launch, and the Trust button recognises the prompt. (`8d5ca6e79`)
- **Cloud deploy** — a cloud deploy reported failed although the machine was up, because the desktop refused the hub's new `provider_silent` health field ("Extra inputs are not permitted"). Fixed: the field is accepted. (`cd5fb78a1`)

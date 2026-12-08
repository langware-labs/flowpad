---
release: 0.2.286
from: v0.2.285
to: v0.2.286
source_hash: c2b22f7b6f46a4e5
---

# Flowpad 0.2.286 — bug fixes

- **Projects** — a newly saved project was not found by name while the projects cache was warm, so a run resolved an earlier project's folder. Fixed: saving a project clears the cache and a name miss re-reads it. (`d57726e5f`)
- **Stream Inbox** — an unexpected error after a message was claimed for classification left it "running", so it was skipped until the next restart; a failed reconcile skipped the unread recount. Fixed: the message ends failed and unread is always recounted. (`26bee6c59`)
- **Stream Inbox** — a failure reading the classifier settings left the message pending and skipped its automations. Fixed: the message ends failed. (`6cf2ece9b`)
- **Stream Inbox** — a steady stream of arriving items could hold the unread badge back indefinitely. Fixed: unread is recounted within 3 seconds. (`682022f82`)
- **Stream Inbox** — a large ingest burst projected slowly (120 items took about 44 s): unread was recounted after every item and each message was saved twice. Fixed: one recount per burst, one save per message. (`a341b58dc`)
- **Deployments** — pausing a deployment reported success while its process stayed alive, and the agent loop command ran twice in its terminal. Fixed: pause stops it and the loop starts once. (`6099a5747`)
- **Deployments** — after closing the cloud deploy dialog, "Run on this computer" deployed without the chosen main agent. Fixed: the agent is kept. (`a543f4a0f`)
- **Workers** — closing a Claude worker before its process had spawned still launched Claude, and shutdown could hang. Fixed: a close before or during spawn is honoured. (`5efbcc168`)
- **Indexing** — a skill index scan walked every folder under agentic-assets/ and timed out on projects with large record families. Fixed: that tree is pruned from the folder walk. (`592e9347e`)
- **Conversations sync** — a cold sync of thousands of conversations was slow (statement per row, full re-hydration on prune). Fixed: writes, search updates and the prune lookup are batched. (`4b46e52d3`)
- **Navigation** — a navigation requested right after a view mounted (e.g. opening a new terminal) was silently dropped. Fixed: navigation is published only after the view commits. (`456f17df4`)
- **Language** — switching to a Hebrew project left the page left-to-right for over a second. Fixed: direction and language apply at once. (`b1ac116b4`)

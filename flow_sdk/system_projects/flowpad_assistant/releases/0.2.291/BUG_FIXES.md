---
release: 0.2.291
from: v0.2.290
to: HEAD
source_hash: 2c7ebcd9f34c65ed
---

# Flowpad 0.2.291 — bug fixes

- **Restore from backup** — restoring a backup copied it in and then cleared the search index, which deletes every record-backed row (projects, conversations, messages): 501 rows became 14, the backup file intact. Fixed: nothing is cleared after a restore. (`00cb95d89`)
- **Shared tasks** — a help task received before its conversation link arrived was not found; a task deleted on the hub stayed open and counted on the other machine; the help counter missed plain shared tasks and tasks taken back; handing a task back to its asker was refused, and a refused assignment left the new assignee written on one side. Fixed: each is found, canceled, counted or put back on both sides. (`ba14e943a`)
- **Live session from a help desk ticket** — the session host was the first roster member that is not me; on a ticket staff are refused the roster, so the agent opened a new conversation with the requester instead of replying in the ticket, or the session went to the support account. Fixed: the host is the ticket's requester. (`bce304065`)
- **Browser setup page** — opened in a browser window, Save was refused (403, state missing) because the link carried no page key. Fixed: the link always carries it. (`40390899f`)
- **Stream Inbox** — a channel's own notice held with no sender address counted as an untrusted sender, so its Trust chip could never be cleared. Fixed: only held senders with an address count. (`78167ff70`)
- **Browsers** — a session whose browser was gone or not set up silently used another browser. Fixed: it gets no browser and a reason. (`765606e3e`)
- **Message ⚡** — the automation queue count included finished entries, and a second ⚡ duplicated "Automate messages like this". Fixed: one ⚡, only for a failure or pending runs. (`4b533b6e4`)

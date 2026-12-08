---
release: 0.2.263
from: v0.2.262
to: v0.2.263
source_hash: ffca550d61830b11
---

# Flowpad 0.2.263 — bug fixes

- **Secured transfer** — the credential picker read "No assets available" on a project with more than 1000 assets, because it cut the list before keeping only credentials (7 credentials, 0 shown). The Add agent picker and the diagnosis-request attach had the same flaw. Fixed: pickers ask the server for their types, so every credential in every scope is listed. (`ee8becd01`)
- **Live sessions** — a contact's prompt ran on the host two seconds after arriving, with no click, when the host held a saved "always auto-approve" permission for the sender. Fixed: every session waits for the host's Approve and approving remembers nothing; saved contact-permission rows are removed. (`109bc937c`)
- **Conversations** — creating a new conversation failed with a 400 because it sent picked_up_by and staffed as null. Fixed: it sends an empty list and false. (`ac51b1a22`)
- **Data sources** — a received project's data source adopted its author's private config and owner, so a teammate's Gmail source tried to sign in as the author's address and Google refused it. Fixed: private config fields never reach data_source.json, and a migration clears private fields already adopted on received rows, so the source falls back to this machine's account or asks for setup. (`61603e6c0`)
- **Stream inbox** — the From / Subject / Date column filters were lost on leaving the inbox, reloading or going back. Fixed: they live on the URL and are restored. (`a0e429373`)
- **Sharing** — an installed shared webapp or document opened as "Missing asset" (and its chip, favorite and uninstall failed) because it was looked up by the sender's id; a shared file and a just-set-up shared project opened nothing; stale-row cleanup could reach outside its folder (`_` matched as a wildcard); one file typed with different letter case or unicode form became two assets. Fixed: the installed copy's own id is recorded and used, a shared file opens as that file, a project opens its auto-launch agent, cleanup stays in its folder, and paths are normalised to the disk's spelling. (`cb82537c0`)
- **Automations** — the trigger chip on a session that set a callback led nowhere. Fixed: it opens the automation's page. (`d42fbd79f`)
- **First-agent wizard** — the Slack "Me agent" answered "No Slack credential is available on this machine" because no credential was sent. Fixed: it sends the Slack credential with the person's sign-in. (`fd4e7d9e4`)
- **Auto-launch** — the auto-launch tab offered no budgets on the hub and filtered by the wrong right. Fixed: it offers the endpoints this account may allocate from, like the New deployment wizard. (`8c4a6ff81`)
- **Terminal links** — a path with a space in a folder name (e.g. "Flowpad workspace") was cut at the space, and a wrapped one was joined without the space, so the click named a file that does not exist. Fixed: it is one link. (`132cc78ba`)
- **IT messages** — ordinary Hebrew answers were refused for exceeding the 4096-byte cap because the size was measured as ASCII-escaped JSON (4 of 25 machines answered), and a refused answer hid the reason. Fixed: answers are measured in UTF-8 bytes under a 32 KB cap, and a refusal leads with the error. (`ebf7d05f9`)
- **Address book** — a person seen once by hub id and once by email got two contact rows, and a later sighting left the extra row behind. Fixed: the rows are folded into one and the extras deleted; existing duplicates heal on the next sighting. (`362fc7f89`)
- **Automations** — a one-shot schedule whose time passed while the app was closed or the machine asleep never ran; a long or multi-line prompt delivered to a live terminal session was typed but never sent. Fixed: the missed schedule runs once when armed again, and the prompt is pasted then submitted with a separate Enter. (`12a99c9bb`)
- **First-agent wizard** — the bot connect step said "Slack" for WhatsApp and Telegram, and leaving the wizard before the agent was live left its freshly deployed machine running at the person's cost. Fixed: it names the picked channel and removes the abandoned deployment. (`e28e153ea`)
- **Help desk** — desk staff saw no messages in a ticket until they picked it up. Fixed: they see them before picking it up. (`75c6e67d5`)
- **Setup questions** — a step's detail showed as plain text in the pop-up, so a long link ran off the dialog as a raw URL. Fixed: it is drawn as markdown in the pop-up, the full page and item rows. (`8bcac56cc`)
- **Messages** — a message deleted on the hub stayed on screen locally, and a help-desk reply sent through a channel did not count as the sender's own. Fixed: it is erased on sync, and the sender may delete their own message for 15 minutes. (`8a49ae0b2`)
- **Terminal** — an open plain terminal stayed dead after a backend restart, with no sign, until the page was reloaded. Fixed: the pane watches its shell so the backend revives it. (`5cdc9b32b`)
- **Secrets** — a project declaring a name with no value hid a value placed in the user scope, so processes on invite boxes read nothing (reset student boxes had no XHOSTD_TOKEN). Fixed: such a name is read from the user scope. (`3e4b23071`)
- **Tags** — clicking the tag field in a breadcrumb card opened "What do you want to do?" and sent the typed tag to the assistant. Fixed: the card keeps its clicks. (`ec5a2288b`)
- **Tags** — a full index rebuild dropped persisted fields from the record shadow (tags, and an automation's on/off), and a doc header `tags: "[a, b]"` was split into "[a" and "b]". Fixed: those fields survive a rebuild and the header parses as two tags. (`776e4f3af`)
- **Worker status** — a long live turn read as Timed out after 90s of transcript silence and hidden workers were killed. Fixed: api_timeout comes after 600s. (`a6ee4b7dd`)
- **Chat list** — rows with an idle, complete, inactive or unknown status drew no status icon. Fixed: every row shows its icon. (`ac69016f7`)

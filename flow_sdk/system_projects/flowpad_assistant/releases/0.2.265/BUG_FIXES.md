---
release: 0.2.265
from: v0.2.264
to: v0.2.265
source_hash: 33bfcfe96384bbd7
---

# Flowpad 0.2.265 — bug fixes

- **Prompt requests** — on a received prompt the host saw only "Update sent", never its own answer, and had no way from the request into the run it started. Fixed: the answer shows on both sides and a finished request keeps its run icon. (`565d3eb4f`)
- **Port checks (Windows)** — on Windows 11 build 26300 (KB5127936) the backend's listening socket read as LISTEN, NONE, CLOSE or FIN_WAIT1 from one read to the next, so attaching to a running instance from a script failed most of the time. Fixed: a TCP row with no remote end is a listener whatever state Windows reports. Since: 0.2.261. (`057da1c68`)
- **LLM endpoints** — a new Vertex root allowed only Claude/GPT, so the hub refused its Gemini sizes and its key; the API keys tab listed only keys a harness supports; Used by / Sources read an always-empty field. Fixed: a new endpoint allows its provider's model families, every stored key is listed, and Used by / Sources read the hub's links. (`d98faaab8`)
- **Slack** — a Slack sign-in credential was handed the Flowpad bot's app token first, so the sign-in read as the bot and failed on missing user scopes. Fixed: only a connector source asks for the app token first. (`538fd4c0d`)
- **Schemas** — after `flow schema apply` on an edited kind, kinds referring to it (not including it) kept the old shape and refused the new field; a kind whose folder was gone stayed registered. Fixed: dependents are rebuilt at any depth and a removed kind is unregistered. (`ba8c58538`)
- **mockify** — after a restart the mock project's kinds went unregistered (400, "Feedback is off") because it shared the repo's namespace and lost the claim. Fixed: the mock project gets its own namespace, and an existing one is migrated. (`dff9a749c`)
- **Terminal links** — hovering a plain command re-walked the screen exponentially. Fixed: one flat walk. (`68e4b3faf`)
- **Terminal links** — a wrapped command or path did not open whole from every row: a coloured command cut mid-word kept a stray space, a `! command` lost its space, a command filling its last row lost its last character, and `x.json:12` was cut before a row starting with `/`. Fixed: each opens whole. (`ba4d75f3f`)
- **Data sources** — saving a data source from the app moved a working Gmail source back to setup ("Finish setup, then press Verify.") because the save carried the default status "new". Fixed: the stored status is kept. (`52a552be2`)
- **Chat about this file** — a chat opened from a file with no entity row (most files) was not told which file it was about. Fixed: the system prompt names the file. (`350fa87a7`)
- **Ask for help** — an image dropped on the dialog was ignored (only paste worked). Fixed: a dropped file is attached. (`7d7f3cc36`)
- **Monitoring** — an issue fix that names a project (Set credential) opened "Missing asset". Fixed: it opens the project's page. (`9685abd74`)
- **flow diagnose** — on a signed-out box the diagnosis agent was refused with "Model mismatch"; as root claude exited with code 1; with no claude CLI nothing ran. Fixed: the budget carries its model sizes, root is reported, and the diagnosis falls back to deepagents. (`9d5a05f91`)
- **Hub page** — a project's Deployments page (the agent card's deployment link and every deployment fix) showed "Invalid asset pointer". Fixed: the hub page renders the Deployments page. (`8e0e95578`)
- **Monitoring** — every fix button naming a deployment (Edit settings, Reset, Refill, Retry, Open) went nowhere on the hub page, bouncing to Home. Fixed: it opens the deployment in its project's Deployments tab. (`a007f0339`)
- **Sandbox access** — the Forbidden page's details broke mid-word. Fixed: they wrap between words. (`111e336a9`)
- **Assets sidebar** — a type with no assets in the scope had no way to create one. Fixed: the header "+" creates any type. (`80413b57b`)
- **Chats** — opening any chat answered 500 ("'>' not supported between instances of 'str' and 'int'") and the pane rendered nothing. Fixed: the history limit is read as the string it arrives as. (`0d9d9d28b`)
- **Sign-in** — a box signed in as an agent's Identity was treated as a user, because the hub disguised the Identity as one, so "is this me" checks read the wrong principal. Fixed: the app signs in as the principal the hub names. (`d4defecb8`)
- **Automations** — a session asked for a repeating check chained a new one-shot rule on every fire (48 rules overnight on one ticket). Fixed: a repeating check is one automation with a run limit or end time. (`5ffff7ba0`)
- **Organization page** — a member opening the org page got a "Cloud Request Failed" warning from the hub refusing a budgets read. Fixed: the read is skipped for non-admins and a refusal is quiet. (`c4a61f397`)
- **Project cleanup** — Move to Trash refused every folder found only through harness history as "Unknown project". Fixed: such a folder is trashed through the same guard; informational warnings are no longer counted in the badge. (`8ec38c25e`)
- **Live sessions** — saved auto-approve contact-permission rows and their folders stayed on every machine after the feature was removed. Fixed: a migration deletes them. (`c594f7e7d`)
- **Live sessions** — in a conversation with several members, once the host approved one person's session any member's prompt joined it and ran under that approval. Fixed: a session belongs to its guest and another member's prompt waits for its own Approve. (`aab94b595`)
- **Port checks (Windows)** — on Windows 11 build 26300 a running web app or dev server could read as not running, because those checks still required a LISTEN row with a pid. Fixed: every port check uses one listener rule. (`897bc349c`)
- **Terminal** — restoring 12 terminals on one connection left the last opening after 3.5s and resizes waiting as long, because each start blocked the connection. Fixed: each terminal runs in its own lane (all 12 in ~0.5s). (`97cdb01df`)
- **Terminal** — when a browser fell behind, every terminal output chunk after the first was lost with a blank warning (~30k log lines per 40s). Fixed: output goes through one ordered outbox per connection, which parks at 8 MB and repaints on re-attach. (`f203952f0`)
- **Startup** — the project, workspace, bookmark and RAG index lists were fetched twice on every page load. Fixed: once. (`f5031626c`)
- **Projects** — opening a project read its dependencies twice, because a "dependencies changed" event fired even when nothing changed. Fixed: it fires only on a real change. (`d8f0f4699`)
- **Automations** — an automation whose trigger.json a git pull removed kept firing a failed run every interval (CRM sync: 918 failed runs on one instance, 660 on prod). Fixed: a folder with no trigger.json drops the row at boot. (`b36d1ef20`)
- **Stream inbox** — the UI did not load because of a broken import in the Stream Inbox view. Fixed. (`878d51163`)
- **flow connections test** — `--scope` reported an optional scope granted at consent (full Drive) as missing. Fixed: the granted scopes are checked. (`ff6ab2d9a`)
- **Data sources** — a dev backend saved the user's My tasks and the Flowpad Support desk source into the project folder it ran from, and prod indexed them as second sources for the same accounts, so every task and ticket showed twice. Fixed: such sources always go to the user scope; the leaked files are removed. (`fe0b81cde`)
- **Chat status** — an answered question read as waiting for the user forever once the session had done enough later work. Fixed: the answer is looked for from where the question was asked. (`ee348d273`)

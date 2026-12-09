---
release: 0.2.287
from: v0.2.286
to: v0.2.287
source_hash: 3c59e3df21d905cf
---

# Flowpad 0.2.287 — bug fixes

- **Projects** — a shared project that arrived from the hub with no folder yet counted as hidden, because its empty path resolved to the backend's working directory. The app refused to make it current and never offered to set it up, Open on the invitation showed the project the user was already in, and the duplicate-name check skipped it, so a second project of the same name could be created. Fixed: a project with no folder is never hidden. (`fec193de2`)
- **Sessions** — a session's tab was disabled while its worker closed, so the panel jumped off the session and dropped its view mode. Fixed: only a closing shell disables its tab. (`7e5b3eca2`)
- **Sessions** — a status change broadcast a stale copy of the session, so the app forgot its mode and reopened it in the default one. Fixed: the stored session is announced. (`20873a009`)
- **Chats** — Chats opened from Stream Inbox always reopened in Advanced mode. Fixed: it reopens the last chat in its own mode. (`f0f00e8ec`)
- **forkit** — each fork's framed terminal saved a backend tab, so hidden forks showed in the main window and mounted a second terminal on the same PTY (Tab rows created for hidden forks). Fixed: a framed view saves no tab. (`282e84cab`)
- **Tabs** — showing a file by path and then by id opened two tabs for the same document (duplicate tab rows). Fixed: the id tab replaces the path tab, and a path with a record redirects to it. (`83d440ea4`)
- **File preview** — showing a rewritten file again only focused its tab and the preview kept the old page. Fixed: a re-show reloads it. (`deead5a7b`)
- **Session status** — a finished session read Unknown (later Inactive) after Claude Code's data-tracking lines. Fixed: those lines are bookkeeping. (`6423af12c`)
- **Workers** — a worker that died before its first line, or was killed, left its turn running and its tools behind; a pending question outlived its worker; a reused pid could read as alive. Fixed: workers are known by pid, session and start time; boot ends orphans; such turns end as interrupted. (`f7aa13e64`, `3a671608b`)
- **Backend** — an unfiltered list request built every row and read every session's transcript on the event loop, freezing the backend. Fixed: such lists run in SQL with their limit. (`91a598577`)
- **Backend** — a graph read whose data held half an emoji failed with a 500. Fixed: it is answered with a replacement character. (`4a67ea2f9`)
- **Backend** — PTY recovery built every live session (580 on prod) every 5 s; settled transcripts were re-read on every send; one task note polled every task source several times. Fixed: only watched sessions are built, settled transcripts are read once per change, a burst is one poll. (`47c008493`, `9c2b9c76b`, `591923e38`)
- **Projects** — a stale refresh that failed (e.g. a copied folder claiming a taken name) was retried and logged with a full traceback on every GET. Fixed: the failure is remembered until the source changes. (`297d35797`)
- **Desktop** — the hang watchdog killed healthy windows that were covered or on a slow machine, causing a restart loop. Fixed: silence is counted only while the page is visible, a hang needs two failed probes, and a heartbeat during a probe cancels the kill. (`b8a48307b`, `6713d1ffe`)
- **Browsers** — Open failed after Chrome relaunched itself under a new pid, and did nothing on a window already running. Fixed: the browser is found by its debug port and brought forward. (`81755cb9a`, `a0ee5f023`)
- **Browsers** — Set up refused every profile on macOS. Fixed: the profile folder is opened directly. (`733bbce04`)
- **Data sources** — a source's missing-scope check read the default (Drive) grant instead of its own. Fixed: it reads its own scope group's grant. (`0d89343c9`)
- **Mail** — a Hebrew iso-8859-8-i subject turned into replacement characters. Fixed: every charset decodes. (`383f80ce7`)
- **Calendar** — invites with a Windows time-zone name read at the wrong time. Fixed: they read right. (`72ae8b148`)
- **Help requests** — a request answered from the assignee's side stayed in "Asked of you" and in the badge, which counted every open request. Fixed: a reply moves the task, and the badge counts only what waits on you. (`2d0075f7c`, `6b1001bbc`)
- **Help requests** — the raised-hand counter and the inbox's Tasks count only counted the active project's tasks. Fixed: they count every project. (`31ec6acde`)
- **Help requests** — a help task's page was a bare stub without the request it came from. Fixed: it shows the request. (`2c583824e`)
- **Assistant** — a status about a reported problem went to the most recent conversation with that person instead of the one that raised it. Fixed: it answers in the originating conversation. (`f140929f1`)
- **Conversations** — Forward to worker never started when the picked project could not be saved on the task. Fixed: it starts in the picked project. (`4514bad5c`)
- **Conversations** — attaching a hub git repo failed (422), and an attached one showed as a raw id. Fixed: it attaches and shows its name and clone command. (`0daf3cb6e`, `757921ba5`)
- **Git** — Push and Pull flattened an unpushed merge, bringing back its conflicts and leaving the repo mid-rebase. Fixed: a merge is kept. (`8239e577b`)
- **Git** — plain git to the hub failed with a password sign-in while `flow git status` said signed in. Fixed: the token goes as Bearer, and an old git is named as the blocker. (`74f49347b`, `31e52383c`)
- **Sign-in** — a sign-in was sent to a hub that did not issue it, whose 401 wiped the stored sign-in. Fixed: a sign-in records its hub and goes only there. (`ea1c3f18c`, `7c015a7cb`)
- **Sign-in** — a command-line sign-in left the running backend disconnected with an empty inbox. Fixed: the running backend is asked to connect. (`c775112ab`)
- **Sharing** — a project backed by its own repository reached the hub with no origin, and one published to its hub repo could not be installed. Fixed: the origin is named through the owner action, and a hosted repo serves as origin. (`182b72862`, `6c1ee5603`)
- **Sharing** — an invited person did not show in the sender's member list. Fixed: the roster is read back after an invite. (`3869902e1`)
- **Sharing** — the roles picker allowed a role together with one it includes (Admin + Editor). Fixed: they exclude each other. (`b153d37a4`)
- **Files** — after setting up a shared project the Files panel opened an empty path until reload. Fixed: it follows the folder at once. (`c57a037f8`)

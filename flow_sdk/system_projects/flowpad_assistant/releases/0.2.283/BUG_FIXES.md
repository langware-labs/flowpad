---
release: 0.2.283
from: v0.2.282
to: v0.2.283
source_hash: 4480dbe43ab2d682
---

# Flowpad 0.2.283 — bug fixes

- **Live session** — a turn arriving while the host pressed Approve saved an older PENDING copy of the session row back over the approval: nothing approved, and that turn and every later one stayed parked. Fixed: the turn's fills are applied to the row as it is just before the save, so the approval stands. (`130847704`)
- **Live session** — adopting the request's PENDING snapshot while the host approved saved the older copy whole, sending the session back to pending with every turn parked. Fixed: the snapshot is merged onto the row as it is just before the save. (`fac8b5d21`)
- **Live session** — a host whose clock was behind the guest's lost its approvals: the guest ignored the host's snapshot as older than its own row and stayed pending. Fixed: a snapshot that moves a waiting row on is adopted whatever the clocks say. (`33defc644`)
- **API endpoints** — a desktop fired one chain request per token allocation (52) every 30s and again after each timeout, stalling the single-worker hub. Fixed: what an allocation serves is read from the listing; against an older hub each chain answer is cached and concurrent callers share one read. (`9d4119b6b`)
- **Stream Inbox** — starting a selection replaced the header rows, so the conversation list jumped. Fixed: the selection bar overlays the header and the list stays put. (`0ce5b4c22`)
- **Conversation catch-up** — a reply this machine sent while the hub listing was in flight was erased locally as "deleted on the hub" (a host answering 50 queued turns lost 31 of its own reply rows). Fixed: a message written or received after the listing was taken is kept. (`9215e2da3`)
- **Live session** — turns sent while the host was offline were stored on reconnect but never run; the session sat idle over a full queue until the guest sent another turn. Fixed: the catch-up drains the sessions this machine hosts. (`80a29b397`)
- **Live session** — a live-session request in a conversation created moments ago was refused with "this conversation has none" while the other member was still an invited email. Fixed: the request asks the hub for the roster once before giving up. (`c43ccdaee`)
- **Live session** — a session the host ran with no project had its row rewritten from a stale copy by every arriving turn, so a finished turn could read "running". Fixed: the row is no longer overwritten from the stale copy. (`f245f4370`)
- **Stream Inbox tags** — after Classify, Back landed on the run=1 history entry, ran the classifier again and pushed forward, so the inbox was never reached. Fixed: the run replaces its own history entry and Back returns to the inbox. (`1555c43e8`)
- **Startup index** — every restart after an install re-parsed all ~215 shipped assets (about 33s at full CPU holding the database write lock) because install stamps every file with a new mtime. Fixed: a shipped asset's byte digest is compared before re-parsing; unchanged bytes are skipped. (`2ff6679a5`)
- **Projects** — removing a shared project that was never set up deleted only the local row, and the sign-in sweep mirrored it back as a new project row. Fixed: the removal is remembered in the project's device state and the sweep skips it. (`f6ba3bc6e`)
- **Session status** — a terminal session whose turn ended with a background command or subagent still running showed the green "complete" check. Fixed: it reports "Working in background" until a later Stop reports no background work. (`98a5bfa49`)
- **Live session** — a host approving a session in a conversation whose project has no folder on her machine had every prompt fail with "the host's project has no folder to run in". Fixed: the folder is chosen at Approve and every turn: the session's project, else the conversation's, else the instance's temp folder. (`40f0e6580`)
- **Dependencies** — a dependency was indexed only when first linked, so skills it gained or lost after a git pull never reached the project (stale records kept); ids written into tracked files also made the next pull refuse. Fixed: a dependency is re-indexed when its commit moves, records whose file left are removed, and git checkouts are indexed read-only. (`2f011b267`)
- **Warnings** — Install on a worker CLI update said it was done but the card stayed: an npm/brew copy got a second CLI beside it and the version was never re-read. Fixed: the update runs through the manager that owns the running copy and the version is re-read when the run ends. (`f511fa8b0`)
- **Agents** — launching a shipped agent (diagnose) wrote mcp.json files into the product source folder (site-packages on an install). Fixed: the MCP copy is skipped for a shipped agent. (`1dee60815`)
- **Browser kinds** — a LinkedIn source stopped on wrong_browser, and a later change of the default browser moved running sessions. Fixed: a session keeps its own browser, and a message channel reads through the profile it names. (`350551a63`)
- **Data sources** — a message channel added with a project open was saved into that project's folder and committed with it, becoming a setup requirement of the project. Fixed: a person's message channel is saved for Me; Project is an explicit choice. (`01d74e2bd`)
- **Browser menu** — the extension row said "Profile not found" when macOS privacy blocked reading the browser's profile list. Fixed: profiles are read off their folders when the list cannot be read. (`3fe4ecba7`)
- **Sessions list** — a session stopped mid-turn showed Unknown for good, because the empty status from its first read was remembered. Fixed: only a final status is remembered; the row settles on Inactive. (`af9946374`)
- **Project list** — a project mockify made for a mock was listed in the project menu like any project. Fixed: mock projects carry a scratch mark and the menu leaves them out. (`e9c5e890f`)
- **Hub navigation** — on a hub-only server a click whose pointer lacked the hub page (a message in a hub conversation, its back arrow) produced a desk URL and landed on the hub home. Fixed: such a pointer is moved to the served page, keeping the view. (`9ca2e77d8`)
- **Out of tokens** — a spent hub cost or token budget was treated as a rate limit, and the session kept trying the spent source. Fixed: it is classified as budget_used, the source is refused until money is left, and the Upgrade screen opens. (`8464bd448`)
- **Git changes** — Remove on a file whose name has a space (or a non-ASCII letter) reported a delete that never happened, and line counts were wrong, because the quoted path was kept. Fixed: the status parser unquotes each path. (`788a287e6`)
- **Connection** — after sleep/wake, an older socket closing removed the newer socket's registration: the page stayed connected but got no pushes, and a terminal took keystrokes with no output until reload. Fixed: cleanup runs only when the closing socket is the one registered for its id. (`2a6ca9cd4`)
- **mockify** — on a phone a mock screen was clipped at minimum zoom and the docked journey bar covered its bottom. Fixed: the page scrolls there and ends below the docked bar. (`a69026ad8`)

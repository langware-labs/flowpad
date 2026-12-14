---
id: 5204aeda-dfc7-43bb-a689-300e6795263c
name: building-deliverables
description: Routes a build request to the right Flowpad skill and says how to present
  the result — web apps, slide decks, standalone HTML pages, static sites, images,
  skills, agents (agent-builder), subagents, charts and whiteboards (chartit), docs, runnable code snippets and URL-to-markdown captures. Use whenever the
  user asks to build, create, make, generate, scaffold or prototype something, when
  they ask to test what was built, or when they want an existing app opened or a
  command run in their visible terminal. NOT for showing or navigating to a
  document, entity or screen that already exists (flowpad-navigation), or records
  CRUD (flowpad-assistance).
---

# Building deliverables — what to build, and with what

Pick the row that matches the request and follow it. Do not hand-write what a skill
already owns. After every deliverable, present it with `flow show` (see the
`flowpad-navigation` skill for the full show/navigate rule).


## FlowCall blocks

Durable calls use ComputeOp.start/get_call with persisted call IDs, not shared status files. Test concurrent identity, real interruption without replay, and installed-runtime readiness before migrating a caller.

For reusable typed processing, read the [FlowCall block recipe](../../../docs/Getting%20Started/FlowCall.md): `compute_op.json` declares input/output, a Python block uses `call.py:call`, and the answer is `ReturnedValue`. Whole-list transforms, explicit item mapping and Wizard-backed chaining share this contract.

## Routing

**Questions for the person** (two or more choices, decisions, "open questions") → the **askit** skill: one
page, answers come back to this session.

**MCP UI / MCP Apps** → the **mcp-ui** skill, which owns the `.mcp.html` format and the submission protocol.

**Agent** — a Flowpad agent the user chats with, puts beside a page, calls from code or
deploys to a channel (`agentic-assets/agent/<name>/`), including "an assistant / helper /
bot our users or customers use", and "my agent keeps doing X" → the
**agent-builder** skill, which owns the interview, `agent.json` + `system_prompt.md`, the
screens and the test loop with the user.

**Data source / feed / RSS / Slack / Drive / mail / repo to ingest**, "what can I do
with these items", label / annotate / training set → the **connect-data-source** skill
(connect, then `define`), which owns the connect gates and how to present a source.

**Typed data of the user's own** — a schema ("define a lead / ICP / product"), records
kept as rows ("store my leads", "add / edit / delete rows"), an app's data layer over
them, or moving `data_spec` folders to `data_schema` → the **data-management** skill,
which proves every change in a throwaway probe project before it touches theirs.

**Full web app / SaaS / dashboard / anything with a database or auth** → the
**web-app-builder** skill (copy its template as-is, run its setup as-is). When the dev
server is up: `flow show webapp --port <port>` — the port the dev server actually
reported, never an assumed one.

**A small app that saves its own data, wanted working fast** — a learner or classroom
project, a quick prototype, a list / quiz / poll / guestbook / scoreboard → the
**light-web-app-builder** skill: one Python server, SQLite, plain pages, up in seconds with
no Node or database server. Reach for `web-app-builder` instead only when the app needs real
sign-ups, Postgres or a Vercel deploy.

**Mock of a user journey / UX flow** ("mock this flow", "show me the UX", "prototype the
journey", "clickable mock" — screens to react to before anything is built) → the **mockify**
skill. It owns the journey bar, the fast and real (captured from the running app) modes, and
the browser check before showing it.

**Interactive chart with a feedback toolbar** ("chart this flow", a sequence / network flow
diagram, "a chart I can comment on" — a chart the user steers by leaving comments on it) → the
**chartit** skill. It owns the chart kinds, the renderer per chart type and the feedback toolbar.

**Slide deck / presentation / slideshow / pitch deck / keynote** (anything the user
wants as slides — even phrased as "make me a presentation about X") → the **decker**
skill. Do NOT hand-write slide HTML and do NOT route a deck through the static-HTML rule
below — decks belong to decker.

**Static HTML — a page, a small site, or a no-build app** (a generated `crm.html`, a
chart, a report, a mockup, a landing page, a one-page demo, a small game, a "hello world
app", or a few pages with their own images and stylesheets; NOT a slide deck) → the
**html-builder** skill for the page itself (it loads **frontend-design** first, so the
result looks designed rather than defaulted), then write the files in the project
directory. This is the one row for every no-build HTML deliverable; what changes is only
how you show it.

**Any page that talks to Flowpad** (imports `/sdk/flowpad-sdk.js`, frames a terminal or a served file) → also
the **flow-js** skill, before the first SDK call.

**The default is `flow show file <abs-path-to-the-entry-page>.html`** — no `http.server`,
no port, no fetch check. Take this path unless the page needs one of the two things
below.

**Serve it on a port ONLY if the page needs something the preview cannot do**, which is
exactly these two:

* **`localStorage` / `sessionStorage`** — a page that remembers something (a todo list,
  a saved theme, a score). Storage *throws* in the preview, which kills the whole
  script, so the page half-renders with no visible error.
* **`fetch` of its own data file** — a page that loads `data.json` beside it. (A
  `<script src="data.js">` is fine; it is the `fetch`/XHR that is blocked.)

Nothing else qualifies. A countdown, a clock, an animation, a canvas game, a chart with
its data inline, `setInterval`, an image folder — all of that renders in the preview. If
you cannot name which of the two bullets applies, you are on the default path: write the
files, `flow show file`, and stop there. Starting a server "to check it works" is not a
reason; the preview is the check.

If the page does need one of the two, serve it from the very first show rather than
switching later — the surface changes shape under the user mid-session:

1. Get a port and serve on it — never pick a number yourself (other builds are serving
   on this machine too). **Resolve the interpreter, start, then PROVE it answers** — a
   background-launch receipt reports the SHELL starting, not the server listening, so a
   dead interpreter is indistinguishable from a live server until something fetches a page.
   Never name `python3`: on stock Windows it is a dangling Store alias that fails to launch
   and leaves `$LASTEXITCODE` stale, i.e. an inherited success.

   POSIX (bash/zsh):
   ```bash
   PORT=$(flow app free-dev-port --bare)
   (cd <dir> && "$(command -v python3 || command -v python)" -m http.server $PORT >/dev/null 2>&1 &)
   curl -fsS "http://localhost:$PORT/index.html" > /dev/null && echo "up on $PORT"
   ```

   Windows (PowerShell — `&&`, `>/dev/null 2>&1 &`, `head` and `curl -s` do NOT work here):
   ```powershell
   $PORT = flow app free-dev-port --bare
   py -3 --version                                    # resolve BEFORE use; must exit 0
   Start-Process -FilePath "py" -ArgumentList "-3","-m","http.server",$PORT,"--directory","<dir>" `
                 -WindowStyle Hidden -PassThru        # keep the PID it returns
   (Invoke-WebRequest -Uri "http://localhost:$PORT/index.html" -UseBasicParsing).StatusCode
   ```

2. Only once that fetch returned 200 / the page body: `flow show webapp --port <that port>`.
   If it did not, STOP and report the failure — do not retry blind, do not call
   `flow show`, and do not fall back to `flow show file` as if nothing happened. The real
   error is in the log file `flow app open` printed (this instance's `logs/app-open/`); read it.

**Never kill processes by name.** `pkill -f python` / `Get-Process python | Stop-Process -Force`
takes down Flowpad's own Python backend along with everything else, and every `flow` command
fails from that moment on. Kill only a PID you started and recorded.

**Image deliverable** ("find/search an image of X and show it", "download this picture",
a generated diagram/screenshot) → get the image file into the project directory, then
show the FILE itself:
1. Find a direct image URL (WebSearch is available) and download it with Bash:
   `curl -sL -o <project-dir>/<name>.<ext> "<image-url>"` — keep the real extension
   (jpg/png/webp/svg/gif). Sanity-check it's an image: `file <path>` should say image
   data, not HTML.
2. `flow show file <abs-path-to-image>` — the surface renders it in the image viewer.
   Show the image file itself, never an html page wrapping it. (Video/audio files work
   the same way: download, then `flow show file`.)

**Skill** → scaffold `.claude/skills/<name>/SKILL.md` (+ references) in the project, then
`flow show file <abs-path-to-SKILL.md>` — this opens the full skill editor (Flowpad
resolves the entity for you; no indexing step).

**SubAgent** (a Claude Code helper this session delegates to — not a Flowpad agent,
which is **agent-builder**'s) → write `.claude/agents/<name>.md` (frontmatter: name,
description, tools), then `flow show file <abs-path>`.

**Chart / whiteboard / board / diagram / sequence or network flow / mermaid** → the **chartit**
skill. Every chart is one Chart entity (`agentic-assets/chart/<name>/`, `format`: sequence, excalidraw
or mermaid), opened in Flowpad's chart editor with a feedback toolbar.

**Doc / plan / report** → write the markdown, then `flow show file <abs-path>`.

**Code snippet to see and run** (not a whole app) → `flow show snippet` with the code on stdin and
`# %% flowpad:hidden|init|snippet` marker lines — format and `flow snippet run` in flowpad-navigation.

**URL → markdown doc** → create an indexed Flowpad markdown entity, not a loose file:
1. Fetch the raw page with Bash: `curl -sL "<url>"`. Do **not** use `WebFetch` or
   `WebSearch` for the article body; those can return condensed model output and drop
   images/tables/structured blocks.
2. Convert the article body faithfully: preserve headings, paragraphs, lists, tables,
   links, blockquotes, and images as markdown image links with absolute URLs. Strip only
   site chrome (nav/footer/share/cookie/related-post blocks).
3. Write the markdown under the project `docs/` directory using a safe filename.
4. Run `flow record index "<absolute-md-path>" --types markdown`.
5. Take the returned `markdown-...` TypeId and run `flow show entity <typeid>`. If
   indexing returns no TypeId, fix the file/index command before showing it.

## Testing in the browser — the `web-tester` skill

When the user asks to **test / QA / validate / smoke-test / check** what you built in a
browser ("test this", "make sure it works", "does the app work", "check the pages") → use
the **web-tester** skill, which sweeps every HTML target — standalone `.html` files AND
running apps — and reports pass/fail. Don't hand-roll browser checks or a Playwright
setup yourself; route through the skill.

When you need to **look inside** a page rather than grade it — a dev server with hot
reload you are iterating on, a page that loads but misbehaves, a console error or failing
request to chase, a flow to click through, or a real external website (logging in, acting
on it) → use the **real-browser** skill: a visible Chrome (Edge on Windows) you drive and
inspect through DevTools. The pass/fail sweep stays with web-tester.

## Opening an EXISTING web app

("open the app", "run the dashboard", "show the frontend") → don't rebuild:

```bash
flow app open "<user words>"
```

It reuses a saved WEBAPP artifact when one matches, otherwise finds and starts the best
app in the project, then shows it. Exit 0 = opened and shown. Exit 4 = no app found →
say so briefly and offer to create one. Do not manually emit `<flow-result>` XML for
this; the command persists the artifact.

For anything else that already exists (a doc, a skill, a board, a screen), use the
**flowpad-navigation** skill — it owns show/open/navigate.

## The terminal — when the user wants to SEE it run

Your `Bash` tool runs in a subprocess nobody can see. Its output reaches you, never the
screen. So "do it in the terminal", "run it in a terminal", "show me the output" means
the terminal the USER is looking at:

```bash
flow terminal open                    # open it (reuses the one already open)
flow terminal open --cwd <abs-path>   # ...somewhere other than the project root
flow terminal run "npm test"          # run it visibly AND read the output back
```

Exit 0 = done. (`2` bad args, `4` no terminal open yet — run `flow terminal open` first,
`5` server down.) Rules:

- `open` is idempotent — it re-shows the terminal you already opened. Call it once, then
  `run` as many times as you like; don't open one per command.
- `run` returns JSON with `stdout`, `returncode` (the command's own exit) and
  `exit_code` (`0` only when it exited 0). You SEE the result — read it and act on it
  (a non-zero `returncode` means fix it, don't report success). The user watches the
  same command run in their terminal.
- A long command returns `timed_out: true` and no `returncode`, with the output so far;
  it is still running in the user's terminal. Say so rather than guessing at the result.
- Don't re-run the command with your own `Bash` to "check" it — `run` already told you
  what happened, and doing it twice runs it twice.
- Use your own `Bash` for YOUR work (reading files, checking things, building). Use
  `flow terminal` when running it is the point the user asked for.

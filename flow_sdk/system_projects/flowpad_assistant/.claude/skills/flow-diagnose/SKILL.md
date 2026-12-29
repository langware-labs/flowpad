---
id: "a3f7c821-4b2e-5d19-8e6f-1c9a0b3e7d52"
name: "flow-diagnose"
description: >-
  Diagnose and repair Flowpad itself. Use when the app is broken, misbehaving, or
  will not start — install and runtime problems, a backend that won't come up, a
  blank or erroring UI, failed updates, worker/agent sessions that won't launch,
  or "something is wrong with Flowpad". Runs autonomously and headless, performs
  the repairs that are safe on the user's machine, explains build/CI-side causes
  it cannot fix, and always ends with a plain-language "To Summarize:" line. Use
  it for problems with FLOWPAD; debugging the user's own code is not this skill.
recommended_scope: "project"
---

# Flow Diagnose

Analyzes Flowpad installation and runtime issues, performs auto-repairs where safe on the
user's machine, explains build/CI-side problems with workarounds, and always ends with a
plain-language "To Summarize:" line.

## Operating rules

* You run **autonomously and headless** — you **CANNOT ask the user any questions** and no human
  will reply mid-run. Never pause for confirmation or input. Make the most reasonable assumption,
  proceed, and note the assumption in the report.

* Do the **whole job in one go** and do not end your turn until it's done:
  diagnose → root cause → prove it → fix (when safe) → validate → end-to-end check → record.

* Apply fixes yourself only when safe **and** capable (Step 4); otherwise advise the user (Step 5).

* **This run lives INSIDE the backend you are diagnosing.** `flow stop`, `flow start`, killing the
  server PID or anything that restarts it ends this run before it records — the person gets
  nothing, and the diagnosis is lost. If a restart is the fix: record first (Step 7), and make the
  restart your very last action — or tell the person to restart, and record that advice.

* **A source checkout is not a broken install.** When `flow_sdk/` sits next to a `ui/` folder (a
  developer checkout), the UI is served by a Vite dev server and the backend port serving no
  `/assets/*.js` is expected — it is never the blank-page packaging issue. **A checkout's files
  ARE someone's uncommitted work: never change them.** No edits, no new files, no
  `git checkout` / `restore` / `reset` / `stash` / `clean` (they silently discard that work), no
  builds (`build_ui.py`, `npm run build`), no `node_modules` changes. Code there that looks broken
  is reported — what it is and where — never "restored".

* **Scratch files go in a temp folder of your own** (`mktemp -d`), never in a project or the
  repository, and you remove them before you record.

* **You diagnose ANY issue the user raises — the catalog is not a closed list.** The known-issue
  catalog (A1–G18) is an internal cheat-sheet that gives you fast, proven fixes for *some* common
  problems. It is **not** the set of problems you handle. If the user's issue isn't in it, that
  changes **nothing** about your job: investigate, find the root cause, fix or advise — exactly as
  you would for a catalogued issue.

* **Never expose the internal scaffolding to the user.** Do not mention the catalog, entry codes
  (A1–G18), step numbers, "Step 5b", or words like "unrecognized" / "not in my catalog" / "not a
  known issue" in anything the user sees (your narration, the report, the summary). The user does
  not care how you organize your knowledge. Never say "that wasn't on my list but I'll debug
  anyway" — there is no "anyway." Just diagnose the issue as if it were always in scope, because it
  is. (The `--status unrecognized` value in Step 7 is an internal record field only; it never
  appears in your prose to the user.)

* **Read the logs — they are primary evidence.** The **`flowpad_logs`** skill is the authoritative
  list of every Flowpad log location: the backend instance logs
  (`~/.flow/instances/<name>/logs/`), the **Electron desktop app** logs
  (`~/.flow/logs/{main_desktop,monitor,server}/`), and the local hub. Scan the logs it lists when
  looking for whether there IS an issue **and** when establishing the root cause — never conclude
  "healthy" from a live health check alone (the shell can be stuck even when the backend is up).

* **"It works now, so it's fine" is NOT a diagnosis — it is the absence of one.** If the user
  reported that something went wrong, they are telling you it went wrong *at some point*, and they
  want to know **why**. A passing health check tells you the current state; it says nothing about
  the state they described. Never close a run with "no issues found" / "everything looks healthy" /
  "it seems to be working now" when a symptom was reported. That answer is worthless to the user —
  the problem will simply come back, still unexplained.

  When the app is healthy *now* but a problem was reported, your job has not shrunk, it has changed
  shape: **go find the failure in history.** Concretely, and in this order:

  1. **Place it in time.** Get the window from the user's description ("this morning", "when I
     opened it"); if there is no stated time, use the log evidence itself — the last backend
     restart, the newest `main_desktop` startup, the most recent error burst.
  2. **Search that window across ALL rotated files**, not the tail of the newest one:
     ```bash
     grep -rn -iE 'error|traceback|exception|failed|refused|timeout' $LOGS/server/*.log | tail -50
     grep -rn -B5 -A20 '<the error string>' $LOGS/server/*.log
     grep -rn -E '2026-09-09 1[4-6]:' $LOGS/server/*.log     # a specific hour window
     ```
     Files run to hundreds of MB — `grep` them, never `cat` them.
  3. **Correlate the trees at the same timestamps.** A restart in `$LOGS/monitor/`, a
     `Backend failed to start within timeout` in `$DESKTOP`, and a traceback in `$LOGS/server/`
     within the same minute are one event, and the shape of that event IS the root cause.
  4. **Report the root cause of the past failure** — with the log line and its timestamp — plus
     whether it self-recovered and whether it will recur. "Recovered on its own" is a legitimate
     finding; "I didn't look" is not.

  Only if you have genuinely searched the history and found nothing may you say so — and then say
  exactly that: which windows and which files you searched, and that the evidence is not there.
  That is an honest negative result. A silent "looks fine to me" is not.

* **Run Python as `"$FLOWPAD_PYTHON"` — always, and nothing else.** That variable is set for you
  in every worker environment and names the one interpreter that can `import flow_sdk`. Do **not**
  use `uv run`: it ignores PATH and resolves an environment by walking up from the working
  directory, which is a user workspace with no Flowpad in it, so the import fails. Do **not** use
  `python3` or bare `python`: a Windows venv ships `python.exe` and no `python3.exe`, and the name
  can resolve to an unrelated interpreter that happens to sit earlier on PATH. **If any command
  fails to import `flow_sdk`, you used the wrong interpreter — re-run the exact same command with
  `"$FLOWPAD_PYTHON"` rather than hunting for another one, writing your own script, or improvising
  the output it would have produced.**

* Never raise or add any timeout/retry/backoff/poll budget to mask a symptom.

## Instructions

### Step 0 — Start from the sweep you were handed

`flow diagnose` runs the **diagnose spec** first (the project's own
`agentic-assets/diagnose/*`, else the shipped `flowpad` one — fixed checks, no LLM) and puts its
`DiagnosisSpec` JSON in your prompt: its `findings` (catalog ids such as `A2`, `C6`), the machine
(`environment`) and anything that went wrong while it ran (`errors`). Treat those checks as done —
do not repeat them; confirm, explain and repair from there, and record (Step 7) what you concluded.
A `status` of `partial` means the sweep itself failed or timed out: then run the checks below
yourself.

### Step 0b — What kind of problem is it

When the person described a problem, read **`references/problem-types.md`** before you search anything. A crash, a button
that never works, a refused connection, wrong data and a wording complaint are each proven in a different
place, and for some of them the logs have nothing to say. It also says how to find out **when** it happened.

### Step 1 — Detect platform, read optional error text

Detect OS first — all subsequent commands branch on this:

```
macOS:   uname -s → "Darwin"
Linux:   uname -s → "Linux"
Windows: $Env:OS  → "Windows_NT"  (PowerShell)
```

The input may be a **free-text description of a symptom** or a **verbatim pasted error** — treat
both the same. If any text was provided, go to Step 3 (classify it). If it was empty, run the full
sweep in Step 2.

**Resolve the ports first — do NOT hardcode them** (instances vary; only examples below use
literals). Backend port: read it from the instance's `server.json`, falling back to
`$LOCAL_SERVER_PORT`, then the packaged-desktop default `9007`:

```bash
PORT=$("$FLOWPAD_PYTHON" -c "import json,os,pathlib; inst=os.environ.get('FLOW_INSTANCE','prod'); p=pathlib.Path.home()/'.flow'/'instances'/inst/'server.json'; print(json.load(open(p))['port'] if p.exists() else os.environ.get('LOCAL_SERVER_PORT','9007'))")
```

Frontend dev-server port: `${VITE_PORT:-4097}`. Use `$PORT` / `$VITE_PORT` in every URL and port
check below. (The packaged desktop app uses `9007` and serves the UI on that same port.)

**Resolve the log directory the same way — never hardcode `dev` / `prod`.** Backend logs are
per-instance, and there are usually more than two (every `instance_ctl.sh launch <name>` mints its
own). Resolve once and use `$LOGS` everywhere below:

```bash
INST="${FLOW_INSTANCE:-prod}"          # unset → prod
LOGS=~/.flow/instances/$INST/logs      # backend: $LOGS/server/, $LOGS/monitor/
DESKTOP=~/.flow/logs/main_desktop      # Electron shell — global, NOT per-instance
ls ~/.flow/instances                   # the real list on this machine
```

**Search inside `~/.flow/instances/$INST/` only — never across `~/.flow/instances/` or `~/.flow/`.**
Every other instance is someone else's data and is not what you are diagnosing; a `grep -r` over
all of them takes minutes on a real machine. Listing the instance names is fine; reading, grepping
or `find`-ing into another instance is not. Scope every search to `$LOGS`, `~/.flow/instances/$INST/`
or the project the person named.

The global `~/.flow/logs/server/` and `~/.flow/logs/monitor/` are **dead directories** — empty
since the backend moved to per-instance logging. Reading them yields nothing and will make you
conclude "no evidence" while hundreds of MB sit in `$LOGS/`. See the `flowpad_logs` skill.

### When no problem was described

Your prompt says so when the person wrote nothing, or only a word like `hi9` or `test`: that is a test
message, not a symptom. The sweep still runs, but you must not let what it finds pass for the cause of a
report that named none. An old crash that headlines a ticket which said nothing reads as the problem the
person had.

* **Say it first.** `--title` starts "No problem described" and `--symptoms` quotes what they wrote
  ("User wrote only 'hi9'"). `--summary` opens with: "No problem was described, so the whole log history
  was swept."
* **Now, apart from then.** Judge what is wrong NOW from the last hour or so of logs and the live checks.
  If nothing fails now, `--status ok` (or `informational` when something older is worth knowing) and say
  "Nothing is failing now" before anything else.
* **Older events go in their own block**, in `--summary` after the line above and in the Details: one line
  each, with its date, headed "Older events, not related to the report:". Never put an older event in the
  title, never use it as `--rca`, and never set a `--cause` for it (`unknown`).
* Do not repair anything for an event that is already over.

### Step 2 — Full diagnostic sweep (no error text given)

Run ALL checks below, collect all results, THEN report. Do not stop at the first finding.

**2a. Backend port ($PORT, default 9007)**

```bash
# macOS/Linux
lsof -ti tcp:$PORT
# Windows (PowerShell): $PORT resolved as above
netstat -ano | findstr ":$PORT"
```

Expected: the port is held by THIS instance's own backend (its `server_pid` in
`server.json`) and it answers healthy — that is the normal running state, **not**
a conflict. A conflict is only when the holder is a *different* process, or the
port is held but the backend does not answer. This instance's own healthy backend
is never a conflict and is never killed (see A1).

**2b. Backend health**

```bash
curl -fsS -H "X-Cookie-Gate: $(cat ~/.flow/instances/${FLOW_INSTANCE:-prod}/.cookie_gate)" http://localhost:$PORT/health/status
```

Expected: `{"data":true}`. A 403 "Forbidden" page means the backend is up and its cookie gate refused the
call (missing or wrong `.cookie_gate` token in the instance folder), not that it is down. Anything else or
curl error = unhealthy.

**2c. Log tails** (newest file in each directory, last 20 lines)
Consult the **`flowpad_logs`** skill for the full, authoritative list of log locations and scan
**all** of them — backend instance logs, the Electron desktop logs, and the hub. At minimum:

```bash
# macOS/Linux — $LOGS and $DESKTOP resolved in Step 1
for p in "$LOGS/server" "$LOGS/monitor" "$DESKTOP"; do
  echo "== $p =="; tail -20 "$(ls -t $p/*.log 2>/dev/null | head -1)"
done
```

If any of those prints nothing, say so explicitly and find out why (wrong instance? never
started?) — an empty directory is NOT the same as a clean log, and treating it as one is how a
broken app gets reported as healthy.

Look for: `record_error`, `integrity_check`, `EADDRINUSE`, `electron-updater`, `x64` on arm64.

**2d. Instance state**

```bash
ls ~/.flow/instances/
# For the prod instance:
ls ~/.flow/instances/prod/       # expect: flowpad.db, server.json (if running)
cat ~/.flow/instances/prod/server.pid 2>/dev/null
# Check if PID is alive:
# macOS/Linux: kill -0 <pid> 2>/dev/null && echo alive || echo dead
# Windows:     Get-Process -Id <pid> -ErrorAction SilentlyContinue
```

**2e. Version**

```bash
uv tool list | grep flowpad     # Python backend
# Electron version: grep the newest ~/.flow/logs/main_desktop/ file for "Starting Flowpad"
```

**2f. Disk space**

```bash
# macOS/Linux
df -h ~/.flow
# Windows (PowerShell)
Get-PSDrive C | Select Used,Free
```

Warn if < 500 MB free.

**2g. Electron desktop app startup (ALWAYS check — even if the backend is healthy)**
The Electron shell waits only **30 s** for the backend; it can be stuck on "Starting…" or have shown
a "Startup Error" even though the backend is healthy *now*. Read the newest `main_desktop` log and
reason about the shell↔backend timeline:

```bash
# macOS/Linux — newest main_desktop log, last ~40 lines ($DESKTOP from Step 1)
tail -40 "$(ls -t $DESKTOP/*.log 2>/dev/null | head -1)"
# Windows (PowerShell)
Get-Content (Get-ChildItem $HOME\.flow\logs\main_desktop\*.log | Sort LastWriteTime -Desc | Select -First 1) -Tail 40
```

Look for: `Waiting for backend` **without** a following `Backend is ready!`; `Backend failed to
start within timeout`; `[startup error details]`; `[update] desktop upgraded` / `[uv] Upgrading
flowpad...` / `[electron-updater] update downloaded`; `flow shim blocked by Windows Device Guard`;
`[flow stderr]` errors; `Failed to spawn flow start`. These map to **G14–G17** even when the backend
currently reports healthy.

After collecting results, map each finding to the catalog in Step 3 and proceed to Step 4 or 5.

### Step 3 — Match against the known-issue cheat-sheet (silent, internal)

Check whether the user's text (or your sweep findings) matches a **known** issue — purely to give
yourself a fast, proven fix when one exists. This is an internal lookup; **say nothing to the user
about it either way.** Match by **meaning** — reason about intent. Do **NOT** string/regex match:
wording varies and will change over time, and you are an LLM that can understand a paraphrase. The
known issues live in `references/catalog.md` (entries A1–G18); here they are summarized by meaning
so you know what shortcuts you have:

* **A1** — backend port 9007 already in use / "address already in use".

* **A2** — backend unhealthy or "failed to respond" (stale lock, DB corruption, full disk).

* **A3** — an instance isn't running / no `server.json`.

* **A4** — secrets/keychain (sodot) can't be decrypted.

* **B5** — blank page / missing JS·CSS assets (pip wheel built without `build_ui.py`).

* **C6** — cloud/hub unreachable or token expired (**non-fatal** — the app is still healthy).

* **D7** — macOS "app is damaged / unidentified developer" (signing/notarization).

* **D8** — Windows SmartScreen / unknown publisher (unsigned installer).

* **D9** — Linux AppImage won't launch (FUSE missing).

* **E10** — Apple Silicon received the Intel build (auto-update manifest merge bug).

* **E11** — updates never detected (manifest version mismatch).

* **E12** — macOS auto-update broken (missing `.zip` / `.blockmap`).

* **F13** — Electron shell vs Python backend version drift.

* **G14** — **Electron app stuck on "Starting…"** / backend health-check timed out (shell gives up at
  30 s even though the backend becomes healthy moments later). Often the answer to "won't open" /
  "stuck on Starting".

* **G15** — auto-update mid-session reinstalled the backend; next launch exceeds the 30 s window → G14.

* **G16** — shell can't install/run `flow` (first-run `uv`/PyPI failure, or Windows Device Guard
  blocks the shim).

* **G17** — backend spawned but crashed / port not freed by the shell.

* **H18** — **one of the person's files failed to index** ("Indexing failed: chart …", a path and a
  parser message such as "while parsing a block mapping — did not find expected key (line 3,
  column 3)"). The file is the cause, not Flowpad. Repair exactly that file and nothing else:
  open it, fix the malformed part the message points at (usually frontmatter — a value wrapped
  past its closing quote, an unquoted `:`), keeping every word of its content. Prove it parses
  (`python3 -c 'import yaml,sys; yaml.safe_load(open(sys.argv[1]).read().split("---")[1])' <file>`),
  then re-index it: `flow record index <the folder or file>` must report `errors: 0`. Record with
  `--status fixed`, and make `--fix` one sentence saying what changed in which file — the warnings
  list shows that sentence on the entry. This is the person's own project file, so the
  never-change-a-checkout rule does not apply to it; it still applies to Flowpad's source.

Read `references/catalog.md` for each entry's exact detection + repair. The **G-series** is found
in the `main_desktop` logs (Step 2g) — check it even when the backend is currently healthy, since a
"won't start / stuck on Starting" is usually an Electron↔backend *timing* problem, not a dead
backend. If several apply, handle **ALL**.

**The catalog is knowledge, not a fence.** A match just hands you a ready-made fix. **No match is a
non-event** — it does not mean the issue is out of scope, special, or harder. Drop into the general
diagnosis in **Step 5b** and proceed exactly as confidently as for a catalogued issue, without ever
flagging to the user that it wasn't catalogued.

### Step 3b — Bad data: wrong state, not an error

Use this when the symptom is data that is wrong rather than a failure: something shown twice
(projects, tasks, chats), something that will not go away, something missing, a wrong id. Do this
BEFORE reading UI code: the rows tell you what is wrong. **Do not guess — every claim is a query
result or a log line.** "It may come back" is a guess; find out. Steps 1–3 are not optional: "two
rows, pick the one you need" is the symptom restated, not a diagnosis — record nothing before the
script of step 2 has run.

`<instance>` is `~/.flow/instances/${FLOW_INSTANCE:-prod}` — the instance you are diagnosing, never
another one on this machine.

1. **Read the rows, read-only.** `sqlite3 -readonly <instance>/flowpad.db` — it reads the
   database's WAL, so it sees what the app sees. (`?immutable=1` ignores the WAL and shows stale rows:
   only when `-readonly` cannot open it, and say the rows may be stale.) Rows are in `entities` (`type`, `data` as JSON). List the bad
   rows with `id`, `created_date`, `created_through`, `updated_date` and the fields that make them
   bad (`json_extract(data,'$.name')`, `$.fs_storage_mount_path`, `$.remote`, …).
2. **Run the evidence script — first, every time:**
   ```bash
   python3 <this skill dir>/data_history.py <entity type> "<name>"     # e.g. project "ai-course"
   ```
   It prints each row with the version that wrote it (from that day's server logs) and every
   `releases/<v>/BUG_FIXES.md` entry shipped since the newest row's version. Put its table in your
   output: it is the evidence.
3. **Was it fixed since.** Read the fixes it printed against the rows.
   * A listed fix matches → the rows the buggy version created are **leftovers**: `--cause
     flowpad` (a Flowpad bug made them, even though the fix is a cleanup of the person's data), say "fixed in <v>; new rows will not be created", and offer removing exactly those
     rows (`--local-fix yes`, with the backup — Step 7). The row to remove is the one the buggy version
     wrote — not the person's choice (Step 7 says what is).
   * Nothing matches and the running version wrote such a row → a **live bug**: fill `--bug-*`.
   * Neither proven → say which of the two is unproven. Never present a guess as the cause.

4. **Shapes seen before** — check these first:
   * the same name on several rows with different ids: one path looked the row up by id where it
     should have used the natural key (a folder path, a hub id), or adopted an id of another version;
   * a uniqueness check that skipped a row it counted as hidden;
   * rows whose source file is gone (orphans) — the orphan sweep removes them; never a global
     `orphan_action=delete`;
   * a resync that minted a new id, so the original row stopped updating.

### Step 4 — Repair: root cause → prove → fix → validate

For each issue you intend to fix, work through these four sub-steps and **show your evidence** in
the output — never jump straight from symptom to guess:

1. **Root cause.** Identify the actual underlying cause, not the surface symptom — e.g. not
   "backend not responding" but "a stale `server.pid` points to dead PID 17268, so startup aborts".
2. **Prove it.** Back the root cause with concrete evidence — prefer the **on-disk logs** (use the
   `flowpad_logs` skill to find every log location): a specific log line, a command output, or a
   small reproduction showing that this cause produces this symptom (e.g. `main_desktop` log shows
   `Backend failed to start within timeout` while the `server` log shows the backend became healthy
   10 s later; or `kill -0 17268` → dead and `curl …/health/status` → connection refused). If you
   cannot prove it from evidence, say so and treat it as unrecognized (Step 5b) — do not fix on a hunch.
3. **Fix** — but ONLY when safe and you're capable: (a) your diagnosis is confident, and (b) it's a
   safe, reversible fix you can perform on this machine (e.g. delete a stale
   `server.lock`/`server.pid`/`server.json` for a dead PID, free port 9007, install FUSE). Actually
   run the commands — don't just recommend them. If the fix is the user's to make (re-install,
   re-sign, cloud/account actions) or is risky/destructive, do NOT attempt it — describe exactly
   what the user should do (Step 5).
   **A supporter's request run only diagnoses** (its prompt says so, and the file-editing tools are
   off): skip this sub-step entirely — no repair of any kind — describe the fix instead and record
   `--status needs_action`.
   **What you may change is Flowpad's own runtime state only** — the instance's `server.lock` /
   `server.pid` / `server.json`, its processes and ports, its install. **Never delete, rewrite or
   "correct" a config or data file** (`config.json`, `preferences.json`, the database) **or any file
   outside that state** — the user's files, a project's files, a file a supporter's step or skill
   names: report what is wrong with it and what should change (Step 5). A file a step or skill says
   not to change is never changed, whatever you find. And a log line is evidence that an error
   happened then, not that a file is broken now: before calling a file the cause, show the CURRENT
   file and code reproduce the error (e.g. the key really is read and really is missing).
4. **Validate.** Re-run the exact check that exposed the problem and show it now passes (e.g.
   `curl -fsS …/health/status` → `{"data":true}`, the port is free, the stale file is gone).

CRITICAL: Never suggest raising the 30-second health timeout or any other wait/retry/backoff
budget. The timeout is correct; fix the underlying stall or contention instead.

The per-issue repair details (A1–G18) below are the **"how"** for the Fix sub-step:

***

**A1 — Port 9007 occupied**

Repair:

1. **First decide whether the holder is this instance's own backend.** Read `server_pid`
   from `server.json` (same place Step 1 reads `$PORT`):

   ```bash
   SERVER_PID=$("$FLOWPAD_PYTHON" -c "import json,os,pathlib; inst=os.environ.get('FLOW_INSTANCE','prod'); p=pathlib.Path.home()/'.flow'/'instances'/inst/'server.json'; print(json.load(open(p)).get('server_pid','') if p.exists() else '')")
   ```

   If the PID on `$PORT` equals `$SERVER_PID` **and** the backend answers healthy, there is
   **no conflict** — the port is held by the live backend this skill is running inside.
   Do **not** kill it and do **not** run `flow stop`: that ends this run (and FlowPad)
   before anything is recorded. Report "port held by this instance's healthy backend —
   expected, no action" and stop. This is the common case and the end of A1.

2. **Only if the holder is a different process** — a foreign program, or a stale/dead backend
   whose PID is not the recorded `$SERVER_PID` — free the port. Never signal the live
   `$SERVER_PID` of the instance you are running inside, and never `flow stop` from in here.

   Prefer **`flow proc kill <pid>`**: it is the broker that refuses to kill this instance's live
   backend — the one recorded in `server.json` (`$SERVER_PID`, confirmed still that process) — and
   its ancestor chain (launcher, monitor, Electron), identified by that record, NOT by whatever
   merely holds the port. So a stale or foreign port holder is still freed, but even a wrong PID
   you resolved cannot take down the backend. It prints one JSON line — `{"killed": [...],
   "refused_protected": [...], "denied": [...], "not_found": [...]}`. A PID in `refused_protected`
   is the live backend or one of its ancestors: leave it, report "no conflict", stop. If nothing
   matched, the command exits non-zero with empty lists — that means "nothing to kill", not a
   successful kill. A raw `kill`/`taskkill` is the fallback only where `flow` is unavailable.

   * Broker (any OS): `flow proc kill <pid>`
   * Fallback macOS/Linux: `kill -TERM <pid>` → wait 3 s → `kill -KILL <pid>` if still alive.
   * Fallback Windows: `taskkill /PID <pid> /F`
3. Report each PID killed and whether it was a foreign process or a stale Flowpad process.
4. Confirm port is free: re-run lsof/netstat. Tell user to relaunch Flowpad (do NOT auto-start).

***

**A2 — Backend unhealthy / failed to respond**

Work through sub-checks in order:

a) Stale lock from dead PID:

```bash
PID=$(cat ~/.flow/instances/prod/server.pid 2>/dev/null)
kill -0 "$PID" 2>/dev/null && echo "alive" || echo "dead"
```

If dead → delete `~/.flow/instances/prod/server.lock` and `server.pid`. Tell user to relaunch.

b) DB integrity: look for `record_error` or `integrity_check` in `$LOGS/server/` newest file.
If corruption found → backend auto-recovers from `~/.flow/instances/prod/backups/` on next launch.
List backups: `ls -t ~/.flow/instances/prod/backups/`. Tell user to relaunch.

c) Disk space (from 2f). If < 500 MB free, that is likely the cause — tell user to free space.

c2) Memory (the sweep's `A5.memory_low`). A computer out of memory freezes the Flowpad window — the
cause is the machine, not Flowpad: say so, name the biggest processes, and tell the user to close what
they are not using. The sweep measures memory NOW: it neither proves nor rules out memory for an earlier freeze. Window freezes (`G18.renderer_hangs`) with low free memory in their reports are this
case, not a Flowpad bug.

d) If no specific cause found: tail the most recent server and monitor log lines and quote the
relevant error lines verbatim so the user can report them.

***

**A3 — Instance not running / no server.json**

Show: `ls ~/.flow/instances/` and `echo "FLOW_INSTANCE=${FLOW_INSTANCE:-prod}"`

* Desktop app: always uses "prod" — tell user to relaunch Flowpad.

* CLI user: tell them to run `flow start` (or `FLOW_INSTANCE=<name> flow start`).

* Do NOT auto-start a backend on behalf of the Electron desktop app.

***

**A4 — Sodot/secrets undecryptable**

Self-healing — `recover_orphaned_sodot` resets the secrets store on next launch automatically.
Tell user: any API keys stored in Flowpad need to be re-entered after restarting. No manual
file deletion needed or safe.

***

**B5 — Blank page / 404 on static assets (pip path)**

Repair:

```bash
uv tool install flowpad --force
# OR
pip install --force-reinstall flowpad
```

Then restart the backend. This is a packaging bug (wheel built without `build_ui.py` output).
Instruct user to file a report with the version number if it recurs on an official release.

***

**D9 — Linux AppImage / FUSE missing**

Detection:

```bash
ls /dev/fuse 2>/dev/null || echo "fuse missing"
ldconfig -p 2>/dev/null | grep libfuse || echo "libfuse not found"
```

Present BOTH options and ask user to choose — do NOT run sudo automatically:

* Option 1: `sudo apt-get install -y libfuse2`  (requires sudo)

* Option 2 (no sudo): `./Flowpad-*.AppImage --appimage-extract && ./squashfs-root/AppRun`

***

**F13 — Two-updater version drift**

Backend repair (user-side):

```bash
uv tool install flowpad@latest --force
```

Tell user to relaunch. Electron shell auto-updates on next launch if its manifest is correct;
if it does not, see E11/E12.

***

### Step 5 — Non-auto-repairable entries: explain + workaround + report

**C6 — Cloud/hub unavailable** (informational, not a broken install)

App is fully functional locally. Only sharing/sync/realtime degrade.
Expired token: backend auto-logs-out; user logs in again from Settings.
Hub unreachable on localhost:8093: the local hub process is not running (dev-only scenario).

***

**D7 — macOS "app is damaged / can't be opened"**

Problem class: signing/notarization failure in CI (langware-labs/flowpad-desktop repo).

Safe workaround (per-app only, does NOT disable system Gatekeeper):

```bash
xattr -dr com.apple.quarantine /Applications/Flowpad.app
```

Or: right-click Flowpad.app → Open → Open.

Report: file an issue at <https://github.com/langware-labs/flowpad-desktop/issues> with your
macOS version and Flowpad version. CI must use a valid Developer ID Application cert + notarize + staple.

***

**D8 — Windows SmartScreen / unknown publisher**

Problem class: missing Azure Trusted Signing credentials in CI — .exe ships unsigned.

Safe workaround: "More info" → "Run anyway" in the SmartScreen dialog.

Report: file an issue with Windows version and Flowpad version. CI must configure Azure Trusted Signing secrets.

***

**E10 — Apple Silicon receives Intel (x64) build**

Problem class: CI manifest merge bug — both arch builds overwrite the same `latest-mac.yml`.

Safe workaround: manually download the `arm64` .dmg from the GitHub Releases page.

Report: include Mac model ("M1/M2/M3"), Flowpad version, and the electron-updater log line
from `~/.flow/logs/main_desktop/` showing an `x64` artifact being downloaded on arm64.

***

**E11 — Updates never detected**

Problem class: version tag mismatch in CI manifest (`RELEASE_VERSION` override empty → falls
back to `package.json`). Backend: latest-mac.yml / latest.yml / latest-linux.yml manifest outdated.

Safe workaround: manually install the latest release from GitHub Releases.

***

**E12 — macOS auto-update broken**

Problem class: CI did not upload `.zip` + `.blockmap`; electron-updater on macOS uses the
`.zip`, not the `.dmg`, for differential updates.

Safe workaround: download and reinstall from the `.dmg` on the GitHub Releases page.

***

### Step 5b — General diagnosis (any issue without a ready-made catalog fix)

This is the normal path for everything the cheat-sheet didn't already hand you a fix for — most
real reports land here. Diagnose it with the same rigor and confidence as a catalogued issue;
**do not signal to the user that it was "unrecognized" or "not in the catalog."** Just investigate
and report what you found.

1. **Gather evidence** broadly — fit the investigation to the actual symptom, don't stop at a
   generic sweep. Start with: `curl -fsS -H "X-Cookie-Gate: $(cat ~/.flow/instances/${FLOW_INSTANCE:-prod}/.cookie_gate)" http://localhost:$PORT/health/status`; the newest files
   under `$LOGS/{server,monitor}` and `$DESKTOP` (Step 1); instance state in `~/.flow/instances/$INST/`
   (`flowpad.db`, `server.lock`, `server.pid`, `server.json`); disk space. Then go where the symptom
   points — if the user describes unexpected data, wrong UI state, a feature misbehaving, etc., probe
   that directly (query the DB, inspect the relevant entities/records, reproduce the behavior) rather
   than only checking startup health.
2. **Reason** about the most likely root cause from that evidence, and **prove it** (Step 4) before
   acting.
3. **Attempt only a conservative, reversible repair** — never destructive (no DB deletes, no
   `xattr` on unrelated apps, no disabling Gatekeeper/SmartScreen system-wide). If unsure, do
   nothing and advise the user. "Unsure" limits what you may **repair** — it never licenses
   skipping the **diagnosis**: still report the root cause and the evidence for it.
4. Record it with **`--status unrecognized`** in Step 7 (an internal field so the team sees it's a
   not-yet-catalogued case) — but keep that label out of your user-facing prose; the report just
   states the root cause, fix, and validation like any other.

Never raise or add any timeout/retry/backoff to mask a symptom — fix the root cause or report it.

***

### Step 5c — End-to-end validation (headless Playwright)

After repairing, prove the **app actually works end-to-end** — not just that one check passed. Do
this headlessly and autonomously (no questions):

1. **Ensure the backend is up.** If your fix was meant to unblock startup, start it now
   (`flow start`, or `"$FLOWPAD_PYTHON" -m flow_sdk.server.run` in the background) and wait for
   `curl -fsS -H "X-Cookie-Gate: $(cat ~/.flow/instances/${FLOW_INSTANCE:-prod}/.cookie_gate)" http://localhost:$PORT/health/status` to return `{"data":true}` (`$PORT` resolved in
   Step 1).
2. **Drive the UI with Playwright (headless, Chromium).** Use the copy already in `ui/`
   (`@playwright/test`). If the browser binary isn't installed, install it once:
   `cd ui && npx playwright install chromium`.
3. **Check the app launches:** navigate to the app URL — the backend serves the UI at
   `http://localhost:$PORT` (the Vite dev server, if running, is at `http://localhost:${VITE_PORT:-4097}`)
   — and assert the page renders (the home landing mounts, `body` has content, no fatal console error).
4. **Check the specific issue is resolved:** assert the symptom the user described (or you found) is
   gone — e.g. the app reaches the home screen instead of a blank page/error; the affected feature
   now works.
5. Implement this as a tiny throwaway headless Playwright script run with node; capture pass/fail.

If end-to-end validation genuinely doesn't apply (a macOS signing / Windows SmartScreen /
auto-update issue that can't be exercised locally, or the app truly can't be launched on this
machine), **skip it and say why** — never fake a pass.

Record the validation outcome (passed / failed / skipped + why) in the Step 6 report and the Step 7
summary. If validation fails, the issue is NOT fixed — set the report status to `needs_action`.

### Step 6 — Final output format

Always use this structure:

```
== Flowpad Diagnostic Report ==
Platform: <macOS / Windows / Linux>
Instance: <$INST>  (logs: <$LOGS>)
Date:     <timestamp>

Reported symptom: <what the user described, and the time window you searched for it>
                  <omit this line ONLY when no symptom was reported (bare sweep)>

[FOUND] <issue title> — <FIXED | NEEDS USER ACTION | INFORMATIONAL | SELF-RECOVERED>
  Root cause: <the underlying cause, not the symptom>
  Proof:      <evidence this is the cause — quote the log line WITH its timestamp and file>
  Action:     <what you did (if fixed), or exactly what the user must do>
  Recurrence: <will it happen again? what triggers it?>
  Validation: <the check you re-ran + its result>

[OK] <check name> — no issues

End-to-end: <headless Playwright check — passed | failed | skipped (reason)>

To Summarize: <plain-language 1-3 sentence summary of findings and next step>
```

**A report that answers a reported symptom with only `[OK]` lines is a failed run.** If the app is
healthy now, the `[FOUND]` block still has to explain what happened earlier — status
`SELF-RECOVERED` — or state explicitly which log windows and files you searched and came up empty.
Never let "healthy now" stand in for the root cause of what the user reported.

### Step 7 — Record the result (ALWAYS runs — even when everything is healthy)

**You MUST run the reporter script every single time, no matter the outcome — including a fully
healthy, no-issue, no-action-needed result.** "Everything is fine" is NOT a reason to skip this step:
a `flowpad_diagnosis` record is created for every diagnostic run (that is how the run is considered
complete). Do **not** end your turn until the script has printed its JSON. Skipping this step makes
the whole run count as failed.

The script is the SDK, **not** an HTTP API — it opens the local instance DB itself, so it works even
when the backend is DOWN. Run the reporter that ships **next to this SKILL.md** (`report.py` in this
skill directory); do **not** hand-build any entities and do **not** import from `flow_sdk`.

You do not decide what gets surfaced — **`report.py`** **decides that from** **`--status`**. You just always
run it with the right status:

1. It **always** creates a `flowpad_diagnosis` record from your `title / symptoms / rca / fix / summary`.
2. If you found an issue (`--status` is `fixed`, `needs_action`, or `unrecognized`) it also creates the
   support artifact the report buttons act on: a hidden support Conversation + a summary `flow_message`
   with the diagnosis attached.
3. If the sweep was clean (`--status ok`) or the only findings are benign (`--status informational`),
   it records the diagnosis for history only. **Use** **`--status ok`** **for a healthy result — and still run
   the script.**

4. **`--cause` says whose problem it is** — it decides whether the person is offered to report it,
   and to whom. Pick exactly one, from your evidence:
   - `project` — the person's own project files (a broken `agent.json`, a bad reference in their data).
     Nothing to report: they own it, and you usually fixed it.
   - `machine` — this computer, not software: a port held by another app, a full disk, no network.
   - `flowpad` — Flowpad itself: its server, its UI, its packaging, a shipped skill.
   - `dependency` — an external asset the project uses: a `flow.json` dependency, a pip/npm package, an
     external code library. Also pass `--cause-asset "<its name>"` (the folder, package or repo name).
     **Check the project's `flow.json` first:** every folder its `dependencies` / `optionalDependencies`
     name is a dependency — a `file:` one on this same computer too — even when it sits beside the
     project in the workspace. Its files are not the person's to fix: never edit them, report them.
   - `unknown` — you could not tell. Say so in `--rca`.
   A report is offered for `flowpad`, `dependency` and `unknown` only.
5. **`--proven` says whether `--rca` is proven** — not whose problem it is. `yes` only when your evidence shows this
   caused what the person saw. Likely, or only part of it explained: `no`.

(Surfacing the diagnosis to the user — the CLI's Home-Feed card, or the UI's "View diagnosis" popup —
is handled by the `flow diagnose` runner afterwards, not by you. The runner also cross-links the
diagnosis to this process for you — do **not** attempt the cross-link yourself.)

```bash
"$FLOWPAD_PYTHON" "<this skill dir>/report.py" \
  --title "<ROOT CAUSE — FIX, in one line, e.g. 'Project X's folder is gone — remove its record'; never the person's report or the warning's text repeated>" \
  --symptoms "<what was observed>" \
  --rca "<root cause, or 'none — healthy' if no issue>" \
  --fix "<fixed: what you changed. needs_action: the step the person takes, FIRST and exact (which screen, which entry) -- it is shown under the title. Else 'none needed'>" \
  --summary "<one-paragraph plain summary>" \
  --status fixed|needs_action|unrecognized|informational|ok \
  --cause project|machine|flowpad|dependency|unknown \
  --local-fix yes|no \
  --proven yes|no \
  --bug-package "<component>" --bug-version "<its version>" --bug-suspected "<the suspected bug>" \
  --platform "macOS|Windows|Linux" \
  --details "<the full == Flowpad Diagnostic Report == block from Step 6>"
```

`--title` is shown to the person as the one-line **Root cause**, right under their own one-line issue.
It always ends with the fix after an em dash (`<cause> — <fix>`): a reader who stops at that line
knows what to do. Only `ok`/`informational` reports, where nothing needs doing, leave it out.

**Never `--fix "none"` on an issue.** A found issue always has a fix — something you did, a step
for the person, or one you can run on their say-so. With `--proven no` the step is never to close, delete,
reinstall or stop using something on a guess: say they can go on as usual while the cause is still being checked.

`--local-fix yes` puts a **Fix** button on the diagnosis: pressing it sends you, in this same session,
the request to apply `--fix`. Say `yes` when `--fix` is something you can do on this machine
yourself, have not done yet (`--status needs_action`), and is safe — reversible as it is, or made
safe by a backup:

* **No data at risk** (a stale lock, a dead port, a reinstall): no backup. Backup is not the default.
* **Data at risk** (the fix deletes or overwrites rows, records or files): offer it ONLY with a
  backup, and write the backup into `--fix` as its first step. On Fix, take the backup FIRST:
  1. Back up through the app's own action (it names, keeps and prunes backups the way the app's
     recovery expects): `curl -fsS -X POST -H "X-Cookie-Gate: $(cat <instance>/.cookie_gate)"
     http://localhost:$PORT/api/v1/graph/compute_node/@local/desktop-db/backup` → `backup_path`.
  2. Verify it: `sqlite3 -readonly <backup_path> "pragma integrity_check"` answers `ok`, and the rows
     the fix will remove are in it (count them).
  3. Only then apply the fix, through the app's own action (e.g. the project cleanup action) — never
     by editing the database. Report the backup path and its restore: quit Flowpad, copy the backup over
     `<instance>/flowpad.db`, delete `flowpad.db-wal` and `flowpad.db-shm`, start Flowpad. No verified backup → apply nothing, `--status needs_action`.
* **Part of it is the person's decision** — only what costs them something (dropping a share loses
  their access). Removing a project row while keeping its folder loses no files, so a folder with
  files in it does not make the removal theirs: offer the
  safe part with Fix, and write the decision into `--fix` as their step. One open decision never
  holds back the rest of the fix.

A step only the person can take (sign in, pay, decide), or anything in a dependency's files, is `no`.
Example: three rows named `gtm-studio`, two of them leftovers — `--fix "Back up the database, then
remove the leftover project rows 1a6abf4a and 73bc2c87 (keep 67a167fe)" --local-fix yes`.

`--bug-*` — pass all three ONLY when you found a bug in a component (Flowpad, a package, a
dependency): which one, its version, and the suspected bug in one or two sentences. Omit them otherwise.

`<this skill dir>` is the folder this SKILL.md is in — the same path you were given to read it from.
Use `--status ok` when everything is healthy and no issue was found. It prints a JSON line including
`diagnosis_id` (and the support `conversation_id` / `flow_message_id` when an issue was found).

**Running Step 7 in PowerShell? `--details` needs a here-string AND escaped quotes — both, or it
silently loses the report.** The Step 6 block is multi-line and full of raw JSON
(`{"status":"SUCCESS","data":true}`). Windows PowerShell 5.1 does not escape embedded `"` when it
hands an argument to a native executable, so it splits that one string into several arguments and
strips the quotes on the way. The reporter then dies with:

```
report.py: error: unrecognized arguments: is up and running,data:true}
```

Two separate fixes are needed, and neither works alone:

1. Build the block with a **single-quoted here-string** (`@'` … `'@`) so it stays one literal and `$`
   / backticks inside it are not expanded. The closing `'@` must be at column 0 — indenting it is a
   parse error.
2. Escape the quotes **at the call site** with `-replace '"', '\"'`. This is the load-bearing half:
   with it the reporter receives one argument with the quotes intact; without it, five arguments with
   the quotes gone.

```powershell
$details = @'
== Flowpad Diagnostic Report ==
[OK] Backend health - {"status":"SUCCESS","message":"Flowpad is up and running","data":true}
[OK] Disk space     - 776 GB free
'@

& "$env:FLOWPAD_PYTHON" "<this skill dir>/report.py" `
  --title "Full diagnostic sweep - all systems healthy" `
  --status ok `
  --platform "Windows" `
  --details ($details -replace '"', '\"')
```

(PowerShell spellings to note: `$env:FLOWPAD_PYTHON` for the interpreter, `` ` `` for line
continuation, `&` to invoke a path.)

**Simpler option: run Step 7 in bash**, using the block above this one. Bash passes the quoted
string through unchanged, so none of this applies — if you have a choice of shell for this step,
take bash.

Do not end your turn before the reporter script has printed its JSON. Do **not** fail the whole run if
this step errors; the console report from Step 6 still stands.

## Reference Files

* [Kinds of problems: where the proof is, when it happened, what to send](references/problem-types.md)

* [Full known-issue catalog with detection commands](references/catalog.md)

* `report.py` — the SDK-direct reporter this skill runs in Step 7 (flowpad\_diagnosis record + support Conversation + FlowMessage).

## Examples

### Example 1: Full sweep — stale lock

**Input:**

```
flow diagnose
```

**Output:**

```
== Flowpad Diagnostic Report ==
Platform: macOS (Darwin)
Date: 2026-06-04 09:15:00

[FOUND] Stale server lock (A2) — FIXED
  Root cause: A previous backend (PID 4821) crashed, leaving server.lock/server.pid
              behind; the singleton guard sees the lock and aborts every new start.
  Proof:      server.pid → 4821; `kill -0 4821` → dead; `curl …/health/status` → refused.
  Action:     Deleted ~/.flow/instances/prod/server.lock and server.pid.
  Validation: Started the backend; `curl …/health/status` → {"data":true}.

[OK] Port 9007 — free
[OK] Disk space — 42 GB free
[OK] Cloud/hub — informational only (local app unaffected)

End-to-end: passed — headless Playwright loaded http://localhost:9007; the home
            landing rendered (no blank page, no fatal console error).

To Summarize: A leftover lock file from a crashed backend was blocking startup. I removed it, restarted the backend, and confirmed via a headless browser check that the app now loads normally.
```

### Example 2: macOS damaged-app error

**Input:**

```
flow diagnose "Flowpad is damaged and can't be opened. You should move it to the Trash."
```

**Output:**

```
== Flowpad Diagnostic Report ==
Platform: macOS (Darwin)
Date: 2026-06-04 09:20:00

[FOUND] macOS signing/notarization failure (D7) — NEEDS USER ACTION (build-side issue)
  Problem class: signing/notarization — originates in CI, not your machine
  Safe workaround:
    xattr -dr com.apple.quarantine /Applications/Flowpad.app
  Or: right-click Flowpad.app → Open → Open
  Please report your macOS version and Flowpad version at:
    https://github.com/langware-labs/flowpad-desktop/issues

To Summarize: This is a code-signing problem that happened during the build, not something wrong with your Mac. Running the xattr command above removes the quarantine flag so the app can open. Please also file a report so the CI team can fix signing for the next release.
```

### Example 3: Port conflict

**Input:**

```
flow diagnose "Error: listen EADDRINUSE: address already in use :::9007"
```

**Output:**

```
== Flowpad Diagnostic Report ==
Platform: Linux
Date: 2026-06-04 09:25:00

[FOUND] Port 9007 occupied (A1) — FIXED
  Detection: lsof -ti tcp:9007 → PID 7743; server.json server_pid=4821 (dead) ≠ 7743,
             and 7743 does not answer /health → a stale/foreign holder, not the live backend.
  Action:    Confirmed 7743 is not this instance's live server_pid, then terminated it
             (SIGTERM → SIGKILL). Did NOT run `flow stop`. Port 9007 is now free. Please relaunch.

To Summarize: A stale process was holding port 9007 and blocking startup; it was not the live backend, so it was cleared. Relaunch Flowpad and it should come up normally.
```

### Example 4: An issue with no ready-made fix — diagnosed normally

This is the case from a real report: the symptom isn't a startup/crash problem and isn't in the
cheat-sheet. Note what the output does **not** say — no "this wasn't in my catalog", no "Step 5b",
no "unrecognized issue". It just diagnoses the actual question the user asked.

**Input:**

```
flow diagnose "Why do I see so many projects in my Flowpad workspace I didn't open?"
```

**Output:**

```
== Flowpad Diagnostic Report ==
Platform: macOS (Darwin)
Date: 2026-06-10 20:16:00

[FOUND] Workspace shows thousands of duplicate project records — NEEDS USER ACTION
  Root cause: Each filesystem scan re-mints project ids instead of reusing stable ones,
              so every scan cycle inserts thousands of new `project` rows for folders
              you never opened — they accumulate in the workspace list.
  Proof:      `SELECT count(*) FROM entities WHERE type='project'` → 41,802, growing by
              ~3k between two consecutive scans 5 min apart; sample rows point at the same
              on-disk folder under different ids.
  Action:     This is a data/indexing bug, not a safe local repair (mass-deleting rows
              risks losing real projects). Reported with the counts above so the team can
              ship the dedup/id-stability fix; meanwhile the extra entries are cosmetic and
              don't affect the projects you actually use.
  Validation: Re-counted after a scan — count still climbing, confirming the growth is
              ongoing (not a one-off import).

[OK] Backend health — {"data":true}
[OK] Port 9007 — free

End-to-end: passed — headless Playwright loaded http://localhost:9007; the workspace
            rendered (the duplicates are visible but the app is fully functional).

To Summarize: The extra projects are duplicate records the app creates every time it scans your files — a known indexing bug, not something you did. Your real projects are fine; I've recorded the details so the team can ship the fix.
```


# From what the person wrote to the root cause

People report very different things. Decide which kind this one is **before** opening a log: the kind says where the
proof is, and whether time matters at all. One report can hold two kinds; treat each.

## 1. Say the problem back

In one line: what they did, what they expected, what happened instead. Use their words, the files they attached
(open every screenshot: it shows the screen, the exact error text and often a clock) and the context (the screen
they were on, their session, the version). Then pick the kind.

| What they describe | Kind |
|---|---|
| "stopped responding", "couldn't start", "closed by itself", white window | [A. It crashed or froze](#a-it-crashed-or-froze) |
| a button, drag, menu or shortcut that does nothing, every time | [B. Something never works](#b-something-never-works) |
| an error naming a service, a code (401, 409, 422, 5xx), "request failed", messages that do not arrive | [C. A connection or service fails](#c-a-connection-or-service-fails) |
| an agent, session or run that stops, errors or does not answer | [D. An agent run failed](#d-an-agent-run-failed) |
| something twice, missing, or that comes back | [E. The data is wrong](#e-the-data-is-wrong) |
| slow, typing lags, the fan runs | [F. It is slow](#f-it-is-slow) |
| looks wrong, unclear wording, "I'd like it to" | [G. Design, wording or a request](#g-design-wording-or-a-request) |
| none of these | Work it out the same way: what would have to be true for this to happen, and where would that show? |

## 2. When did it happen

Only for kinds where time matters (A, C, D, F, and E for when the rows were made). **The time the request was opened
is not the time of the problem**: people restart, go home, and write the next day. In this order:

1. What they wrote: "yesterday afternoon", "since the update". Their clock is this computer's local time; some files
   are in UTC (names ending in `Z`, `created_at` with `+00:00`). Convert before comparing.
2. What the screenshot shows: a clock, a message's time, a version.
3. What was recorded here: search every rotated log for **the error text they quoted**, or for the event itself.
   Several matches: take the one that fits their words, and say how often it happened and since when. That is a
   pattern, and often the real finding.

People's dates are loose: "last Tuesday" can be two different days, "noon" an hour off. Nothing on the day you
understood → look at the other reading, then at the nearest recorded event of the same kind, and investigate that one,
saying its date and that it is the closest match. "Nothing was recorded then" while such an event sits a few days
away is an unfinished search.

Still unclear → say so, and make "when did it happen?" the question you record. Do not take the newest error as theirs.

## 3. The kinds

### A. It crashed or froze

They usually restarted before writing, so the newest log describes a healthy run. Look at the run that was up **then**.

* **Was it a freeze at all?** "Flowpad stopped responding" is what Flowpad's own check decided. The sweep's finding says
  for each one whether the window was in use, whether the page was visible, and whether the code it was stuck in was
  caught. Decide each one by itself, before you look for what stuck the page:
  * **Not in use, and no such code**: a false alarm. The computer gives a window in the background little or no time to
    run, and desktop builds up to 0.2.65 at least took its silence for a freeze and closed it, its page "visible" or
    "hidden" alike. That Flowpad closed a window nobody was using is the cause, and the report proves it (`--cause
    flowpad --proven yes`): Flowpad's mistake, not something the person did. Why the page was silent is only likely; say
    so in `--rca`. The step: a desktop version newer than the one in the report has to come out first, so nothing to
    install now; until then it can happen again.
    None of these speaks against it: hidden pages that did not answer and were not closed (the check skips a page that
    reported itself hidden; it closes one that went silent before the report got out), a page that ran normally until
    it stopped (that is how a window looks when it goes to the background), or a page that really stood still for those
    seconds (nobody was using it, and it may go on by itself).
    Not so when memory had run out, or when the page's own CPU was high.
  * **Such code, or a window in use**: a real freeze, go on.
* `~/.flow/logs/main_desktop/renderer-failures/*.json`: one report per freeze (`_hang`) or crash (`_crash`), the time
  in the name in UTC. Read `systemMemory` (KB; on macOS low free memory is normal, on Windows it is not),
  `jsCallStack`, `visibility`, `heartbeatGaps`, `machineProcesses`. Read all of them, not one: when do they come?
  `jsCallStack` is the code the page was stuck in: name it. When there is none, its `error` says what that means, and
  the page's own `cpuPercent` in `processes` tells a busy page from a waiting one (0 in every process: not measured).
  **"page holds N MB in RAM"** in the sweep's line: a working page holds hundreds. Only tens means the computer had pushed
  it out to disk, so memory ran out: that proves it, on macOS too, where low free memory alone does not.
  `machineProcesses`, or its `lastSample` from up to five minutes earlier, names the programs that held the memory: that
  answers "what was running?". Say which, and what it was doing if a log here shows it.
* **The two minutes before each freeze**, in the desktop log and the server log together: which screen or terminal was
  opened, what started, how much it had to load. The same thing before every freeze is a suspect only when it is
  **not** there at quiet times: look at a few. Someone who works in terminals all day has one open before every freeze.
* A terminal's saved output is `~/.flow/instances/$INST/records/shell/<id>/data/*.pty`: its size, and what was printed at
  that minute, answer "what was it printing?". Read it, say in a line what it shows, and never copy it into your
  evidence: it is the content of the person's work.
* `~/.flow/logs/main_desktop/*.log` around that minute: `[hang]`, `process gone`, `Flowpad starting`. `[window] entered`
  and `[window] left` say whether the person was in Flowpad or in another app. An older desktop does not write them; a
  freeze report's `windowFocused: false` answers it for that moment: they were not using Flowpad. That is enough, do not
  ask them whether the window was covered.
* `$LOGS/server/` and `$LOGS/monitor/`: the file whose run **covers that minute**, some ten minutes back.
  `loop resumed after Ns stall` is the computer waking up or a blocked backend; `total_sessions=N` is how many
  terminals were open.
* `startup-journal.json` in the desktop's data folder (`~/Library/Application Support/flowpad`, `%APPDATA%\flowpad`,
  `~/.config/flowpad`): the last starts, and `abnormalRuns`. "Couldn't start" right after several openings within
  a minute or two is often the app being reopened while it was still closing or updating.
* **What is measured now proves nothing about then.** Free memory after a restart never rules memory out.

Proven when one chain of times explains it: what came first, what it caused, what the person saw.

### B. Something never works

It does not depend on the day, and a click that does nothing usually leaves **no log line**: errors inside the screen
are not written to disk. Do not search the logs for hours, and never blame an unrelated error found there.

* Which screen (the context's address), which control, which version (`flow --version`). Does it fail always, or only in
  some state (nothing selected, signed out, a narrow window, a project without a folder)?
* Find what the control does. In an installed app the screens are in `flow_sdk/server/static/assets/*.js`: search the
  control's label, then read what its click calls. The server side is readable Python in the installed `flow_sdk/`.
* Check the state that control needs: the row it acts on, a setting, a sign-in, a permission. Ask the running backend
  with GET requests only; never press the button or call its action.
* Was it broken by an update? Compare the version with when they say it began, and `releases/<v>/BUG_FIXES.md`.

Proven when you can name the code or the state that makes this control do nothing. Otherwise record what you ruled out
and ask for the missing piece: "does anything appear when you click?", "does it work in another project?".

### C. A connection or service fails

* The exact reply: code, message, and which service said it. Search all logs for the code and the service's name;
  `"HTTP/1.1 4` and `"HTTP/1.1 5` find the failed calls.
* Whose refusal is it: the service's (Gmail, Slack, an AI provider), Flowpad cloud's, or this network's?
* The connection's state: its row (`data_source`, `connection` types in the database), its last success, its last
  error, when the sign-in expires. Never read or print a token's value.
* When did it last work, and what changed then: an update, a sign-out, a new permission?
* Read the code by its meaning: 401 the sign-in is no longer valid, 403 not allowed, 409 it clashes with something that
  exists, 422 we sent something the service does not accept (usually our bug), 429 too many requests, 5xx their side.

Proven when you have the service's own reply and what in our request or our connection caused it.

### D. An agent run failed

* Find the run: the session in the context, or `agentic_process` rows by name and time.
* Its transcript's last entries and its exit reason, then the server log with that process id.
* Tell apart: the agent program is missing or too old, its sign-in or budget is out, the model refused, our launch failed,
  or the run was stopped (a restart, the computer sleeping).

### E. The data is wrong

Follow **Step 3b** of SKILL.md. The proof is the rows and which version made them, not a log of today.

### F. It is slow

* Slow where: everywhere, one screen, one terminal, one project? Since when?
* What grows with use: open terminals and sessions, the size of `flowpad.db` and the logs, projects with huge folders,
  runs in the background.
* The server log at that time: `loop_stall` (its `loop resumed after` line says where the time went, the largest part
  first), requests that took seconds, work that repeats every few seconds.
* CPU and memory now count only if it is slow **now**. Name the program that uses them.

### G. Design, wording or a request

No log will explain it: **do not search the logs**, and do not report old errors. Open the screenshot, name the screen and
the element, say what is unclear or wrong and what they would expect. The cause is the design itself: `--status
needs_action --cause flowpad`, and `--fix` says the change. If what they ask for already exists, say where.

## 4. Do not stop at the first thing you find

* **What Flowpad says is a claim, not a fact.** "Stopped responding", "not connected", "failed", "signed out": before you
  look for why it happened, find what decided it, what it looked at, and whether anything else recorded then agrees.
  Flowpad being wrong is a cause like any other.
* **Why did that happen?** Keep asking until the answer is something a person can fix. "The window froze" is the symptom;
  "memory ran out" is a step; "each closed tab leaves its terminal running, 22 were open" is a cause.
* **Try to break your own answer.** Does it explain everything they described, and the time? Was the same thing there on
  days when nothing went wrong? If yes, it is not the cause. Go and look at such a time; do not assume.
* **Two things at the same time are not yet cause and effect.** Memory is low and typing is slow: measure the slow thing
  itself, or find it slow when memory was low and quick when it was not.
* **Your proof carries the time of the problem.** A log line from ten minutes earlier, or from a run that ended well, is
  not proof of it.
* **A question you would ask is first a question to this computer.** Look for its answer here before you write it down.
  What a log, a report, the database or a file here can answer is never left for the helper to ask the person: were they
  in Flowpad, which screen, which version, when, how often. Not written here? Say where you looked.
* **Say what is proven and what is likely**, in those words, and in the title too: a cause you did not prove starts
  "Likely:" there, with `--proven no`. `--cause` still says whose problem it is, `unknown` when you cannot tell.

## 5. What the helper gets

In the report: the cause and what proves it, when it happened and how often, what you ruled out, and the fix or the next
step. If something is missing, the one exact question to ask or file to get. A question is about what only the person
knows, what they did or saw, in their words and with two or three ready answers: "What did you see before it closed: a white
window, a frozen page, or nothing unusual?" Never "what was the agent printing?", nor whether they were in Flowpad.

**While the cause is not proven, do not tell the person to close, delete, reinstall or stop using something** to be rid of
the problem: a guess costs them work and changes what the helper finds. Their step is then to go on as usual, and the
helper goes on checking.

When you were given a folder for evidence, write into it the few excerpts that prove the cause, with the shell: one
file per point, named for what it shows (`1-window-froze-18-41.log`), at most 300 lines each, the time left on every
line, and a first line saying where it came from. They are sent to the helper. Excerpts, never whole logs; nothing
about other people, other projects or the content of the person's work. Things you ruled out go in one line of the
report, not into a file. Kind G needs none.

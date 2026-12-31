---
id: 221bb786-dc59-5fa6-bf9b-97884c9e4bee
---

# AgenticProcess statuses — the canonical model

This is the single authoritative reference for how an AgenticProcess's status is
represented, derived, and consumed. It supersedes the scattered status sections
in `docs/interface/` and `docs/agent-management/` where they disagree.

The model has **four axes**, each answering a different question:

| Axis | Question | Stored? | Where |
|---|---|---|---|
| **worker_status** | "what we found" — the raw worker state, in worker lingo | No (derived per serialize) | `flow_sdk/builtin/worker_status.py` |
| **process status** | "what it means" — the logical, vendor-agnostic lifecycle FSM | Stored; emitted verbatim (no projection) | `flow_sdk/builtin/process_lifecycle.py` |
| **busy** | "is a turn in flight?" — the one input/toggle gate | No (derived per serialize as its own field) | `status_predicates.is_turn_busy` |
| **os_status** | "is the OS process actually alive?" — PTY/worker liveness | No (probed on demand) | `agentic_process.py` `os-status` action + `server/pty_recovery.py` |

All status LOGIC is backend-side. The frontend is read-only for status: it reads
the serialized `status` / `busy` / `worker_status` fields and renders them. It
never re-derives status (the one exception, `useDerivedWorkerStatus`, was removed
— see "Frontend" below).

---

## 1. worker_status — "what we found"

`WorkerStatus` (`flow_sdk/builtin/worker_status.py`) is the **union of the raw,
granular states the worker vendors can evidence in their transcripts**, in worker
lingo. 15 values:

```
initializing  idle  complete  error  interrupted  inactive  pending_user
background_work  working  thinking  tool_call  tool_running  api_error
api_timeout  unknown
```

- Derived on every serialize from the vendor transcript tail: `_tail_status`
  (claude) and the per-vendor `cli_drivers/{codex,copilot}/status.py` maps.
  Never stored.
- **Nullable on the wire.** When there is no transcript to read, `worker_status`
  is `null` ("nothing found") — it is never coerced to a placeholder.
- **No projection.** `_discover_status_from_transcript`
  (`agentic_process.py`) returns the raw tail value with exactly one
  transcript-consistency reconciliation (`_post_tool_idle_complete → complete`).
  It does NOT synthesize `pending_user`/`inactive`/`initializing` — those are
  returned by `_tail_status` directly when the transcript actually shows them.

- **`background_work` — the turn ended, the session is not done.** A turn that
  launched a background command or a subagent ends normally, so the transcript
  tail reads `complete` while that work is still running. The worker says so
  itself: Claude's `Stop` hook carries `background_tasks`, its own list of what
  is still running, at every turn end (`AgenticProcess._note_background_tasks`).
  While that list is not empty, `fetch_worker_status` returns `background_work`
  in place of `complete`. Each piece of work wakes the worker when it ends, and
  that turn's `Stop` reports the shorter list, so the status reaches `complete`
  by itself. Two things Claude lists as running are left out, because they are not
  the session's work in progress (the driver's `work_in_progress`): a `!` command
  the person started, and a teammate that is idle (it stays listed until it is
  shut down). The list is stamped with the worker that reported it and is
  ignored after a restart. The turn IS over: `busy` is false, the session takes
  input, and `is_turn_over` / `isWorkerTurnOver` (terminal or `background_work`)
  is what a turn waiter keys on. It is in no helper set.

WorkerStatus is used for the fine-grained activity indicator (Thinking / Using
tool / …). It is **never** used to gate input or the pty-mode switch — that is the
process status's job.

## 2. process status — "what it means"

`ProcessStatus` (`flow_sdk/builtin/process_lifecycle.py`) is the logical
**lifecycle** status, identical across every worker vendor:

- **Stored FSM** (control plane): `new → starting → running → stopping → stopped`,
  `any → failed`. Written at explicit lifecycle seams (`_perform_open`,
  `exit()`/`close()`, `_on_pty_exit`, `pty_recovery`).
- **Emitted verbatim on the wire** — no projection. The wire carries exactly
  `new / starting / running / stopping / stopped / failed`. "Is a turn in flight?"
  is a **separate** axis (`busy`, §3), never folded into this value.

Why keep `busy` out of `status` (a separate derived boolean instead of a
projection)? Two clean orthogonal axes read better than one overloaded enum, and
`busy` flips at sub-second granularity during a turn — storing it would mean a
`save()` per flip and write races with the cross-thread `_on_pty_exit`. Deriving
it fresh per serialize (same seam as `worker_status`) keeps on-disk rows
byte-stable (zero migration) and keeps DB query filters on `running` working,
while `status` stays a stable lifecycle FSM.

## 3. busy — the one boolean

`busy` is a **function of process state**, computed by
`status_predicates.is_turn_busy(process, worker_status)` and serialized as its
**own field** alongside `status`. It ORs three signals (any one → busy):

1. the per-process prompt lock is held (a headless or chat-over-PTY turn), OR
2. `_turn_in_flight` is set (a worker spinning up before its transcript lands), OR
3. the raw `worker_status` is a mid-turn activity state — `_BUSY_WORKER_STATUSES`
   = `{initializing, working, thinking, tool_call, tool_running}`.

A **native xterm turn holds no lock and sets no `_turn_in_flight` flag**, so (3)
is what keeps it busy. That is why the `switch-mode` 409 must key on this predicate
and not on the lock alone.

**A parked worker is not a turn.** A print-mode `claude -p` that the agent left
background work running in stays alive after it answers (see the glossary's
*Parked worker*). It is registered, but between turns — so the registry signals
(worker registered, turn task still running) are ignored while the worker is
`parked`, and `busy` is false. Without that the chat read "working" for as long as
the background work ran, a message the user typed waited in the queue until it
ended, and the report of the work finishing could not reach them. The same holds for a
worker that stays only until the session's title is made, and for either one while its
process exits. The serialized
`background_work` field says *why* a not-busy process still holds a worker; the UI
reads it for the "Background tasks" chip and its stop button (`stop-background`). It is
false for a worker that only waits for the title.

`is_turn_busy` is the single source consumed by:
- the serialized `busy` field (`busy` ⇔ `is_turn_busy`),
- the `switch-mode` / `restart` 409 guard (`_reject_if_turn_in_flight`),
- `ready_for_input` (see the readiness rule below),
- and, via the serialized `busy`, every frontend gate: `isBusy(p) ⇔ p.busy`,
  `isReadyForInput(p)` (see below).

"ready" and `busy` are disjoint by construction (`!busy` gates readiness first),
so the frontend toggle (enabled when ready) can never land on the backend's busy 409.

### ready_for_input — the readiness rule (incl. headless-idle)

`ready_for_input` is a **projection** over `status` + `busy` + transport, computed
by `status_predicates.is_ready_from_busy(status, busy, *, pty_mode, session_id)`
(mirrored by the frontend `isReadyForInput`). A caller can send a new prompt /
toggle chat⇄terminal when **not busy** AND either:

- `status == running`, OR
- **headless-idle**: `pty_mode is False` (CLI transport) AND `status == stopped`
  AND a live `session_id`.

The headless-idle branch exists because the CLI transport runs a fresh
`claude -p` worker **per turn**, so between turns a headless session legitimately
has no running worker and sits at `stopped` while preserving its `session_id`. It
is nonetheless ready for the next prompt. Switching terminal→chat
(`_enter_cli_mode` → `exit()`) lands exactly here: without this branch the toggle
enable-gate (`isReadyForInput`) wedged permanently off at headless-idle, so a user
who switched to chat could never toggle back to terminal without first sending a
message (RCA debug_log.md #12a). An **interactive** (PTY) worker that stopped
(`pty_mode is True`) is NOT headless-idle — its transport requires a live PID — so
it stays not-ready at `stopped`, as before. This is readiness projection only; the
`is_turn_busy` gate is unchanged (`busy` still short-circuits to not-ready first).

### worker → busy mapping (when the stored status is `running`)

| raw worker_status | busy | rationale |
|---|---|---|
| (lock held) or `_turn_in_flight` — any worker value | **true** | turn admission is authoritative |
| `initializing` `working` `thinking` `tool_call` `tool_running` | **true** | mid-turn |
| `null` (nothing found, no turn) | **false** | spawned-and-never-prompted |
| `idle` | **false** | at the prompt |
| `pending_user` | **false** | the worker asked; the user CAN respond |
| `complete` `interrupted` | **false** | turn over |
| `error` `api_error` `api_timeout` `inactive` `unknown` | **false** (fail-open) | re-promptable — a parse drift or a transient error must never lock the composer; the exact error still shows via the raw `worker_status` label + the ExecutionMode chip |

Non-running stored statuses (`new/starting/stopping/stopped/failed`) are never
`busy` — a turn can only be in flight while `running`.

## 4. os_status — OS-level liveness (the third axis)

Worker/process status are transcript- and lifecycle-derived. Neither answers "is
the OS process actually alive right now?" — that is `os_status`:

- **`os-status` action** (`agentic_process.py`) + **`os-status-batch`**
  (`faas/compute_node.py`) return a per-process snapshot: `pty_alive`,
  `worker_alive`, `has_attachable_pty`, `pid`, and a headline `ready` (PTY alive
  AND the worker PID matches the recorded session). Read-only; no lifecycle
  side-effects.
- **Consumers**: the backend watchdog `server/pty_recovery.py`
  (`run_pty_recovery`) respawns a *watched* dead PTY through `start_pty`;
  `_on_pty_exit` stamps `FAILED` on an observed exit; `reconcile_orphaned_workers`
  stamps dead *headless* workers `STOPPED` at boot.

**Dead-PTY handling has no status projection.** The old worker-status → `INACTIVE`
projection (and the `pending_user_to_inactive` heartbeat that re-broadcast it) were
removed. A watched dead PTY is respawned by the watchdog within a tick; the footer
ExecutionMode chip keys on `pid_alive` independently, so a dead PTY still reads as
an error there. If a genuinely dead PTY is briefly shown as ready (`running` and
not `busy`), typing into it relaunches it via `--resume` (the prompt path), so it
fails safe.

**A session nobody uses rests** (`idle_rest.py`). After two awake hours in which a
Claude session ran no turn, got no key and was on no screen, its worker is ended.
The row keeps its status and says `resting`: the session stays in "Needs you", and
is what a restart leaves. The watchdog leaves it alone, and the page gives its
hidden panel back. Opening the tab or a message starts it again (`_perform_open`,
with `--resume`). `idle_rest.keeps` lists what keeps a worker: a turn, a question,
background work, schedules of its own (`/loop`, `CronCreate`; the `Stop` hook names
them), a queued prompt, text typed and not sent. The backend log has a line when a
session rests, with the memory it held, and one when it is back.

## 5. Broadcast seams

`_flush_transcript_change` (`agentic_process.py`) runs after a debounce on any
transcript change (PTY **and** headless). A change is found by looking at the file, never
from an OS file event: the fast scan (`agentic_process/transcript_scan.py`) stats every session
that has a worker every 5 s against the size and mtime last consumed, and the full scan
(`transcript_streamer/catch_up.full_scan`) does the same for every transcript on the machine
once a minute. A status can therefore trail its transcript by up to ~6 s; a question or a plan
does not, since its hook moves the status at once. Claude keeps a pending `AskUserQuestion` /
`ExitPlanMode` out of its transcript until it is answered, so that hook is the only signal: every
person's session (`is_persons_session`) gets `PreToolUse` + `Stop` at launch
(`prepare_process_assets` → `enable_worker_report_hooks`).

A permission prompt (`waiting.permission`, `permission_wait.py`) reads in the transcript as a command that runs, so each
worker's own signal says it: Claude's and OpenCode's `PermissionRequest` hook, the announcement Codex prints in its
terminal, the `permission.requested` line of Copilot's record. It is over at the first of: a key that answers it, the
result of its own command, the end of the turn. The key counts because a command that runs for long writes nothing until
it ends. Text typed into the prompt would answer it, so messages are queued meanwhile and `busy` stays true.

The flush:

1. recomputes the raw `worker_status` (`fetch_worker_status`),
2. computes `busy` (`is_turn_busy`),
3. broadcasts (`notify_updated`) only when the **triple** `(status, busy,
   worker_status)` changes.

The **triple key** is load-bearing: a `busy` flip with an unchanged worker
status (e.g. the prompt lock releases before the JSONL tail moves — the normal
headless turn-start/turn-end edge) still broadcasts, a raw worker move
(`thinking → tool_call`) within a still-`busy` turn also broadcasts so the mid-turn
indicator advances, and a lifecycle flip (`running → stopped`) fires too. The
prompt queue drains on the `busy → not-busy` edge.

Removing the old `_turn_in_flight → INITIALIZING` short-circuit is what unblocked
headless mid-turn broadcasts: it used to pin the status all turn, so every flush was
a no-op and `notify_updated` never fired.

## 6. Frontend (read-only)

- `ts_sdk/src/process/agentic-types.ts` mirrors the enums and exposes the single
  gate: `isBusy(p) ⇔ p.busy`, `isReadyForInput(p) ⇔ p.status === 'running' &&
  !p.busy`. There is no worker-status-derived gating.
- `useDerivedWorkerStatus` was **deleted** — it existed only because headless turns
  didn't broadcast mid-turn; now they do, so every surface reads the reactive
  entity.
- Labels come from ONE shared table, `ts_sdk/src/process/status-labels.ts`
  (`WORKER_STATUS_LABEL` / `PROCESS_STATUS_LABEL`); the status indicator and the
  footer chip both import it (no drift).
- The "your turn" glow (`ui/src/store/pending-actions-store.ts`) arms on the
  `busy → ready` transition (client-side, 300s window) — the replacement for the
  removed backend `PENDING_USER` grace projection.

## 7. Contract fixture

`test_fixtures/status_sets.json` is the byte-for-byte Python↔TS parity source. Keys:

- `worker_running`, `worker_busy` (= `_BUSY_WORKER_STATUSES` / `WORKER_BUSY_STATUSES`),
  `worker_terminal`, `worker_execution_error`,
- `process_stored_running` (the FSM live values) — now EQUAL to
  `process_running_wire` (what `is_running` / `isProcessRunning` accept: `running`
  + the STARTING/STOPPING bookends), since there is no `ready`/`busy` projection;
  `process_startable`.

Python contract tests: `tests/unit/test_agentic_process_status.py`. TS:
`ui/tests/unit/agentic-status.test.ts`.

## 8. Recap — what a session that needs its person says

While a session is in "Needs you" it carries a **recap**: a `session.recap` value
(`flow_sdk/schema/data_spec/recap_spec.py`) with one summary line and at most three
suggestions. Four parts, each usable alone:

| part | where | what it does |
|---|---|---|
| run | `builtin/agentic_process/recap_run.py` — `write_recap(process)` | Digests the END of the transcript (`transcript_analyzer/recap.py`, no model, any worker) and has the shipped `recap` agent (small model, one reply) write the value. The agent runs in `<instance>/recap-runs` — outside every project — and its row, records and transcript are deleted when it answered. |
| trigger | `builtin/agentic_process/recap_trigger.py` | `_project_status` — the one place `needs_you` is decided — calls `note(...)`. Needs you → one run per session (at most `MAX_RUNS` at once); no longer needs you (a prompt, a dismiss, a new turn) → the run is cancelled and the stored recap cleared. A result is stored only if the session still needs its person in the same status. Off until the server starts it; at startup it also recaps what already waits. |
| storage | `AgenticProcess.recap` | Written only by the trigger (one field, then `notify_updated`); a whole-row save keeps the stored value. |
| display | `ui/src/components/needs-you/chat-items.tsx` | The summary is the session's line on the ["needs you" list](../needs-you.md), each suggestion one of its answers. |

A suggestion is a fast prompt: `label` is the button, `description` is the message sent
to the session when it is clicked. On the list a click dismisses the item and sends it.
`flow process recap` (and the `recapit` skill) run the same `write_recap` on demand.

## 9. What cut a turn

`ready.interrupted.<cause>` says why a turn did not finish. The cause is noted where it happens
(`builtin/agentic_process/turn_cut.py`), because nothing left behind tells it: a killed Codex writes the same
abort line as a stopped one, and a Copilot or opencode terminal ended from outside exits with 0, like `/exit`.

| what cut it | saved status |
|---|---|
| Stop, or Esc / Ctrl-C in the terminal when the turn ended by it | `ready.interrupted.user` |
| Flowpad quit or restarted; the next start finds the session mid-turn | `ready.interrupted.app_closed` |
| the worker was ended from outside | `ready.interrupted.process_closed` |
| Exit, a tab close, or a quit typed in the terminal | `closed`, with `turn_cut: true` |

A session cut by Flowpad closing goes on by itself at the next start: when it is a person's session (shown
as one, or its tab is still open) and was not dismissed, it is sent "Flowpad restart took place, Continue"
(`resume_cut_sessions` in `server/pty_recovery.py`), which starts it when it is stopped. A background run
(never shown, no tab) is not.

A terminal worker that lives on without its turn was stopped by its person. One that is gone is judged by its
exit callback: exit code 0 is a quit only when a key was typed just before. A plain `ready.interrupted` has no
known cause: a row older than the causes, or a live worker that went silent. Test with `is_interrupted`, never
by equality.

## 10. Looking at a session, and why a turn failed

Both rules are the backend's, and the same for every worker.

**Looking clears a completed goal, and nothing else.** Opening a session, or having it on screen when its
status changes, is one call: `activate`. `session_status.seen_by_looking` decides what that takes off
"Needs you": only `ready.goal`, where nothing is left to do. A finished result, an interrupted or failed
turn, a question, a plan and a session that is down all wait for an act: a prompt, a dismiss or a menu
action. A session that works again leaves the list by its new status, looked at or not.

**Why a turn failed** is the last part of `error.turn.<reason>`. A driver only hands over what its CLI wrote
(`status_detail`: the sentence, its entry id and, when there is one, the CLI's code);
`builtin/agentic_process/turn_error.py` reads it. A code outranks the sentence.

| reason | from |
|---|---|
| `refused` | Claude `stop_reason: refusal`, Codex `cyber_policy`. The menu offers Rephrase, not Retry |
| `limit` | `rate_limit`, `usage_limit_exceeded`, HTTP 429, or a sentence naming a limit |
| `signed_out` | an authentication code, HTTP 401, or a "not logged in" sentence |
| `timeout` | no output for too long; decided by `follow_worker`, not by the CLI's words |
| none | anything else: plain `error.turn` |

**How a cut turn reads.** The same for every worker:

| what cut it | status |
|---|---|
| Stop, or the CLI's own interrupt key | `ready.interrupted` |
| the worker was killed from outside (exit `-N` or `128+N`), or Flowpad quit | `ready.interrupted` |
| the session was exited or its tab closed; `/exit` typed; a terminal CLI that answers SIGTERM with exit 0 (Copilot, OpenCode) | `closed` |

A CLI's own abort line does not say who cut the turn: Codex and Copilot write the same one for a Stop and for a kill.

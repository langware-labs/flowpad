---
id: 1471a0c6-8bd1-5013-a890-cf33bee47f97
---

# Mode Switching (Chat/Headless ⇄ Interactive PTY)

An `AgenticProcess` runs a single logical CLI session — one `session_id`, one
transcript — that can be presented through **two mutually-exclusive transports**:

| Transport | `WorkerMode` | Persisted intent | UI |
| --- | --- | --- | --- |
| Headless / print-mode (no PTY, streams JSON over `flowDataStream`) | `WorkerMode.CLI` (`"cli"`) | `pty_mode=False` | Chat pane (`SimpleChatPane`) |
| Interactive PTY terminal (live worker at a real TTY) | `WorkerMode.Interactive` (`"interactive"`) | `pty_mode=True` | xterm terminal |

Switching between them **kills/spawns the worker but never touches
`session_id` or the transcript** — the destination transport resumes the exact
same session. This is not just a view flip; it is a real lifecycle action.

`WorkerMode` is defined in
`flow_sdk/builtin/agentic_process/status_predicates.py:43` (`INTERACTIVE`,
`CLI`) and mirrored in `ts_sdk/src/process/agentic-types.ts`.

---

## Two fields, two jobs (do not conflate)

| Field | Meaning | Written by |
| --- | --- | --- |
| `pty_mode` | **Durable transport intent.** The single field that decides PTY vs headless routing and survives reload. | `switch-mode`, `_enter_cli_mode`, the PTY open tail |
| `visible` | **Tab visibility only** — whether the process shows as a terminal tab. Does *not* pick the transport. | `set-visible`, and seeded alongside `pty_mode` on a PTY open |

`AgenticProcess` field defs are in
`flow_sdk/builtin/agentic_process/agentic_process.py` (`visible`, then `pty_mode`).
Routing keys on `pty_mode` everywhere — the stale `headless == !visible` phrasing has
been removed from the `pty_mode` docstring. `visible` is tab chrome only. See
[docs/agent/agentic_process_statuses.md](../agent/agentic_process_statuses.md).

The historical project note "visible IS the mode key (not pty_mode)" is **stale**.
The current code routes on `pty_mode`:
- `prompt()` branches on `self.pty_mode` (`agentic_process.py:1824`), explicitly
  "NOT tab-visibility".
- the frontend loader attaches a PTY only when `process.pty_mode !== false`
  (`ui/src/routes/loaders/load-process.ts:199`).
`set-visible` (`agentic-process.ts:1904`) is decoupled: it toggles only `visible`.

---

## The switch flow

### Single seam

- **Backend:** `agentic_process.py` `switch_mode` action (`@action.post("switch-mode")`,
  `:2118`). Body: `{"mode": "interactive" | "cli"}`. The docstring also advertises
  `cols`/`rows`; the handler never reads them and `start_pty` has no such params —
  they are frontend-only, consumed by `switchMode`'s `start()` call.
- **Frontend:** `AgenticProcess.switchMode(mode, opts?)`
  (`ts_sdk/src/process/agentic-process.ts`). BOTH directions POST this one
  action; the Interactive direction used to call `start()`/`open` instead, which
  has no mid-turn guard (FLOWPAD-2130).
- **UI caller:** `useProcessSurface`
  (`interactive-terminal/use-process-surface.ts`), driven by what the screen
  STATES: a session tab's view mode (Terminal → a PTY, Chat → headless), selected
  with the session's one Chat | Terminal switch,
  `SessionRunsAsSwitch`. A workspace — Vibe, and a document tab of one —
  states none: it shows the session on whichever transport it is on, and a
  Terminal | Chat pick made there is a request to the session
  (`askSessionTransport`), answered by the same machine.
  `open` and `switch-mode` for one session are sent one at a time, in the order
  asked (`AgenticProcess.inLifecycleOrder`): a Retry's `open` waits for a switch
  still in flight, and the reverse.
  It has ONE caller, `SessionTransportSync` (`ui/src/pages/flow-page/session-transport-sync.tsx`), mounted once above every layout
  (`router.tsx`, beside the terminal pool). Which session it reports is the pure
  `onScreenSession` (`ui/src/navigation/on-screen-session.ts`): a workspace's
  host session, or the session tab whose terminal panel is the active one — held
  while that panel is still starting it (`active-panels.ts`; a failed start is over, so Chat is the way out of it). Layouts report
  nothing, so two of them can never ask for the same session at once. The hook
  only REPORTS — the transport the screen states (`null` for a workspace) and the
  transport the session is on (`observeTransport`). Whether that means a switch, a wait or
  nothing is decided in the SDK, `ts_sdk/src/process/transport/`:
  `transport-machine.ts` is the pure decision (`step`, and `transportGate`, the
  one "can it switch now" predicate), `transport-controller.ts` runs it and keeps
  one state per process id. The state lives there, not in a component:
  vibe⇄terminal swaps which component renders, so a per-mount ref would lose the
  previous mode — and a switch still in flight — on exactly that transition. One
  switch runs at a time per process, however many components show it.

**Every pick that changes the screen is URL-first.** Selecting a mode on a
session tab, and turning Vibe on or off, only navigates (`?viewMode=`); the
mounted URL is the single writer, adopting it via `useDockViewModeOverrideSync`.
So the mode is shareable, back-safe, and survives the URL. `viewMode` is threaded
through the shell loader's scope-align redirect (`ProcessRouteCarry`), which
otherwise rebuilds the URL and drops query options.

The one thing navigation cannot express is the TRANSPORT — a Terminal tab is an
interactive PTY, a Chat tab is headless. That reconcile lives in an **effect**,
not the click handler, so it happens however the mode changed (the switch, or
`window.setView()`). It fires on a mode CHANGE only, never on mount: merely
opening a session must not kill or spawn a worker.

**A workspace states no transport, so nothing reconciles there** — entering,
leaving, reloading and moving between its tabs leave the worker alone, and its
left pane is whatever the session runs as (`workspacePane`). Terminal | Chat
inside it is the one pick that is NOT a navigation: the address would not change,
so it is an action on the session, like Restart or Fork — `askTransport`, a
request under its own key. The machine answers it once (it is kept as the request
the screen stands on, so an answered pick is not repeated when something else
moves the transport), and it is dropped when its switch fails, when a screen
states a transport, or when the session leaves the screen. A pick still waiting is
lit as picked; picking the other one takes it back.

It is **bidirectional** (FLOWPAD-2105). It was one-directional for a stretch —
`bf9b51706` through 0.2.16x, chat and vibe leaving a healthy PTY alone — which
turned `pty_mode` into a one-way latch: a session that had once visited the
terminal stayed on a PTY forever, reloads included, under a chat drawn over it.
The round trip is back, with the mid-turn guard split by direction (see
*Preconditions & gates*). Vibe leaving a PTY alone today is not that latch: the
workspace shows the terminal itself, and Chat is in the same switch.

(Historically this was a 2-state toggle in the bottom ribbon, then a separate
3-valued "chat mode" preference. The latter could drift out of sync with View
mode — both carried a `vibe`, and each control wrote only its own — so it was
folded into View mode.)

### → CLI (chat / headless)

Backend `_enter_cli_mode` (`agentic_process.py:2057`). The mid-turn guard is no
longer here — it was hoisted into `switch_mode` itself and now covers **both**
directions (`_reject_if_turn_in_flight`, `:2100`, keyed on `is_turn_busy`):
1. If a shell exists and `is_running()`, call `exit()` (SIGTERMs the worker + PTY,
   **preserves** `shell_id` + `session_id` + transcript). An `exit()` that raises
   because the PTY is already dead is swallowed — a dead PTY *is* the desired end
   state (`:1288`). A genuine `ApiFailResponse` (other than "No active shell") is returned.
3. Reload the row (`get_by_id`) so the reset rides on the freshly-saved exit row,
   then set `visible=False` **and** `pty_mode=False`, and `save()`.
   - Rationale: `exit()` alone can't reset `visible`, because a plain
     `restart` (exit+start) must *keep* it True. The reset therefore lives only in
     the explicit mode-switch.

Frontend `switchMode(CLI)` (`agentic-process.ts:3093`):
- sets `_userInitiatedStop = true`, optimistically flips the cached `Shell` to
  `CLOSING`, POSTs `switch-mode {mode:"cli"}`, then sets `visible=false` /
  `pty_mode=false` and clears the pending latches.
- **Does NOT emit `restarted`** — `restarted` drives `attachPty`, which is wrong
  once the PTY is dead. The view's toggle handler owns the chat reconcile.

### → Interactive (terminal)

Backend `switch_mode` INTERACTIVE branch (`agentic_process.py:2148`):
- calls `start_pty(instruction=None, visible=True, retry=True)` — the canonical
  PTY open path, entered through the locked `start_pty` rather than its unlocked
  `_perform_open` implementation so a watchdog/client race cannot launch two
  workers. `visible=True` persists `pty_mode=True` in the open tail (`:1706`),
  and that assignment is the ONLY thing in the backend that sets `pty_mode` back
  to True. `retry=True` clears any `start_failure` latch.

Frontend `switchMode(Interactive)`:
- optimistically sets `pty_mode=true` + pending latches, POSTs
  `switch-mode {mode:"interactive", theme}`, hands the response to the shared
  `adoptOpenPayload` helper (the same client-side attach `start()` performs —
  the action returns the identical `_build_open_payload` shape), then emits
  `restarted` so `InteractiveTerminal` clears the xterm and re-attaches.
  It carried `cols`/`rows` into `start()` before; the backend never read them on
  either route, and the authoritative resize is issued by xterm on fit.

### UI-side reconcile (both directions)

`useProcessSurface` (`use-process-surface.ts`), after the navigation described
above:
- Skips the lifecycle call entirely when the transport already matches the mode — the URL already
  said everything there was to say. This is the common case, not an edge one:
  Standard view paints the chat pane over a perfectly live PTY, so picking
  `terminal` there means "show me the xterm", not "spawn a PTY". The test keys on
  the **transport** (`pty_mode`, held stable by the SDK desired-value latch), NOT
  on the chat skin — the skin preference lags under rapid switching, so a
  skin-keyed test could short-circuit a direction that has not actually landed.
- Otherwise guards on `canSwitch` (the owning panel's own `/open` still in
  flight) and then on ONE mid-turn predicate, `surfaceTransportGate` — `isBusy`,
  the same `is_turn_busy` the backend 409s on, in **both** directions. It is not
  readiness: readiness also demands a live worker, so gating on it would
  permanently strand a PTY the user ended from the xterm (`/exit` → STOPPED:
  neither busy nor ready) on `pty_mode=true`, and would grey Terminal on a
  FAILED session — the very click that revives it.
- Declines leave the request **unanswered** (the machine's `settledKey` does not
  move), so it is retried the moment the worker goes idle instead of stranding
  the session. If the user has gone back to a terminal mode by then, the key is
  the one already answered and the retry is a no-op — which is what keeps a
  refused kill from landing on a terminal the user has returned to.
- Re-enables the control **immediately** once the transport switch resolves, then
  fires `process.loadHistory({ force: true })` in the **background** to pull in
  turns the *other* mode produced. History reconcile is deliberately not awaited
  (a large-session transcript parse is slow and would wedge rapid switching); the
  live WS stream keeps the pane current meanwhile.

---

## Preconditions & gates

### Mid-turn: rejected

A switch is rejected while a **turn is in flight**, in both directions, so two
workers can never share one transcript. Two layers, keyed on the same predicate:

1. Backend `switch_mode` → `_reject_if_turn_in_flight` → **409** "a turn is in
   flight". It sits in `switch_mode`, above the branch, so it covers
   `→interactive` as well as `→cli`; `restart` shares it. It keys on
   `is_turn_busy`, the same predicate the wire `busy` flag derives from — the old
   lock-only check missed a native-xterm turn, which holds no lock.
2. Frontend `useProcessSurface` declines the reconcile rather than firing a call
   it knows will 409, and retries at idle.

**Not a turn, but refused too: a headless worker parked on background work.** The
agent answered and left work running (a dev server, a watcher), so `claude -p`
stays alive for it — `busy` is false and the chat takes messages. `→interactive`
is still refused (409, `BACKGROUND_TASKS_RUNNING`): a terminal started now would
`--resume` the session beside a live process, and two processes must not write one
transcript. The work cannot move to the terminal either — it is a child of the
process that started it, and Claude Code only hands work between processes inside
its own background-session supervisor, which flowpad does not use. So the only ways
forward are to wait or to end it. `SurfaceSwitchWaitNotice` offers **Switch anyway**
(only when `background_work` is true), behind a confirmation that says the work
ends; confirming calls `stop-background`, and `useProcessSurface` retries the switch
when `background_work` clears — `busy` never flips for it, so that field is its own
retry trigger. A scheduled job (`CronCreate`) parks the worker too; stopping it ends the process, and the
terminal's `--resume` restores the job. A worker parked only for the session's title is no
reason to wait: the switch ends it.

A different trap on the way back: after such a switch, a session resumed in the
terminal finds the stopped work and the CLI writes a `<task-notification>` row with
`status: stopped`. The agent does not answer it, so `worker_status._is_stop_report`
makes the tail scan look past it — read as a prompt it ended in `api_timeout`, busy
for good, and the switch back to chat was greyed ("not while the agent is working").

   Layer 1 only actually covered `→interactive` once the frontend stopped
   routing that direction at `open` (FLOWPAD-2130). While it did, the guard was
   real but unreachable from the UI, and layer 2 mirrored the unguarded route
   rather than the risk — a mid-turn switch to Terminal spawned a PTY onto the
   session a live headless turn was writing, and that turn was lost. `open`
   itself is still unguarded on purpose (loaders, watchdog, auto-recovery);
   tightening it is FLOWPAD-2117.

The session's Terminal | Chat switch (`SessionRunsAsSwitch`) greys
a pick the server would refuse right now — mid-turn — with the reason in its
tooltip, on a tab and inside a workspace alike (`surfaceTransportGate`, the same
predicate as the machine's guard). The Vibe switch in the session bar
(`SessionSurfaceSwitch`) is never greyed: the layout moves no worker.
A pick that is not `busy` but still cannot land (background work) goes out and
waits, and `SurfaceSwitchWaitNotice` says why.

### `has_resumable_session` — resume vs fresh start

When the destination is a PTY (or any relaunch), whether the worker relaunches
with `--resume <session_id>` depends on the **driver** having a transcript for
that id. The trait is `CliWorkerBaseDriver.has_resumable_session(process)`
(`cli_worker_base_driver.py:574`):

| CLI | `has_resumable_session` | `pins_resume_cwd` | Notes |
| --- | --- | --- | --- |
| **claude** | `session_id` present **and** `get_claude_session(id)` exists (`claude/driver.py:312`) | `True` (`:57`) | Pins `CLAUDE_PROJECT_DIR` + workdir to the source session's cwd on resume/fork (`agentic_process.py:1045`). Supports fork + plan mode. |
| **codex** | `session_id` present **and** `find_codex_session_jsonl(id)` exists (`codex/driver.py:284`) | `False` (`:61`) | Codex **mints its own rollout id**; a preassigned/PTY `session_id` codex never wrote has no rollout — `codex exec resume <unknown>` errors, so it starts fresh and captures the real id from the stream (`:127`). No fork, no plan mode. |
| **copilot** | `self._has_session(process)` — probes the file (`copilot/driver.py:249`) | `False` (`:56`) | `session_id` alone can't tell a resumable session from a fresh one; the file probe does (`:98`). Passes `session_id` vs `resume_session_id` based on the probe (`:116`). No fork, no plan mode. |

Why the gate matters: without it, resuming a session id the vendor never wrote
exits with an error on every launch — the origin of the "codex/copilot resume
exit-error" fix. `supports_plan_mode` is Claude-only (`claude/driver.py:317`);
codex/copilot return `False`.

### `start_failure` latch

A PTY that dies instantly latches `start_failure`; subsequent auto-recovery opens
refuse to relaunch (stops a 5-s respawn-forever loop). An **explicit** switch/restart
carries `retry=True` to clear the latch (`start_pty` docstring, `agentic_process.py:863`).
The INTERACTIVE switch branch and `switchMode(Interactive)` both pass `retry:true`.

---

## Headless routing (what `prompt()` does after a →CLI switch)

`prompt()` (`agentic_process.py:1806`) routes on `pty_mode`:
- `pty_mode=False` (headless) → `self.driver.headless_prompt(...)` (vendor print-mode,
  handles multi-step tool sequences; usable even before the AP is in the DB).
- `pty_mode=True` + worker alive → write to PTY stdin (continues session).
- `pty_mode=True` + worker dead → `start_pty(instruction)` (PTY relaunch, resumes).

`input`/`submit` route on `_is_live_pty()` (`:1839`) = `pty_mode and is_running()`.

The frontend view derivation (`InteractiveTerminal.tsx:162`): `isHeadless =
!embedded && process.pty_mode === false` **forces** the chat pane regardless of
the chat/terminal skin override, and the render skips mounting the xterm container
so no PtySync attach is attempted for a shell-less process.

---

## Restart vs. switch (adjacent, don't confuse)

- `restart()` (frontend `:2340`, backend `http_restart` `:1344`) = `exit()` +
  `start_pty()`, **keeps** `visible`/`pty_mode` (stays a terminal). Emits `restarted`.
- A **server-initiated** restart (e.g. worker runs `flow process restart` after
  installing an MCP, via `self-restart` `:1356`) pushes a `worker.restarted` entity
  event; `onEntityEvent` (`agentic-process.ts:2398`) re-emits it as the local
  `restarted` so the terminal re-attaches. This was the fix for the "switchToChat
  'restarted' attach-loop" — `switchMode(CLI)` must NOT emit `restarted`.

---

## Known gaps / robustness concerns (for arch review)

1. **~~Asymmetric mid-turn guard.~~ FIXED (twice).** The guard
   (`_reject_if_turn_in_flight`) runs in `switch_mode` for **both** directions and
   keys on `status_predicates.is_turn_busy` — the same predicate that produces the
   wire `busy` status and the frontend toggle gate. It catches a native-xterm turn
   (which holds no prompt lock) via the worker status, so the 409 and the toggle can
   never disagree. See [docs/agent/agentic_process_statuses.md](../agent/agentic_process_statuses.md).

   The second half: for a stretch that guard was unreachable from the UI, because
   `switchMode(Interactive)` routed at `open`, which has none — so a mid-turn
   →terminal switch went through and put two workers on one transcript
   (FLOWPAD-2130). Both directions now POST `switch-mode`. **`open` remains
   unguarded by design** (loaders, the watchdog and auto-recovery all call it
   unconditionally); adding a busy refusal there is FLOWPAD-2117 and is a wider
   decision than this one. The rule that falls out: a *transport switch* must
   never be routed at `open`, and the cross-language fixture
   `test_fixtures/status_sets.json` asserts it from both sides.
2. **~~Optimistic FE state before backend confirm.~~ ADDRESSED.** `switchMode`
   still stages `pty_mode`/`visible` locally before the round-trip — it has to,
   because backend exit/final-save broadcasts arrive *before* the HTTP response
   and a stale latch would discard the authoritative frame as stale. But both
   directions now stage through `stageTransportIntent(...)`, which returns a
   `restoreTransport()` that rolls the fields AND their stale-wire latch back in
   one scoped step, and both call it on throw. What remains is a UI question, not
   a state one: a failed switch shows `notify.error` and nothing else names the
   transport the session is actually on.
3. **Background history reconcile can lag / drop silently.** `loadHistory({force})`
   is fire-and-forget with only a `console.debug` on failure; on a large transcript
   the chat pane can show a stale view until the live WS stream fills it. No user-facing
   signal that reconcile is pending or failed.
4. **Per-CLI resume divergence is implicit.** Codex/copilot start fresh when their
   own store lacks the id, silently changing `session_id`. A switch→terminal on a
   never-written session id therefore does not truly "resume" — it starts a new
   rollout. This is correct behaviour but surprising; the transcript-continuity
   promise only strictly holds for claude and for sessions the vendor has written.
5. **Fork is Claude-only.** `pins_resume_cwd`/fork paths are gated to Claude; there
   is no cross-vendor fork-on-switch. Not a switch bug, but any future "switch +
   fork" UI must branch on the driver trait, not the options shape.

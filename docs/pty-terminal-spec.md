---
id: f167e843-4f52-5252-8a2c-fae98ce44479
---

# PTY / xterm Terminal System Specification

## Overview

The terminal system provides interactive PTY (pseudo-terminal) sessions in the browser via xterm.js. It spans four layers: **PTY process** (OS-level), **backend session management** (Python/FastAPI), **WebSocket transport**, and **frontend rendering** (React/xterm.js). Sessions survive page refreshes via **attach-time history replay**: the backend records a framed stream (output + resize events) per session; on reattach the client replays it through a headless xterm at the recorded sizes, restores the serialized result, and the attach repaint refreshes the live frame (see §13).

> **Two renderers, one session.** An interactive agent tab has **two independent
> views** of the same agentic session: the raw **xterm terminal** (this document's
> primary subject) and a structured **chat UI** overlay. They render from
> *different data sources* — xterm from the PTY byte stream, the chat UI from the
> worker's transcript-derived `FlowData` stream — and the chat UI never parses the
> PTY. Which one you see is a view-mode/skin decision. See **§14** for the full
> rendering-layer reference; **§13.6** and `docs/viewmodes.md` for adjacent
> mechanisms.

---

## 1. End-to-End Data Flow

### 1.1 Output Path (Backend → Frontend)

```
OS PTY fd (raw bytes)
  → daemon read_thread (1024-byte reads)
  → on_output callback
  → PtyState.next_seq() assigns monotonic seq number
  → PtyStreamFile.write(data, seq) appends a framed output line to disk (§10)
  → PtyOutputMessage.from_bytes() base64-encodes data
  → WebSocket send to all attached attached_connections
  → ConnectionManager emits 'on_pty_output_msg'
  → DataManager.onPtyOutputMessage() looks up the cached Shell entity by shell_id
      (not cached yet → ptyOrphanBuffer)
  → shell.ptyConnection.routeOutput(data, seq)
      - seq dedup, atob() → Uint8Array → TextDecoder({ stream: true }) → string
  → InteractiveTerminal output listener (shell.onOutput)
      - term.write(decoded string)
  → xterm.js renders ANSI → DOM
```

### 1.2 Input Path (Frontend → Backend)

```
User keystroke in xterm.js
  → term.onData(data) handler
  → Filter out Device Attributes auto-replies (CSI ?c)
  → shellManager.sendPtyInput(sessionId, data)
  → REST-over-WS: POST /terminal-command subpath=input
      body: { session_id, data }
  → ComputeNode._send_pty_input()
  → compute_provider.send_pty_input(session_id, data_bytes)
  → PtyProcess.write(data_bytes)
  → OS PTY fd (stdin)
```

### 1.3 Data Encoding

| Segment | Format |
|---------|--------|
| PTY fd → read_thread | Raw bytes |
| read_thread → stream file | Framed JSONL line: base64 + seq (§10) |
| read_thread → WebSocket | Base64 string in JSON (`PtyOutputMessage.data`) |
| WebSocket → PtyConnection | `atob()` → `Uint8Array` → `TextDecoder('utf-8', { stream: true })` → string |
| PtyConnection → xterm.js | UTF-8 string via `term.write()` |
| xterm.js → Shell (input) | UTF-8 string via `term.onData()` |
| PtyConnection → WebSocket | UTF-8 string in JSON body `{ shell_id, data }` |
| WebSocket → PTY stdin | `data.encode('utf-8')` → `PtyProcess.write(bytes)` |

**Why base64 for output?** PTY output can contain arbitrary binary data (ANSI escape sequences, box-drawing chars). Base64 ensures safe transport over JSON/WebSocket text frames (~33% overhead).

**Why streaming TextDecoder?** Multi-byte UTF-8 characters (e.g., box-drawing `─` = 3 bytes) can be split across WebSocket messages. `{ stream: true }` preserves incomplete sequences across calls, preventing `U+FFFD` replacement characters.

### 1.4 Channels & Multiplexing

All PTY sessions for a ComputeNode share a **single WebSocket connection**. Sessions are demultiplexed by `session_id` in each message:

```
WebSocket /api/v1/connect/ws/{connection_id}
  ├── session_id: "shell-1709..." → Terminal Tab 1
  ├── session_id: "shell-1709..." → Terminal Tab 2
  └── session_id: "shell-1709..." → Terminal Tab 3
```

Multiple browser tabs/windows can attach to the same PTY session simultaneously — each gets its own `connection_id` in the session's `attached_connections` set.

**One WebSocket, one request lane.** The endpoint's receive loop awaits each `rest_api_msg` handler before reading the next frame (`handle_json_message` in `flow_sdk/server/routes/websocket.py`), so every `terminal-command` op a page sends — `input`, `resize`, `attach`, `ping`, across **all** its panes — runs strictly in series. Order is preserved, but latency is shared: a burst on one pane (e.g. one `input` per wheel tick while scrolling a mouse-tracking TUI) delays keystroke echo in every other pane behind it. `ui/tests/api/pty_throughput_bench.test.ts` measures this path through the TS SDK — output throughput + seq/line integrity, keystroke echo latency, and echo under a wheel-report flood on a second pane (opt-in: `PTY_BENCH=1 FLOW_INSTANCE=<name> npx vitest run --project api tests/api/pty_throughput_bench.test.ts`).

#### Connection-membership FSM (backend-owned)

Which connections receive a PTY's output is a **backend** state machine on `PtyState`, driven entirely by the WebSocket lifecycle — the frontend never re-attaches on reconnect. A connection is in exactly one state per `PtyState`:

| State | Where | Receives output? |
|-------|-------|------------------|
| `ATTACHED` | `attached_connections: set[str]` | yes |
| `DETACHED` | `detached_connections: dict[str, float]` (id → detached_at) | no — parked, kept for reconnect |
| `NONE` | in neither | — |

Transitions (all backend; `connection_id` is stable across an in-page reconnect):

| Event | Transition | Hook |
|-------|-----------|------|
| client opens terminal | `NONE → ATTACHED` | `generate_session` / `attach` |
| **WS disconnect** | `ATTACHED → DETACHED` (park) | `PtyRegistry.on_ws_disconnect` (websocket.py finally) |
| **WS connect/reconnect** | `DETACHED → ATTACHED` (resume) | `PtyRegistry.on_ws_connect` (websocket.py accept) |
| client closes tab | `* → NONE` (+ destroy if last) | `close_for_connection` |
| orphan TTL / parked grace | close / drop | `cleanup_expired_sessions` |

So a transient drop+reconnect of the same `connection_id` auto-restores output with **no client action**. (A *dead PTY* — an agentic worker that exits mid-session, or any shell whose process is gone after a full backend restart — is a separate concern, respawned by the periodic backend watchdog in `flow_sdk/server/pty_recovery.py`: `run_pty_recovery` re-`start_pty`s dead agentic workers (`--resume`), and `_recover_bare_shells` respawns recently-active bare terminals — liveness keyed on `has_attachable_pty`, not `worker_alive`, since a bare shell has no worker. The client then re-`attach`es to the rebuilt PTY.)

---

## 2. API Endpoints

### 2.1 WebSocket Endpoint

| URL | Purpose |
|-----|---------|
| `ws://localhost:9007/api/v1/connect/ws/{connection_id}` | Bidirectional communication channel |

- `connection_id`: Client-generated UUID
- On connect: server stores in `_active_connections`, sends confirmation
- On disconnect: cleanup connection and all watched sessions
- Supports both text (JSON) and binary (msgpack) frames

### 2.2 Terminal Command Actions (REST-over-WS)

All terminal operations route through the ComputeNode `terminal-command` action:

**URL pattern**: `POST /api/v1/graph/compute_node/{compute_node_id}/terminal-command/{operation}`

These are sent as `rest_api_msg` over WebSocket (not plain HTTP):

```json
{
  "message_type": "rest_api_msg",
  "method": "POST",
  "scope": [{ "type": "ComputeNode", "id": "{compute_node_id}" }],
  "action": "terminal-command",
  "sub_path": "{operation}",
  "body": { ... }
}
```

#### Operations

| Operation | Body Fields | Response | Purpose |
|-----------|-------------|----------|---------|
| `start` | `session_id`, `name?`, `cols` (default 80), `rows` (default 24), `working_dir?`, `initial_command?` | `{ status: "connected" }` | Spawn new PTY process |
| `attach` | `pty_id`/`shell_id`, `cols?`, `rows?` | `{ status: "reattached", latest_seq }` | Reattach after refresh — NO byte replay; asserts the client size (or jiggles the winsize) so the running TUI repaints its live frame. History comes from the framed-stream replay (§13). `since_seq` from older clients is ignored. |
| `input` | `session_id`, `data` | `{ status: "ok" }` | Send keystrokes to PTY stdin |
| `resize` | `session_id`, `cols`, `rows` | `{ status: "ok" }` | Update terminal dimensions |
| `close` | `session_id` | `{ status: "ok" }` | Kill PTY process and cleanup |
| `list` | (none) | `{ sessions: [{ session_id, name }] }` | List active sessions |
| `rename` | `session_id`, `name` | `{ status: "ok" }` | Change session display name |

### 2.3 AgenticProcess PTY Actions

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/api/v1/graph/agentic_process/{id}/start` | POST | Start PTY linked to process; builds `claude --session-id` command; returns `{shell_id, worker_session_id, shell: <entity>}` |
| `/api/v1/graph/agentic_process/{id}/resume` | POST | New PTY with `claude --resume {worker_session_id}` |
| `/api/v1/graph/agentic_process/{id}/stop` | POST | SIGINT + close PTY, preserves `worker_session_id` for resume |

### 2.4 Response Wrapper

All responses are wrapped in `ResponseMessage`:

```json
{
  "message_type": "response_msg",
  "message_id": "...",
  "response_message_id": "{original_request_message_id}",
  "session_id": "shell-...",
  "content": { "status": "connected", "latest_seq": 42 },
  "error": null
}
```

---

## 3. Message Formats

### 3.1 PTY Output Message (Server → Client)

```json
{
  "message_type": "pty_output_msg",
  "message_id": "uuid",
  "provider_node_id": "local-machine",
  "session_id": "shell-1709...",
  "data": "G1szMm0kIGxzIC1sYQ==",
  "seq": 42
}
```

- `data`: Base64-encoded raw PTY bytes
- `seq`: Monotonic integer, starts at 1, increments per output chunk. Used for deduplication and replay.

### 3.2 PTY Session Status Message (Server → Client)

```json
{
  "message_type": "pty_session_status_msg",
  "message_id": "uuid",
  "session_id": "shell-1709...",
  "status": "connected",
  "latest_seq": 42
}
```

`status` values: `"connected"`, `"reattached"`, `"not_found"`, `"expired"`

### 3.3 Data Operation Message (Entity Updates)

Sent when session metadata changes (PTY started, closed, etc.):

```json
{
  "message_type": "data_op_msg",
  "message_id": "uuid",
  "to_entity": "compute_node-{id}",
  "op": "update",
  "data": { "active_pty_sessions": ["shell-1", "shell-2"] }
}
```

---

## 4. State Management

### 4.1 Backend State

#### Session Key

```python
pty_key = (compute_node_id, provider_node_id, session_id)
# Example: ("compute-node-abc", "local-machine", "shell-1709...")
```

#### PtyState (in-memory, `pty_session_manager.py`)

```python
class PtyState:
    pty_key: PtyKey                   # (compute_node_id, provider_node_id, session_id)
    attached_connections: set[str]          # ATTACHED — receive live output
    detached_connections: dict[str, float]  # DETACHED — parked (WS dropped), id -> detached_at
    cols: int                         # Current terminal width
    rows: int                         # Current terminal height
    name: str | None                  # Display name
    terminal_id: str | None           # Terminal identifier
    last_seq_received: int            # Latest output sequence number
    created_at: float                 # Unix timestamp
    last_attached_at: float | None    # Last time a connection attached
    last_detached_at: float | None    # Last time last connection detached
    provider_session_data: dict       # Provider metadata (e.g., PID)
```

#### History persistence (on-disk, `pty_stream_file.py`)

The in-memory `PtyReplayBuffer` was **removed** (commit `4466d9bc`): replaying raw recorded bytes into a terminal at a different width garbles cursor-relative repaints (ink/Claude TUIs erase-and-repaint N lines calibrated to the width at emission time). It was replaced by the framed on-disk stream (§10) plus client-side replay at the recorded sizes (§13). The per-session `seq` counter now lives on `PtyState`.

#### Database-Persisted State

| Entity | Field | Purpose |
|--------|-------|---------|
| `ComputeNode` | `active_pty_sessions: list[str]` | List of active session IDs |
| `AgenticProcess` | `pty_pid: str | null` | Current PTY session (null when no PTY) |
| `AgenticProcess` | `worker_session_id: str | null` | Claude CLI session ID (survives PTY restarts) |
| `AgenticProcess` | `compute_node_id: str | null` | Which ComputeNode hosts this PTY |

### 4.2 Frontend State

#### Shell entity (TypeScript SDK, `ts_sdk/src/entities/shell.ts`)

The shell is an ordinary cached entity (`type: 'shell'`) — there is no session
manager. Wire fields (`IShell`) plus the PTY handle:

```typescript
class Shell extends APIEntity<Shell> {
    name?: string | null;
    status?: string;                  // ShellStatus: idle | running | closing | closed | error
    workdir?: string | null;
    pty_pid?: string | null;          // backend PTY id
    compute_node_id?: string | null;
    agentic_process_id?: string | null;  // owning AgenticProcess
    readonly ptyConnection: PtyConnection;   // one per Shell, created in the constructor

    get connected(): boolean;         // ptyConnection.isLive
    get attached(): boolean;
    get ptyStarted(): boolean;
    attachPty(opts: IShellConnectionOptions): Promise<void>;
    sendInput(data: string): Promise<void>;
    resize(cols: number, rows: number): Promise<void>;
    start(opts?: IShellStartOptions): Promise<string>;
    close(): Promise<void>;
}
```

**PTY data listeners**: `shell.onOutput(fn)` (live output, only after attach),
`shell.onLine(fn)` (ANSI-stripped lines, including replay), and
`shell.on('status', s => ...)` (`'connected'` / `'disconnected'`).

#### PtyConnection (`ts_sdk/src/services/shell/ptyConnection.ts`)

- Holds `started`, `lastSeq`, the live `chunks` map and the attach state
- `routeOutput()` dedups by seq and decodes `pty_output_msg` chunks
- `attach()` / `sendInput()` / `resize()` call `compute_node` `terminal-command` over WS
- Output for a shell not yet in the entity cache waits in `ptyOrphanBuffer.ts`

#### React Hooks

| Hook | Purpose |
|------|---------|
| `useShell(shellId)` | Reactive `Shell` entity for one id (`ui/src/hooks/useShell.ts`) |
| `useOpenTerminal()` | Open builtin xterm or external terminal |
| `useResumeInTerminal()` | Resume Claude session in a ProcessTerminal |

### 4.3 Session Persistence (API-backed records)

Shell persistence is the `shell` FSRecord on the server (`flow_sdk/builtin/shell.py`:
`get_shell_record`, `close_shell_record`, `shell_pty_stream_path`), not localStorage.
The frontend reads it as `Shell` entities through `dataManager`; `Shell.list(computeNodeId)`
and `Shell.getActiveSessions()` list them.

The previous `localStorage`-based `PtySessionPersistence` interface has been removed.

### 4.4 Session Lifecycle

```
Shell entity (status: idle)
    │
    ├─ shell.start() / AgenticProcess.start() ──→ running (backend spawned, attachPty)
    │                      │
    │                      ├─ Page refresh ──→ backend keeps running
    │                      │                      │
    │                      │                      └─ route loader re-opens → attachPty() ──→ attached (restored)
    │                      │
    │                      ├─ shell.close() ──→ closing → closed (backend killed)
    │                      │
    │                      └─ Process exits ──→ closed (exit callback fires)
    │
    └─ start fails ──→ error
```

### 4.5 TTL Cleanup (Backend) — two bounded reapers, one running

Server startup (`_start_pty_parked_reaper`) runs a background task every **120 seconds**:

```python
pty_registry.start_cleanup_task()   # interval 120 s, ttl None, detach grace 900 s
```

1. **Parked grace** (runs in production, `reap_parked_connections`) — a `DETACHED` connection that does not reconnect within **900 s** is dropped from `detached_connections`, so a long-lived `PtyState` can't accumulate stale parked ids (a page reload mints a new connection id, so the id it parked never returns).
2. **Orphan TTL** (defined in `cleanup_expired_sessions`, **not started in production**) — a `PtyState` with an empty `attached_connections` set for > `ttl_seconds` is closed (PTY killed). `last_detached_at` is stamped when the last connection parks or detaches, arming the timer; a reconnect clears it. Only a caller that passes `ttl_seconds` to `start_cleanup_task` turns this on; whether it should ever run is an open product decision.

A `PtyState` is "orphaned" when **no connection is ATTACHED** (all parked or gone) — parked subscriptions still alive count as detached, so they don't keep the PTY alive on their own.

---

## 5. Refresh / Reconnect / State Restore

### 5.1 WebSocket Reconnection

Exponential backoff with jitter:

| Attempt | Delay |
|---------|-------|
| 1 | 500ms + random(0-1000ms) |
| 2 | 1000ms + random(0-1000ms) |
| 3 | 2000ms + random(0-1000ms) |
| ... | ... |
| 10 | 10000ms + random(0-1000ms) |
| 11+ | Give up, emit `on_reconnect_failed` |

### 5.2 Reattach Flow (Page Refresh)

```
1. Page loads → InteractiveTerminal mounts with empty xterm
2. Shell attaches over WS (terminal-command/attach) → live chunks start
   buffering in PtyConnection.chunks; backend asserts client size or jiggles
   the winsize so the running TUI repaints its live frame
3. onConnected (InteractiveTerminal):
   a. GET /api/v1/shell/{pty_id}/pty-stream  → framed history (§10)
   b. replayPtyStream(): headless xterm fed the frames AT THE RECORDED SIZES
      (resize frames honored, streaming TextDecoder), then SerializeAddon
      → serialized VT string + lastSeq (highest replayed output seq)
   c. term.reset() → write(serialized)  ← full scrollback restored
   d. write buffered live chunks with seq > lastSeq (dedup — stream frames
      and WS chunks share the per-session seq)
   e. shell.resize(term.cols, term.rows) → SIGWINCH → TUI repaints at the
      client's real dimensions
   f. subscribe live output
4. Any failure in (a)/(b) → silent fallback to live-only (step c..f without
   history) — identical to pre-replay behavior
```

**Race prevention**: an in-flight replay is cancelled by a connect-generation
token when the shell reconnects/disconnects mid-fetch; seq dedup prevents
double-applying output that is both in the fetched stream and in the live
chunk buffer.

### 5.3 Sequence Number Deduplication

Both backend and frontend track sequence numbers:

- **Backend**: `last_seq_received` on `PtyState`
- **Frontend**: `lastSeq` on the shell's `PtyConnection`

When `seq <= ptyConnection.lastSeq` (and `lastSeq > 0`), the chunk is discarded.

---

## 6. Frontend Components & Entities

### 6.1 Component Hierarchy

```
ContentPanel (routing)
  └─ ProcessTerminal (processId prop)
       └─ TabbedTerminal (multi-tab manager)
            ├─ Tab Bar (tabs, rename, context menu)
            ├─ InteractiveTerminal (sessionId="shell-1")  ← active, display: block
            ├─ InteractiveTerminal (sessionId="shell-2")  ← hidden, display: none
            └─ InteractiveTerminal (sessionId="shell-3")  ← hidden, display: none
```

**All terminals stay mounted** — inactive tabs use `display: none` instead of unmounting. This prevents PTY data loss during tab switches.

**Lazy PTY connection** — on page reload, all N terminal tabs are mounted but PTY connections are deferred until a tab is first activated. This prevents the "thundering herd" of N simultaneous `attach`+`start` requests on load. See §6.5 for details.

### 6.2 InteractiveTerminal

**File**: `ui/src/components/terminal/interactive-terminal/InteractiveTerminal.tsx`

**xterm.js Configuration**:
```typescript
{
  scrollback: 50000,
  convertEol: true,
  cursorBlink: true,
  scrollOnUserInput: true,
  disableStdin: false,
  cursorStyle: 'block',
  fontFamily: FONT_FAMILY,     // terminalConfig.ts: "Cascadia Code", "Fira Code", "JetBrains Mono", Menlo, Monaco, …
  fontSize: FONT_SIZE_PX,      // terminalConfig.ts: 14
  allowTransparency: true,
}
```

**Addons**: `FitAddon` (auto-size), `WebLinksAddon` (clickable URLs)

**Parser Interception** (prevents xterm auto-reply loops):
```typescript
term.parser.registerCsiHandler({ final: 'c', prefix: '?' }, () => true);  // Device Attributes
term.parser.registerCsiHandler({ final: 'I' }, () => true);                // Focus In
term.parser.registerCsiHandler({ final: 'O' }, () => true);                // Focus Out
```

**Ctrl+C**: Redirected to clipboard copy (not SIGINT). Backend shell handles Ctrl+C natively.

### 6.3 TabbedTerminal

**File**: `ui/src/components/terminal/TabbedTerminal.tsx`

- Controlled component: `activeSessionId` + `onActiveSessionChange` from parent
- Tab creation generates session ID: `shell-{Date.now()}`
- Tab auto-numbering: "Terminal 1", "Terminal 2", etc.
- Double-click tab to rename
- Context menu: Close, Close All, Close All But This, Close to the Right
- Claude CLI injection: sets `session.initialCommand` (e.g., `claude --session-id {id}`)
- "Full Trust Mode" banner when `skipPermissions=true`

### 6.4 ProcessTerminal

**File**: `ui/src/components/process-terminal/ProcessTerminal.tsx`

- Loads `AgenticProcess` entity with `watch: true` (live updates)
- Extracts `pty_pid` from process entity
- Syncs local `activeSession` with `process.pty_pid` when it changes
- Renders `TabbedTerminal` with `process` prop

### 6.5 ProcessToolbar

**File**: `ui/src/components/terminal/interactive-terminal/ProcessToolbar.tsx`

- Toggles for `--chrome` and `--dangerously-skip-permissions` flags
- Session info popover (status, workdir, session ID, command)
- Saves flags to `context_data` on AgenticProcess entity
- Shows `RestartRequiredOverlay` when flags change

### 6.5 Lazy PTY Loading — Thundering Herd Prevention

**Problem**: On page reload, `TabbedTerminal` mounts all N terminal tabs with `visibility: hidden`. Without lazy loading, each `InteractiveTerminal` would call `attach`+`start` immediately — N simultaneous PTY connections.

**Solution**: PTY attach is the route loader's job (URL-first), not the mounted view's: `load-shell.ts` calls `shell.start()` and `AgenticProcess.start()` calls `shell.attachPty()`, so only the tab being opened attaches. The SDK keeps an activation gate on the single lifecycle entry point, `Shell.attachPty()`.

#### Shell SDK fields (transient, not persisted)

```typescript
private _hasEverBeenActive = false;   // true once attachPty ran with isActive (the default)
readonly ptyConnection: PtyConnection; // always present; created in the Shell constructor
```

#### `Shell.attachPty({ isActive = true, cols, rows, ptyId, force, timeout })`

```
isActive=false, _hasEverBeenActive=false  →  return        (still deferred, no request)
isActive=true   →  set _hasEverBeenActive=true, proceed
→ ptyConnection.attach(ptyId, { force, timeout, cols, rows })
     already attached to ptyId (and !force)  →  no-op
     attach in flight for ptyId              →  returns the in-flight promise
     force                                   →  reset attach state, re-attach
```

`attach` does no byte replay: the server asserts the client's size and forces the TUI to repaint. History comes from the framed stream (§13).

#### `InteractiveTerminal` connect handler

```typescript
// Attach is issued by the loader; the view reacts once the PtyConnection is ready.
const unsubStatus = shell.on('status', (s: string) => {
  if (s === 'connected') onConnected();   // fetch + replay pty-stream (§13), write
                                          // shell.getPtyChunks() past the replayed seq,
                                          // shell.resize(term.cols, term.rows),
                                          // then shell.onOutput(handlePtyData)
  if (s === 'disconnected') onDisconnected();
});
if (shell.connected) onConnected();        // already attached on mount
```

`onConnected` also re-runs on `on_recovered` and `on_reconnected`; a `connectGen` token lets the newest run win. A dead PTY is re-attached with `shell.attachPty({ cols, rows, force: true })`.

### 6.6 Entity Relationships

```
AgenticProcess
  ├── shell_id ───→ Shell entity (frontend: shell.ptyConnection; shell.pty_pid = PTY id)
  │                         └── maps to PtyState (backend)
  ├── worker_session_id ──→ Claude CLI session (survives PTY restarts)
  └── compute_node_id ───→ ComputeNode
                             └── active_pty_sessions: [session_id, ...]
```

---

## 7. Terminal Resize — Three-Layer Alignment

Three layers must agree on terminal dimensions for correct rendering:

### 7.1 Layer 1: CSS Layout (pixel size)

```
TabbedTerminal (flex-col, h-full)
  └─ tab bar (fixed height)
  └─ terminal-panels (flex-1 overflow-hidden)
       └─ InteractiveTerminal (h-full, flex-col)
            └─ ProcessToolbar (if present, fixed height)
            └─ xterm container div (flex-1 min-h-0)  ← MEASURED ELEMENT
```

The xterm container gets whatever pixel space remains after the tab bar and toolbar. `flex-1 min-h-0` makes it fill remaining space without overflowing.

### 7.2 Layer 2: FitAddon (pixels → cols/rows)

xterm.js's `FitAddon` measures the container's pixel dimensions, divides by the character cell size (based on font size/family), and calls `term.resize(cols, rows)` to set the grid dimensions.

**Trigger points** (with line references in InteractiveTerminal.tsx):

| Trigger | When | Why |
|---------|------|-----|
| Init (~line 253) | `fit.fit()` after 50ms delay once xterm mounted | Initial sizing |
| ResizeObserver (~line 554) | Container div changes pixel size | Window/panel resize |
| Tab activation (~line 588) | `requestAnimationFrame` when tab becomes active | Tab was `display:none`, needs remeasure |
| Post-PTY-start (~line 431) | After PTY connects | Corrects fallback 80x24 to actual size |

### 7.3 Layer 3: Backend PTY resize (cols/rows → OS pseudoterminal)

After FitAddon updates xterm's cols/rows, `handlePtyResize` sends the new dimensions to the backend:

```
InteractiveTerminal.handlePtyResize(cols, rows)
  → shellManager.resizePty(sessionId, cols, rows)
    → WebSocket: POST terminal-command/resize { session_id, cols, rows }
      → ComputeNode._resize_pty()
        → local_compute_provider.resize_pty(node_id, session_id, cols, rows)
          → process.setwinsize(rows, cols)   ← OS-level pty resize (SIGWINCH)
```

The OS PTY sends `SIGWINCH` to the running shell process (bash/zsh/claude), which queries the new window size and redraws accordingly.

### 7.4 Debouncing

The `ResizeObserver` calls `fit.fit()` **immediately** (so xterm reflows text instantly), but the **backend resize is debounced by 250ms** (`resizeTimeoutRef`). This avoids flooding the WebSocket during a window drag-resize — only the final size gets sent to the backend.

### 7.5 Initial Size & Correction

When `startPty` is first called (~line 422), it passes `terminalRef.current.cols || 80` and `rows || 24`. If the terminal hasn't been fitted yet, it falls back to 80x24. The **post-PTY-start fit** (~line 428-441) corrects the backend to match the actual visible size.

### 7.6 Transition Guard

`isTransitioningRef` prevents resize operations during the **150ms** after `sessionId` changes. This avoids stale resize calls hitting the wrong session.

### 7.7 Backend Resize Optimization

```python
# flow_sdk/compute/providers/base_pty_state.py:69 (PTY handle resize)
if session and session.cols == cols and session.rows == rows:
    return  # Skip — no SIGWINCH
```

Prevents unnecessary `SIGWINCH` signals that cause zsh to redraw with `%` artifacts, particularly noticeable during reattach.

### 7.8 Dimension Defaults

| Parameter | Default | Source |
|-----------|---------|--------|
| `cols` | 80 | Backend fallback if not provided |
| `rows` | 24 | Backend fallback if not provided |

Actual values are computed by `FitAddon.fit()` based on container pixel dimensions and font metrics (cell width/height).

---

## 8. PTY Process Layer

### 8.1 Shell Selection

| Platform | Shell |
|----------|-------|
| macOS | `/bin/zsh` |
| Linux | `/bin/bash` (fallback: `/bin/sh`) |
| Windows | PowerShell 7 → powershell.exe → cmd.exe |
| Custom | `$SHELL` environment variable |

### 8.2 Environment Setup

```python
env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDECODE")}
env["TERM"] = "xterm-256color"
env["FLOWPAD_PTY_SESSION_ID"] = session_id
```

### 8.3 Cross-Platform PTY Libraries

| Platform | Library | I/O Types |
|----------|---------|-----------|
| Unix/macOS | `ptyprocess.PtyProcess` | bytes in, bytes out |
| Windows | `winpty.PtyProcess` | str in, str out |

### 8.4 Output Read Thread

- Daemon thread (`daemon=True`) per PTY session
- Non-blocking reads: `process.read(1024)`
- Handles `EOFError` (PTY closed) and process death
- Calls `on_output(data_bytes)` for each chunk
- Calls `on_exit(exit_code)` when process terminates
- Closes the PTY as its last step: nothing reads it any more, and the garbage collector would keep its descriptor open
- Cross-platform normalization: winpty returns str → encoded to bytes

### 8.5 Initial Command Injection

For `initial_command` (e.g., `claude --session-id xxx`):

1. Wrap output callback to detect first output (shell prompt ready)
2. Spawn background thread waiting on `prompt_ready` event
3. On signal: wait 100ms grace period, then write `{command}\r`
4. Timeout: 5 seconds

---

## 9. Key Files Index

| File | Layer | Purpose |
|------|-------|---------|
| `flow_sdk/compute/providers/local_compute_provider.py` | Backend | PTY spawn, read, write, resize, cross-platform |
| `flow_sdk/builtin/faas/compute_node.py` | Backend | REST action handlers, output routing, session coordination |
| `flow_sdk/builtin/faas/pty_session_manager.py` | Backend | Session lifecycle, TTL cleanup, connection tracking |
| `flow_sdk/compute/providers/desktop/pty_stream_file.py` | Backend | Framed on-disk stream: output(+seq)/resize frames, rolling truncation (§10) |
| `flow_sdk/compute/providers/base_pty_session.py` | Backend | Pty handle: resize/repaint + resize-frame recording (incl. jiggle flips) |
| `flow_sdk/server/routes/pty_stream.py` | Backend | `GET /api/v1/shell/{id}/pty-stream` — serves the framed stream (§13) |
| `ui/src/components/terminal/interactive-terminal/pty-replay.ts` | Frontend | Attach-time replay: headless xterm + SerializeAddon at recorded sizes |
| `flow_sdk/api/messages.py` | Backend | PtyOutputMessage, PtySessionStatusMessage definitions |
| `flow_sdk/builtin/agentic_processor.py` | Backend | start-pty, resume-pty, kill-pty actions |
| `server/routes/websocket.py` | Transport | WebSocket endpoint, connection management, message routing |
| `server/routes/ws_rest.py` | Transport | REST-over-WebSocket message handling |
| `ts_sdk/src/websocket.ts` | Transport | Client WebSocket, reconnection, message dispatch |
| `ts_sdk/src/services/shell/shellManager.ts` | Frontend SDK | Session CRUD, PTY commands, output routing, orphan buffer |
| `ts_sdk/src/services/shell/shellSession.ts` | Frontend SDK | Session state, PTY data listeners, persistence |
| `ui/src/components/terminal/interactive-terminal/InteractiveTerminal.tsx` | Frontend UI | xterm.js integration, resize, reattach, input/output |
| `ui/src/components/terminal/TabbedTerminal.tsx` | Frontend UI | Multi-tab management, session creation, Claude CLI injection |
| `ui/src/components/process-terminal/ProcessTerminal.tsx` | Frontend UI | AgenticProcess → TabbedTerminal binding |
| `ui/src/components/terminal/interactive-terminal/ProcessToolbar.tsx` | Frontend UI | CLI flag toggles, restart overlay |
| `ui/src/hooks/use-shell.ts` | Frontend | React hooks for shell state (useShell, useShellSession) |
| `ui/src/store/use-terminal-state-store.ts` | Frontend | Zustand store for active session ID |

---

## 10. PTY Stream File Persistence (framed)

Each PTY session persists its output to a `.pty` file on disk via
`PtyStreamFile` (`flow_sdk/compute/providers/desktop/pty_stream_file.py`).
The file is the source for attach-time history replay (§13) and survives
server restarts.

### 10.1 Storage

```
~/.flow/instances/<name>/records_data/shell/<id>/<pty_pid>.pty
```

### 10.2 Format — framed JSONL

Raw-byte logs cannot be replayed safely (see §13.2), so the file is a framed
JSONL stream: one JSON value per line.

```
{"v": 1, "cols": 100, "rows": 30}      ← header: format version + initial size
["o", "<base64 output chunk>", 42]      ← output frame (one PTY read) + seq
["r", [80, 24]]                         ← resize frame (cols, rows)
["t", 1798445070984]                    ← time mark (epoch ms) of the output after it
```

- **Output frames** carry the same per-session `seq` as the WS
  `pty_output_msg` chunks — replaying clients dedup against buffered live
  chunks by seq.
- **Resize frames** are appended for every actual winsize change, at their
  exact stream position: `PtySession.resize()` and **both** flips of the
  `force_repaint()` jiggle (output emitted between the flips is calibrated to
  the transient size and must be reinterpreted at it).
- **Legacy detection**: files not starting with `{` are pre-framing raw bytes,
  surfaced as `v: 0` with unknown size; the client skips replay for them
  (replaying at a guessed width is exactly the garble this design removes).

### 10.3 Rolling truncation — frame boundaries only

When the file exceeds `max_size_bytes` (default 30 MB) it is compacted to 75%
by dropping **whole frames** from the front — never splitting an escape
sequence mid-byte. The header is rewritten to the winsize in effect at the
first retained frame (resize frames folded in as they are dropped). A torn
final line (crash mid-write) is dropped by the reader. The writer caches the
file size in memory, so the hot output path performs no `stat()` per chunk.

**Modes survive the cut, and a new process starts without the dead one's.**
The private modes a program sets once at startup — alternate screen, mouse
tracking and encoding, cursor keys, focus reporting, bracketed paste, cursor
visibility — are exactly what front-truncation would drop, and replay rebuilds
the terminal from what is left. So `_truncate_front` computes the modes still in
force at the cut and carries them in a first output frame, and a respawn into
the same file calls `PtyStreamFile.mark_new_generation()`, which appends a frame
turning them off before the new process writes (a classic-renderer process must
not inherit a fullscreen screen). Neither frame carries a seq, so
generation-scoped readers never see them. Keep both rules when editing
`pty_stream_file.py`: without them the wheel has nothing to scroll
([pty-scroll.md](pty-scroll.md#issue-log), issues 2 and 4).

### 10.4 Lifecycle

- **Created**: lazily on first write (header + first frame).
- **Written**: every `on_pty_output` chunk (PTY read thread) and every resize
  (event loop) — a small lock prevents torn lines across the two writers.
- **Deleted**: when the session is closed.
- **Recovered**: after a server restart the file still serves full history to
  reattaching clients; the shell record recovery (§11) respawns the PTY.
- Each refresh appends the attach-repaint output (a few rows), so the file
  grows slowly with refresh count — bounded by the rolling cap.

## 11. Shell Session Recovery

On server restart, sessions that were running before the shutdown need to be recovered. The recovery flow is triggered during bootstrap, after the local `ComputeNode` is created.

### 11.1 Recovery Flow

1. `ComputeNode.recover_shell_sessions()` is called from the bootstrap endpoint.
2. It delegates to `scan_for_recovery()` which finds all `ShellSessionRecord`s with `status == RUNNING`.
3. For each record:
   - If the `workdir` path no longer exists, the record is marked `CLOSED`.
   - Otherwise, `start_machine_pty_session()` is called with the original `session_id` and `connection_id=None` (no WebSocket client yet).
   - On success, the record's `last_active_at` is updated via `touch()`.
   - On failure (exception), the record is marked `CLOSED`.
4. The function returns the count of successfully recovered sessions.

### 11.2 Design Decisions

- Recovery uses the original `session_id` so frontend clients can reconnect seamlessly.
- `connection_id=None` is passed because no WebSocket client is attached at recovery time; clients attach later via the normal attach flow.
- Recovery is triggered from bootstrap (not `server.on_startup()`) to ensure all entities are initialized first.

## 12. Shell Session Record Lifecycle

The `shell` FSRecord (`flow_sdk/builtin/shell.py`, status values `ShellStatus`) tracks the full lifecycle of a shell session on disk. The record is created when a PTY is started and transitions through states until closed.

### 12.1 State Machine

```
start_machine_pty_session()                       (flow_sdk/builtin/faas/pty_actions.py)
  → get_shell_record(shell_id), else FSRecord(type="shell", status=RUNNING).save()
  → Create PtyStreamFile at shell_pty_stream_path(record.id, pty_pid)
  → Store PtyStreamFile on session_state.pty_stream_file

on_pty_output()
  → pty_stream_file.write(data, seq)  (if pty_stream_file is set)

close_session()                                   (desktop/pty_session_manager.py)
  → Remove the session from the registry's states
  → close_shell_record(record)  → status CLOSED
  → pty_stream_file.delete()
  → compute_provider.close_pty_session()
```

### 12.2 API Endpoints

| Action | Method | Purpose |
|--------|--------|---------|
| `list-shell-sessions` | GET | List all ShellSessionRecords on disk |
| `get-shell-session` | GET | Get a single record by `session_id` query param |
| `update-shell-session` | POST | Update mutable fields: `name`, `is_visible`, `tab_order` |

---

## 13. Attach-Time History Replay

Restores **full terminal scrollback on page refresh / reattach** without
garbling, even across resizes. Replaces the removed raw-byte
`PtyReplayBuffer` (`4466d9bc`). Design validated by a fuzz matrix before
implementation — see §13.5.

### 13.1 Architecture

```
            RECORD (server, always-on)                REPLAY (client, on attach)
┌────────────────────────────────────────┐   ┌─────────────────────────────────────────┐
│ on_pty_output(data)                    │   │ GET /api/v1/shell/{pty_id}/pty-stream   │
│   seq = session.next_seq()             │   │   → {v, cols, rows, events[]}           │
│   PtyStreamFile.write(data, seq)  ──┐  │   │ replayPtyStream():                      │
│                                     │  │   │   headless xterm @ header size          │
│ PtySession.resize(c, r)             │  │   │   for each frame:                       │
│   provider.resize_pty(...)          │  │   │     "o" → write(streaming-decoded text) │
│   PtyStreamFile.write_resize(c, r) ─┤  │   │     "r" → await flush; term.resize(c,r) │
│                                     │  │   │   SerializeAddon.serialize()            │
│ force_repaint() jiggle (both flips)─┘  │   │ visible xterm: reset() → write(serial)  │
│                                        │   │ write live chunks with seq > lastSeq    │
│         <pty_pid>.pty (framed JSONL,   │   │ shell.resize(real dims) → TUI repaints  │
│          30MB rolling, §10)            │   │ subscribe live output                   │
└────────────────────────────────────────┘   └─────────────────────────────────────────┘
```

This is the industry pattern (VS Code's pty-host runs `@xterm/headless` +
SerializeAddon; tmux/zellij keep a server-side grid): **never replay raw
bytes — interpret them once in a terminal emulator at the sizes they were
emitted for, then serialize the resulting state.** Flowpad runs the emulator
client-side (in the page) instead of server-side: the framed file preserves
everything needed, and the browser already ships the exact same xterm engine
as the visible terminal.

### 13.2 Why raw replay garbles (the removed design)

PTY output is calibrated to the winsize at emission time. ink/React TUIs
(Claude Code) repaint by cursor-up-N + erase-line + reprint; with a different
width, lines wrap differently, the cursor-relative moves land on the wrong
rows, and the screen smears. The same bytes are only meaningful at the
recorded size — hence resize frames at exact stream positions, and replay in
an emulator that honors them. xterm reflow then converges the final state:
content written at width A and reflowed to B equals content written at B.

### 13.3 Non-negotiable disciplines (fuzz-derived)

1. **Decode bytes → string with a streaming `TextDecoder` before
   `term.write()`** — never feed re-chunked raw `Uint8Array`s. xterm.js's own
   binary input path silently DROPS a 3-byte UTF-8 char whose trailing bytes
   arrive in a separate `write()` (`[E2 80][94]` → em-dash lost; `—`, `›`,
   `…`, and emoji-ZWJ are all `E2 80 xx`). The live WS path
   (`ptyConnection.appendOutput`) already does this; the replayer must too.
2. **Flush queued writes before every resize** — xterm's write queue is
   async; a resize that overtakes queued output reinterprets it at the wrong
   width.
3. **Record every actual winsize change**, including both repaint-jiggle
   flips.
4. **Preserve recorded chunk boundaries** in the framed file; dedup
   replay-vs-live by the shared seq.
5. The stream endpoint returns the standard `ApiSuccessResponse` envelope —
   the ts_sdk axios interceptor unwraps `response.data.data`; bare JSON
   silently breaks the client.

### 13.4 Known upstream issues (with repros)

| Issue | Impact | Workaround | Repro / link |
|-------|--------|------------|--------------|
| xterm.js drops a multi-byte UTF-8 char when a `write(Uint8Array)` split leaves a `0x80` continuation byte in interim decoder state (`Utf8ToUtf32.decode` counts interim bytes by value-truthiness; `0x80 & 0x3F === 0`) | chars like `—` `›` ZWJ vanish at unlucky chunk boundaries | string-decode discipline (§13.3.1) | [xtermjs/xterm.js#6003](https://github.com/xtermjs/xterm.js/issues/6003) · `tests/pty_fuzz/xterm-utf8-split-repro.mjs` |
| `@xterm/headless` 6.0.0 declares `module: lib/xterm.mjs` but ships `lib-headless/xterm-headless.mjs` — bundlers preferring `module` (Vite) cannot resolve the package | frontend build fails | vite alias in `ui/vite.config.ts` pointing at the shipped `.mjs` | `tests/pty_fuzz/xterm-headless-module-entry-repro.mjs` |
| `SerializeAddon` loses the leading blank cells of a wrapped continuation row (+1 adjacent cell at exact-fit boundaries); such rows arise from reflow gaps when a resize lands mid-soft-wrapped-line | rare cosmetic loss inside one historical wrapped line | none (bounded-loss oracle documents it in `pty-replay-production.test.ts`) | `tests/pty_fuzz/serialize-wrapped-blank-repro.mjs` |
| `SerializeAddon` writes the mouse *tracking* mode (`?1003h`) but never the *encoding* (`?1006h`), so a restored terminal has tracking on and xterm's default X10 encoding — and xterm emits X10 reports on `onBinary`, which nothing forwards | after a re-attach, every wheel tick and click in a fullscreen TUI is dropped in the browser | `replayPtyStream` tracks the program's encoding switches and appends the last one | [pty-scroll.md#3](pty-scroll.md#3--replay-dropped-the-mouse-encoding) · `ui/tests/unit/pty-replay-mouse-encoding.test.ts` |

### 13.5 Validation

- **Theory matrix** (`ui/tests/unit/pty-replay-equivalence.test.ts`):
  17 bash content strategies × 6 resize schedules × 6 chunk-split schedules +
  serialize→restore + negative controls + 3×3MB real Claude session streams —
  759/759. Negative control reproduces the old garble on demand (naive
  different-width replay diverges for every width-exercising strategy).
- **Production matrix** (`ui/tests/unit/pty-replay-production.test.ts`):
  fixtures recorded through the real `PtyStreamFile` writer (incl. 64KB-cap
  truncation set), replayed through the real `replayPtyStream()` — 123/123.
- **Backend** (`tests/unit/test_pty_stream_file.py`,
  `tests/api/test_pty_stream_endpoint.py`): framed format, frame-boundary
  truncation, header rewrite, legacy/torn-line handling, resize-frame
  ordering through the real HTTP API.
- **Fuzzer**: generators + recorder + axes documented in
  `tests/pty_fuzz/README.md` (`strategies.sh`, `record_streams.py`
  `--production` mode).
- **Live e2e** (debugMCP, isolated `instance_ctl` instance): 5,024px of
  adversarial scrollback + 2 mid-history resizes survives refresh pixel-clean
  (pre-replay behavior: 624px live frame only); typing/live-stream/restart
  all functional after replay; refreshes idempotent.

### 13.6 Refresh vs Restart — two recovery paths

| | Refresh (attach replay) | Restart session |
|---|---|---|
| Mechanism | framed-stream replay (§13.1) | kill PTY + respawn `claude --resume <session_id>` |
| Source | `<pty_pid>.pty` (exact bytes, recorded sizes) | Claude's session transcript (`.jsonl`) |
| Live process | untouched | restarted |
| Depth | 30MB rolling window | full conversation re-render |
| Use | every reattach, automatic | deep fallback (stream truncated/lost, legacy v0 session) |

---

## 14. Rendering Layers — xterm terminal vs Chat UI

An interactive agent tab (`InteractiveTerminal.tsx`) can present the *same*
agentic session two ways. This section is the consolidated reference for the two
renderers, their transports, and how each derives its content. **Mode switching
UX (the switch control, View mode) is owned by `docs/viewmodes.md`; the
headless/PTY session concept is owned by the headless⇄PTY mode docs — this
section only covers what each renderer draws and from where.**

### 14.1 The two renderers

| | **xterm terminal** | **Chat UI** (`SimpleChatPane`) |
|---|---|---|
| Component | xterm.js instance in `InteractiveTerminal.tsx` (§6.2) | `SimpleChatPane.tsx` → `TurnGroupsList` (dense message + tool-chip rows) |
| Data source | **PTY byte stream** (`pty_output_msg` over WS + attach replay, §1/§13) | **`AgenticProcess.flowDataStream`** — transcript-derived `FlowData` items |
| Transport that feeds it | PTY only | Transport-independent (see §14.3) |
| Availability | **PTY mode only** — needs a live PTY/shell | **Both** PTY-mode and headless processes |
| DOM | `xtermContainerRef` div, always mounted in PTY mode | absolute `z-[60]` overlay *above* the xterm (`InteractiveTerminal.tsx:1753`) |

The chat UI is an **opaque overlay** painted over the xterm, not a replacement:
in PTY mode the xterm stays mounted and fitted underneath (comment at
`InteractiveTerminal.tsx:1749-1752`), so toggling chat⇄terminal is instant and
never resets the PTY.

### 14.2 Which renderer shows — selection logic

All in `InteractiveTerminal.tsx` (the `showSimpleChat` derivation):

```
surface      = useSessionSurface()                // 'vibe'|'chat'|'terminal', or null = not known yet
wantChat     = surface === 'chat'
isHeadless   = !embedded && process.pty_mode === false
showSimpleChat = isHeadless || (wantChat && !embedded && process)
canToggleView  = !embedded && process
```

- **One mode.** The surface is derived from the View mode alone
  (`surfaceForViewMode`): Vibe ⇒ the vibe workspace, Standard ⇒ chat pane,
  Advanced/Dev ⇒ xterm. There is no second "chat mode" preference — it existed
  briefly and could drift out of sync with View mode (both carried a `vibe`, and
  each control wrote only its own), so it was folded into this one.
- **`null` = not known yet.** `InstancePreferences.get()` cannot distinguish
  "nothing stored" from "nothing read in yet" — both return the registry default
  — so `useSessionSurface` gates on `usePreferenceResolved(PrefKey.VIEW_MODE)`
  and reports `null` until the value is known. This matters only on the first
  load in a browser profile: boot keys are seeded synchronously from
  localStorage, so every later load resolves before first paint, but without the
  seed the default would paint the wrong surface for ~1s until
  `preferences.json` lands. `InteractiveTerminal` covers the pane
  (`surfacePending`, `InteractiveTerminal.tsx:192`) and withholds the mode switch
  and bottom ribbon until it resolves; the xterm still mounts and attaches
  underneath, so the hold costs no open latency. See
  `tests/unit/session-surface-first-paint.test.tsx`.
- Console/global helpers: `window.setView('vibe'|'standard'|'advanced'|'dev')` /
  `getView()`.
- **Embedded** terminals (chat side panel) and **shell-only** tabs (no
  `AgenticProcess`) always keep the xterm — `showSimpleChat` requires `process`
  and `!embedded`.
- **Headless** (`pty_mode === false`): the chat pane is forced on **and the xterm
  container is not rendered at all** (`InteractiveTerminal.tsx:1675`, `!isHeadless
  && <div ref={xtermContainerRef}>`). The mount effect early-returns on the
  missing ref, so no `PtySync` attach is attempted for a process that has no
  shell.

**The control** is the footer `ViewToggle` — the single mode selector, showing
the CURRENT mode as the selected segment. (An in-context twin briefly lived in the
terminal header; it was removed because two controls picking the same thing is
exactly the overlap this design set out to end.)

Every pick is URL-first: the click only navigates (`?viewMode=`), and the mounted
URL adopts the mode as the preference, so the arrangement is shareable and
back-safe. Picking a mode whose surface implies a different TRANSPORT also moves
the worker — that reconcile lives in an effect (`useProcessSurface`), not in the
click handler, so it happens however the mode changed: the toggle, a `?viewMode=`
URL, or `window.setView()`. See `docs/agent-management/mode-switching.md`.

### 14.3 Where the chat UI's content comes from (NOT the PTY)

The chat UI reads `AgenticProcess.flowDataStream` (`use-agentic-process-stream.ts`
via `useSyncExternalStore`; `use-flow-data-trace.ts` for the gutter). That stream
is populated from three sources, **none of which parse xterm/PTY bytes**
(`FlowDataSource`):

1. **History** (`source=history`) — one-shot `AgenticProcess.loadHistory()`
   (`ts_sdk .../agentic-process.ts:1540`) calls the backend `get-history` action
   (`flow_sdk/builtin/agentic_process/agentic_process.py:3557`), which is
   **driver-supplied and stateless**: `driver.load_history(process)` *"Replay
   transcript as FlowData"* (`cli_worker_base_driver.py:589`). Source of truth is
   the worker's own transcript (Claude/Codex `~/.../*.jsonl`), not the PTY.
2. **Live stream** (`source=stream`) — worker drivers + `listen.py` fan-out ingest
   `FlowData` over the WebSocket as the turn runs.
3. **Sniffer** (`source=sniffer`) — forwarded agent-hook events
   (`snifferManager.ts`), opt-in/default-off.

`flowDataStream.ingest`/`ingestBatch` merge and dedup across all three. The
consequence for the hypothesis below: in PTY mode the chat UI is **not** a parse
of what the xterm shows — it is an independent transcript-backed render that
happens to sit over the xterm.

### 14.4 Hypothesis check

> *"The chat UI can overlay BOTH transports (PTY and JSON stream); the xterm view
> is available ONLY in PTY mode."*

**Confirmed**, with one clarification on *how*:

- ✅ **xterm is PTY-only.** Headless processes render no xterm
  (`InteractiveTerminal.tsx:1675`); the xterm's only data source is the PTY byte
  stream.
- ✅ **Chat UI works over both.** In headless mode it is the sole view; in PTY mode
  it overlays the live xterm.
- ⚠️ **Clarification:** the chat UI does **not** render *over the raw PTY* in the
  sense of interpreting PTY bytes. Both PTY-mode and headless chat UIs render the
  **same transcript-derived `FlowData` stream** (§14.3). The PTY and the
  transcript are two parallel products of one worker; xterm consumes the former,
  chat consumes the latter. So "overlay both transports" is accurate at the UI
  level (the chat pane is available in both modes) but the chat pane's *bytes*
  never come from the PTY transport in either mode.

### 14.5 Shared composer

Both views share one bottom ribbon (`TerminalBottomRibbon` → `ChatComposerBar`)
so the composer is identical whether the chat overlay or the xterm is on top;
`SimpleChatPane` deliberately does not carry its own composer (comment at
`SimpleChatPane.tsx:20-33`).


---

## 15. Startup Budget — how long a session takes to accept input

Measured on one macOS dev host (`claude` 2.1.220, local backend, warm), 5 runs
per layer. All four use the **same readiness criterion** — the driver's
`pty_composer_ready_pattern` (`cli_drivers/claude/driver.py:70`,
`❯ Try "` / `❯ ───`), i.e. the composer is painted and will accept a keystroke —
so the layers are directly comparable.

| Layer | What is timed | ready (median) | range |
|---|---|---|---|
| Bare CLI | `claude` in a raw PTY, no Flowpad | **953 ms** | 872–1796 |
| Python / HTTP | `createProcess` → `open`, polling the framed stream | **1816 ms** | 1623–2231 |
| ts_sdk | `ComputeNode.createProcess` → `open` → `attachPty` | **1638 ms** | 1499–1991 |
| Browser | click *Start Claude* → composer in the xterm | **2100 ms** | 1659–2182 |

Reading it:

- **Flowpad's overhead over the bare CLI is ~700–1150 ms**, and ~850 ms of that
  lands before the PTY exists: `createProcess` (entity mint + save) then `open`
  (shell materialize + spawn). Claude's own ~950 ms boot then overlaps the tail.
- **Python vs ts_sdk is not a real gap.** Both drive the identical two actions;
  the difference is measurement — the HTTP harness polls
  `GET /shell/{id}/pty-stream` on an interval, the SDK reads the live WS chunk
  store. Treat both as ~1.6–1.8 s.
- **The browser adds ~300–450 ms** over the SDK path: route navigation, terminal
  mount, and replay-through-headless-xterm (§13) before the live attach.
- **The first click in a freshly loaded page cost 7547 ms** — capability probe
  (`capabilityManager.ensureChecked`) plus first terminal mount. Every subsequent
  tab in the same page was ~1.7–2.2 s. That cold path, not the steady-state
  number, is where the remaining headroom is.

The nearest standing guard is `ui/tests/long_tests/open_tab_timing.test.ts`
(execute < 4500 ms, prompt visible in the scrollback < 7000 ms) — budgets loose
enough that a regression of the size this table would show slips under them;
`create_process_claude_timing.test.ts` logs its number without asserting one.
Absolute numbers are host-bound, so the decomposition (which layer owns which
slice) is the durable part, not the millisecond values.

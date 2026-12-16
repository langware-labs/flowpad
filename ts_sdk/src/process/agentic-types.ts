/**
 * Shared status and UI types for AgenticProcess.
 *
 * The session's status is ONE saved value, `status` (see `session-status.ts`): the backend moves it,
 * the frontend reads it. "A turn is in flight" is `isWorking`, "can take a prompt" is
 * `acceptsPrompt`. `WorkerStatus` below is the worker's raw state, a diagnostic only.
 */

/**
 * The CLI worker vendors a process can run.
 *
 * ONE spelling, in the SDK, because the app currently carries several
 * incompatible ones — `'claude'` vs `'claude_code'`, with and without
 * `'workflow'`, with and without `'opencode'` — and picking the wrong union at a
 * call site silently yields `undefined` rather than an error (the app's
 * `type-check` script is a no-op, so nothing catches it).
 *
 * New vendors add a member HERE; every signature that accepts a vendor should
 * reference this rather than re-spelling the union inline.
 */
export type WorkerType = 'claude_code' | 'codex' | 'copilot' | 'opencode';

/**
 * Expert-level state of the worker running inside the process.
 *
 * Mirrors the Python ``WorkerStatus`` enum in ``flow_sdk/fs_records/agent_status.py``.
 * Arrives on the wire as the ``worker_status`` field on ``AgenticProcess``.
 *
 * A diagnostic: what the transcript shows. The session's meaning is its saved ``status``.
 */
export enum WorkerStatus {
  /** Worker spun up; transcript not yet materialised. Replaces the former INIT + EMPTY split. */
  INITIALIZING = 'initializing',
  /** Workflow default — no Claude session linked yet; ready for input. */
  IDLE         = 'idle',
  /** Terminal — finished cleanly (end_turn / last-prompt). */
  COMPLETE     = 'complete',
  /** Terminal — abnormal end (stop_sequence / crash). */
  ERROR        = 'error',
  /** Terminal — user interrupted (Escape / Ctrl-C). */
  INTERRUPTED  = 'interrupted',
  /** Terminal — stale file >5 min with no terminal signal. */
  INACTIVE     = 'inactive',
  /**
   * Projection — the turn ended cleanly (COMPLETE/ERROR/INTERRUPTED) within
   * the last ~5 minutes and the worker sits at its prompt waiting for the
   * next user message; ages out to INACTIVE. Mirrors the Python
   * ``WorkerStatus.PENDING_USER`` (``flow_sdk/builtin/worker_status.py``).
   * A diagnostic, like every worker status; it is not in the ready baseline
   * (Python's gold ``is_ready_for_input`` excludes it too — only the
   * queue-drain superset admits it).
   */
  PENDING_USER = 'pending_user',
  /**
   * The turn ended, but work it launched (a background command, a subagent) is
   * still running and will wake the worker when it ends. Reported by the worker
   * itself, not read from the transcript. In NO helper set: the turn is over
   * and the session is not done.
   */
  BACKGROUND_WORK = 'background_work',
  /** Active — user message received; Claude hasn't responded yet. */
  WORKING      = 'working',
  /** Active — assistant generating. */
  THINKING     = 'thinking',
  /** Active — Claude dispatched tool(s). */
  TOOL_CALL    = 'tool_call',
  /** Active — tool is executing (progress events). */
  TOOL_RUNNING = 'tool_running',
  /** Active — Anthropic API error, Claude is retrying mid-turn. */
  API_ERROR    = 'api_error',
  /** Terminal — JSONL stalled in WORKING, needs intervention. */
  API_TIMEOUT  = 'api_timeout',
  /** Parse fallback — last JSONL entry did not match any known pattern. Replaces the former RUNNING catchall. */
  UNKNOWN      = 'unknown',
}

/**
 * Minimal shape for ``getWorkerMode`` and the status helpers.
 * Avoids coupling to the full ``AgenticProcess`` class.
 */
export interface StatusBearingProcess {
  /** The one saved session status (`session-status.ts`). */
  status?: string;
  // Nullable: the wire sends `worker_status: null` for a process that has never
  // had a worker, and `AgenticProcess` declares it that way.
  workerStatus?: WorkerStatus | string | null;
  worker_status?: WorkerStatus | string | null;
  /** The CLI's own sentence behind a bare ERROR ("Not logged in · Please run /login"). */
  workerStatusDetail?: string | null;
  worker_status_detail?: string | null;
  /**
   * WHICH refused turn the detail came from — the transcript entry's own uuid.
   * The sentence cannot identify a turn: every signed-out turn writes the
   * identical one, so anything keyed on the text treats a new failure as a
   * re-read of the old one. Stable across re-reads, different per entry.
   */
  worker_status_detail_id?: string | null;
  session_id?: string | null;
  /** Tab visibility only — NOT the transport router (see ``pty_mode``). */
  visible?: boolean;
  /**
   * Transport intent and the routing key for ``WorkerMode`` /
   * ``ExecutionMode``: ``true`` = PTY worker, ``false`` = headless CLI. A hidden
   * live PTY carries ``pty_mode=true`` with ``visible=false``. When absent, the
   * classifiers fall back to ``visible`` (``visible=true ⟹ pty_mode=true``).
   */
  pty_mode?: boolean;
  ptyMode?: boolean;
}

/**
 * Which mode the worker is currently running in.
 *
 * Derived from the *transport* ``pty_mode`` (NOT tab ``visible``):
 * - ``pty_mode === true``  → ``Interactive`` (PTY worker, xterm in the dock)
 * - ``pty_mode === false`` → ``CLI`` (headless ``claude -p`` subprocess per turn)
 *
 * A hidden live PTY (``visible=false`` but ``pty_mode=true``) is Interactive.
 * ``session_id`` survives both directions — both modes write the same
 * ``~/.claude/projects/<encoded-cwd>/<sid>.jsonl``. Switching is two-way via the
 * ``switch-mode`` action.
 */
export enum WorkerMode {
  Interactive = 'interactive',
  CLI         = 'cli',
}

/** The two palettes a worker can be pinned to. */
export type TerminalTheme = 'light' | 'dark';

/**
 * The `switch-mode` request body, tagged on `mode` — mirrors
 * `flow_sdk/builtin/agentic_process/switch_mode_spec.py`, whose `extra="forbid"`
 * rejects a field the other arm owns. PTY dimensions are deliberately absent:
 * they seed the client's own `attachPty` and no handler has ever read them.
 */
export type SwitchModeBody =
  | { mode: WorkerMode.Interactive; theme?: TerminalTheme }
  | { mode: WorkerMode.CLI };

/** Explicitly delegate to the worker or funded endpoint, bypassing any saved device size. */
export const NATIVE_MODEL = 'na';

/**
 * Portable model **tier** (size) — set as `context.model` instead of a vendor
 * model name. The backend driver maps the tier to its own model family at launch
 * (for example, claude: sm→haiku, md→sonnet, lg→opus)
 * — see `flow_sdk/builtin/agentic_process/model_tiers.py`, the single source of
 * truth. A concrete model string (e.g. `'sonnet'`) may still be passed directly.
 *
 * Values are the wire form sent to the backend, so this enum must stay in lockstep
 * with the Python `ModelTier`.
 */
export enum WorkerModelTier {
  SM = 'sm',
  MD = 'md',
  LG = 'lg',
}

/**
 * Symbolic icon identifier for an AgenticProcess. The TS SDK can't import
 * React components, so this is the contract: process exposes a key, the UI
 * resolves it to a concrete React icon via a registry (see
 * ``ui/src/components/icons/process-icons.ts``).
 *
 * Two axes:
 * - **vendor**: which CLI worker (`claude`, `codex`, `copilot`, generic fallback)
 * - **state**: `fresh` (this process started a new session) vs `restored`
 *   (this process resumed a prior `session_id`)
 */
export type ProcessIconKey =
  | 'claude'
  | 'claude-restore'
  | 'codex'
  | 'codex-restore'
  | 'copilot'
  | 'copilot-restore'
  | 'opencode'
  | 'opencode-restore'
  | 'generic'
  | 'generic-restore';

/**
 * The icon TAG a process key names — `claude-restore` -> `brands.claude.restore`.
 *
 * The two axes the key encodes are exactly the two the tag grammar already has:
 * the vendor is the icon and `restore` is a role, one more segment. So this is a
 * spelling change, not a lookup, and it lives here beside the key rather than in
 * the UI because both halves are the SDK's own vocabulary.
 *
 * `generic` is ours rather than a vendor's, hence the `flowpad` pack.
 */
export function processIconTag(key: ProcessIconKey): string {
  const restored = key.endsWith('-restore');
  const vendor = restored ? key.slice(0, -'-restore'.length) : key;
  const pack = vendor === 'generic' ? 'flowpad' : 'brands';
  return `${pack}.${vendor}${restored ? '.restore' : ''}`;
}

/**
 * True when the process runs on the PTY transport. Keys on ``pty_mode`` (the
 * transport axis); falls back to ``visible`` when ``pty_mode`` isn't carried on
 * the payload (``visible=true ⟹ pty_mode=true``, so the fallback is safe — it can
 * only miss the hidden-live-PTY case, which then reads as non-PTY as before).
 */
function isPtyTransport(p: StatusBearingProcess): boolean {
  return (p.pty_mode ?? p.ptyMode ?? p.visible) === true;
}

/** Derive the worker mode from the process' transport intent (``pty_mode``). */
export function getWorkerMode(p: StatusBearingProcess): WorkerMode {
  return isPtyTransport(p) ? WorkerMode.Interactive : WorkerMode.CLI;
}

/**
 * Coarse "kind of running worker" classification used by the footer worker-list
 * chip. Unlike ``WorkerMode`` (which only splits PTY vs headless on ``visible``),
 * this folds in error/liveness and an out-of-app ``External`` bucket so the chip
 * can group + filter every worker on the machine by view mode.
 *
 * Derived, never stored. Mirrored on the backend by ``classify_execution_mode``
 * in ``flow_sdk/builtin/worker_status.py`` (contract-tested via
 * ``test_fixtures/status_sets.json`` → ``worker_execution_error``).
 */
export enum ExecutionMode {
  /** PTY worker (xterm in the dock). Standard view. */
  Interactive = 'interactive',
  /** Headless ``claude -p`` worker. Standard view. */
  Background = 'background',
  /** Worker in an error/dead state (a session error, or a dead PID). Advanced view. */
  Error = 'error',
  /** Worker running outside the app (OS-scanned). Advanced view; server-only. */
  External = 'external',
}

const STANDARD_EXECUTION_MODES: readonly ExecutionMode[] = [
  ExecutionMode.Interactive,
  ExecutionMode.Background,
];

const ADVANCED_EXECUTION_MODES: readonly ExecutionMode[] = [
  ...STANDARD_EXECUTION_MODES,
  ExecutionMode.Error,
  ExecutionMode.External,
];

/**
 * Execution modes a given view mode is allowed to surface. Standard hides the
 * error/external complexity entirely (so a Standard user never sees — or counts
 * — those workers); Advanced/Dev add them.
 */
export function supportedExecutionModes(isAdvanced: boolean): readonly ExecutionMode[] {
  return isAdvanced ? ADVANCED_EXECUTION_MODES : STANDARD_EXECUTION_MODES;
}

/**
 * UI Component payload from flow-ui instruction
 */
export interface UIComponentPayload {
  ui_id: string;
  uri?: string;
  page?: string;
  params: Record<string, unknown>;
  schema?: Record<string, unknown>;
  blocking: boolean;
  content?: string;
}

/**
 * Parsed UI URI components
 */
export interface ParsedUIUri {
  /** Entity VFS path (e.g., "compute_node-@local/.flow/system_skills/onboarding") */
  entityVfs: string;
  /** Page name (e.g., "index") */
  page?: string;
  /** Component name (e.g., "hello-flowpad") */
  component?: string;
}

/**
 * Parse a UI URI into its components.
 *
 * URI format: ui://<entity_vfs>?page=<page>&component=<component>
 *
 * @param uri - The URI to parse (e.g., "ui://compute_node-@local/.flow/system_skills/onboarding?page=index&component=hello-flowpad")
 * @returns Parsed URI components
 */
export function parseUIUri(uri: string): ParsedUIUri {
  // Strip ui:// prefix
  const withoutProtocol = uri.replace(/^ui:\/\//, '');
  const [entityPart, queryPart] = withoutProtocol.split('?');

  const params = new URLSearchParams(queryPart || '');
  return {
    entityVfs: entityPart,
    page: params.get('page') || undefined,
    component: params.get('component') || undefined,
  };
}

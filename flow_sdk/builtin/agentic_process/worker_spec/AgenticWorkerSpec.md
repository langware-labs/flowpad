---
id: 60d728c7-55f7-5cc0-8247-138c11713b4f
---

# AgenticWorkerSpec — adoption checklist for a new CLI agent worker

Used to decide whether a candidate CLI agent can replace Claude Code in our
AgenticProcess driver layer. Walk every checkbox. When done, the "Maps to"
field tells you how to implement the driver; the unchecked rows quantify the
integration cost.

**Legend:** [ ] Not yet checked · [x] Supported · [~] Partial · [-] Not supported · [N/A] Not applicable
**Effort tag:** S ≤ 1 day · M ≤ 1 week · L > 1 week

**Reference impls:** `cli_drivers/claude/` (richest surface: fork, plan mode, `report_event`,
  credential renewal), `cli_drivers/codex/`, `cli_drivers/copilot/`, `cli_drivers/opencode/`
  and `cli_drivers/deepagents/`. **Pick the template by shape, not by age:**
  - a vendor CLI with its own dot-dir and per-session files → `codex/` or `copilot/`;
  - a vendor with **no dot-dir**, a store-backed session and a FlowPad-written transcript →
    `opencode/` (it is the only one exercising `dot_dir=None`, `session_entity_type=None`,
    no `--add-dir`, and `JsonlTeeStreamWorker`);
  - a harness that is a **Python package, not a binary** (spawned as
    `python -m <runner>`, headless-only, hidden from the pickers) → `deepagents/`.
  Do **not** copy-paste `copilot/` for a vendor without `--add-dir`: instructions and skills
  are silently dropped — `tests/unit/test_cli_driver_contract.py` pins that trap for opencode.
**Protocol surface:** `flow_sdk/builtin/agentic_process/cli_drivers/cli_worker_base_driver.py`
  (`WorkerDriver`, `AgenticWorker`, `AgentOptions`), described end-to-end in
  [docs/interface/cli-drivers.md](../../../../docs/interface/cli-drivers.md)

Per-item evidence lists **Claude** and **Codex**; **Copilot**, **OpenCode** and
**Deep Agents** appear where they differ. Inline `file.py:NN` line numbers are indicative —
the symbol names are the durable citation.

## Sections
0. The `VENDORS` row and the driver package (start here)
1. CLI Invocation & Switches
2. Headless Mode + JSON Event Stream
3. Transcript on Disk (location + JSONL schema)
4. Status Determination from Transcript Tail
5. Session Lifecycle (id, resume, fork, cancel, restart)
6. Context Injection (workdir, env, add-dir, embedded sub-agents, permissions)
7. Agent Hooks (PreToolUse / PostToolUse / SessionStart / ...)
8. Token Usage & Cost
9. Semantic Tool Entries (Plan / TodoWrite / Task)
10. Driver Registration & Wiring (the registries a worker name must appear in)
11. Authentication & Installation (discovery, login probe, device login, API keys)
12. Directories, Structures & Folder Formats (vendor dirs, process assets, skills)
13. Interactive PTY & UI Surfacing (composer gate, icon/logo pair, chips)

---

## 0. The `VENDORS` row and the driver package

Everything below hangs off ONE table row and ONE package. Do these first; most of §10's
"registries" are now derived from them.

### The `Vendor` row
- **Where:** `VENDORS` in `flow_sdk/flowpad_types/vendors.py` — stdlib-only on purpose
  (`assets/placement.py` and `transcript_analyzer` import it and may not import `builtin`).
- **Fields:** `key` (driver short-id = package dir = what an `agent.json` writes),
  `worker_type` (the persisted `AgenticProcess.worker_type`), `label`, `account_noun`,
  `aliases`, `harness` (`assets.placement.HarnessType` value), `capability_kind`
  (`harness.<key>.cli`), `dot_dir` (`None` when the vendor has no home dot-dir),
  `session_entity_type` (`None` when sessions live in a store, not per-session files),
  `model_prefixes` (empty = priced by the claude table), and four declared FACTS that
  generic machinery asks instead of branching on a key:
  - `hidden` — never offered by a picker (`no_worker_message`,
    `flow llm`); still spawnable by `worker_type`. The TS picker lists
    (`LAUNCHABLE_WORKERS`, `HARNESS_CAPABILITY_KINDS`, `VALID_OPENER_IDS`) are hand-written —
    a hidden vendor is simply never added to them.
  - `bootstrap` — the worker of last resort for a BUILTIN process (a capability install, a
    wizard step): used only when the user's selected harness is not installed
    (`core/capabilities/registry.py::resolve_builtin_worker_type`). It is what lets a box with
    nothing but an LLM endpoint run the process that installs a real harness.
  - `interactive` — has a TUI a terminal tab can host. `False` = headless-only:
    `interactive_launch_command` raises, the desktop launch-commands list skips it, and opening
    a terminal on such a process answers a clear error instead of spawning.
  - `python_module` + `python_requires` — the harness is `python -m <module>`, not a binary on
    PATH. Selects `PythonModuleCapabilityRunner`: installed ⇔ every DISTRIBUTION in
    `python_requires` is present in this interpreter's environment (read from package metadata,
    never by importing); executable = `sys.executable`.
  - `transcript_stems` — filename stems of FlowPad-written transcripts, for a vendor with
    no dot-dir to sniff (`vendor_for_path`).
- **What the row buys you (no further edit):** `get_driver` / `factory` dispatch, alias
  resolution (`vendor_for`), the `CliCapabilityRunner` registration loop
  (`core/capabilities/registry.py::_build_default_registry`), placement
  (`assets/placement.py::coerce_harness`), the transcript-path sniff
  (`transcript_streamer/registry.py` → `vendor_for_path`), pricing dispatch.
- **Still hand-written, each guarded by a test:** the two `WorkerType` enums (§10),
  `CapabilityKind.<VENDOR>_CLI` + its `CapabilitySpec` (§11), `TranscriptFormat` + parser
  (§10), the `ApiAuthSpec` row in `api_auth._SPECS` (§11).
- [ ] Row added · [ ] Guard tests updated (`tests/unit/test_vendors_table.py`)

### The driver package — the registration handshake
- **Where:** `flow_sdk/builtin/agentic_process/cli_drivers/<key>/` (`Vendor.package`).
- **Two module-level aliases ARE the registration.** `get_driver` imports
  `<package>.driver` and instantiates its **`DRIVER`**; `factory` imports `<package>.cli` and
  calls **`AGENT_OPTIONS`**`.from_json(...)` (`_vendor_module` in
  `cli_worker_base_driver.py`). Omit either and the vendor raises `AttributeError` on first
  use. There is no registry dict and no alias map to edit.
- **Files a vendor ships:** `driver.py` (`DRIVER`), `cli.py` (`AGENT_OPTIONS`; class knobs
  `MODEL_TIERS`, `EXECUTABLE`, `PROMPT_CHANNEL`, `SYSTEM_PROMPT_FILE_FLAG`, and the
  serialization trio `SERIALIZED_FIELDS` / `WORKER_TYPE` / `_COERCE`), `stream_worker.py`,
  `event_to_flowdata.py`, `session_history.py`, `asset_inventory.py`; `status.py` when the
  tail classifier is not claude-shaped; vendor extras (`opencode/config_gen.py`,
  `opencode/hook_plugin.py`, `claude/credential.py`, `deepagents/runner.py`).
- [ ] `DRIVER` exported · [ ] `AGENT_OPTIONS` exported

### `WorkerDriver` is a Protocol, not a base class
- Structural typing on purpose: two contract tests assert the **absence** of an attribute
  (`report_event`, `preassign_interactive_session_id`), which a shared base would defeat
  (`cli_drivers/headless_turn.py` docstring).
- **Class attributes:** `name`, `supports_process_hooks`, `process_hooks_use_assets`,
  `supports_process_mcp`, `preassign_interactive_session_id` (optional — omit if the vendor
  mints its own id), `pty_interrupt_sequence`, `pty_submits_on_paste`,
  `pty_composer_ready_pattern`, `pins_resume_cwd`, `device_login_spec`.
- **Method groups:** CLI shape (`cli_options`, `restart_snapshot`); process hooks
  (`hook_capabilities`, `process_hook_snapshot`, `prepare_process_hooks`,
  `normalize_process_hook_data`, `render_hook_response`); instructions + MCP
  (`prepare_instruction_assets`, `prepare_process_mcp`, `AgentOptions.apply_process_mcp`);
  per turn (`headless_prompt`, `stream_worker`, optional `report_event`); auth
  (`auth_probe`); naming/store (`naming_adapter`, `session_store_env`); discovery
  (`transcript_descriptor`, optional `transcript_is_final`, `transcript_path`,
  `available_assets`, `asset_search_roots`, `skills_root`, `tail_status`,
  `has_resumable_session`, `supports_plan_mode`); history/prompt/probe (`load_history`,
  `compose_prompt`, `external_session_dirs`).

### Shared building blocks — reuse, don't re-derive
- **`JsonlTeeStreamWorker`** (`cli_drivers/jsonl_tee_worker.py`) — the stream worker for any
  vendor whose stdout is JSONL. Subclass and set ClassVars `vendor`, `session_key`,
  `session_id_parents`, `terminal_types`, `prompt_on_stdin`, `converter_cls`, `gate_cls`;
  hooks `_build_spawn`, `_end_frame`, `_pre_spawn_events`, `cancel_grace_seconds`. It owns
  spawn, tee-to-transcript, cancel (process-tree kill) and the terminal frame.
- **`TranscriptDurabilityGate`** (`transcript_durability_gate.py`) — override
  `is_terminal_candidate` + `is_continuation`. It locks on an event whose `type` is the
  literal **`"result"`**: a vendor that controls its own event names should spell its
  terminal event that way.
- **`run_headless_turn`** (`headless_turn.py`) — the driver-agnostic tail of every
  `headless_prompt`. **`tail_status(path, classify)`** (`transcript_tail_status.py`) — pass a
  vendor `Classifier`. **`transcript_path_for_process(vendor_key, process_id)`**
  (`session_paths.py`) — the process-local tee path; there are no per-vendor helpers.

### Declaring a capability unsupported
A vendor that lacks a capability DECLARES it; it never pretends and never silently no-ops:
`supports_process_hooks = False` (and `prepare_process_hooks` raises `NotImplementedError`
for a non-empty event list — `tests/unit/test_hook_capability_matrix.py` expects exactly
that), `supports_plan_mode() → False`, `has_resumable_session() → False`, no
`fork_session_id` field on the options class, `device_login_spec = None`,
`Vendor.interactive = False`. An unsupported permission mode fails the spawn with a
`WorkerSpawnError` naming the mode.

### Tests a new driver must join
| Test | What to add |
|---|---|
| `tests/unit/test_vendors_table.py` | the key in the exact-set guard; path rows for `vendor_for_path` |
| `tests/unit/test_cross_vendor_session_resolver.py` | the key in the exact-set + fan-out guards |
| `tests/unit/test_hook_capability_matrix.py` | `HARNESSES` / `WORKER_TYPE`; `EXPECTED_PROCESS` only if hooks are supported |
| `tests/unit/test_cli_driver_contract.py` | `compose_prompt` row; resumable / plan / fork / `report_event` traits |
| `tests/unit/test_headless_turn_runner.py`, `test_cli_process_tree_cleanup.py`, `test_preassign_session_id_gate.py`, `test_worker_asset_discovery.py`, `test_api_auth_binding.py`, `test_capabilities*.py` | one row each |
| `tests/unit/test_<key>_cli_stream_worker.py` (new) | clone `test_opencode_cli_stream_worker.py`; `tests/utils/fake_cli.patch_build_spawn` runs a turn with no LLM |
| `tests/long_tests/conftest.py` | `_WORKER_PARAMS` + `_DRIVER_TO_ENUM` (real-LLM matrix, `DEEP_TESTING=1`) |
| vitest | `FLOWPAD_DEFAULT_WORKER=<key>` on the BACKEND process + `npm run test:vitest:long` |

---

## 1. CLI Invocation & Switches

### Executable name / argv head
- **Need:** Resolve the vendor binary on PATH and put it at argv[0].
- **Claude:** `shutil.which("claude")` → argv head `claude` (claude/cli.py:197-205)
- **Codex:** argv head `codex` / `codex exec` (codex/cli.py:105, 118)
- **Required:** Yes
- **Vendor must expose:** A discoverable executable name resolvable via `shutil.which`.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### `--session-id <uuid>` (pre-assigned session id)
- **Need:** Reserve a session id before launch so transcript discovery doesn't wait for `system:init`.
- **Claude:** `--session-id <uuid>` (claude/cli.py:125, 229); `preassign_interactive_session_id` on driver (cli_worker_base_driver.py:344)
- **Codex:** not supported (relies on `session_id` only via `resume`)
- **Required:** Yes
- **Vendor must expose:** A way to assign a UUID before launch (CLI flag or stdin handshake).
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### `--resume <id>` (single-flag resume)
- **Need:** Reattach to an existing session by id.
- **Claude:** `--resume <id>` (claude/cli.py:123, 227)
- **Codex:** `resume <id>` subcommand (codex/cli.py:114-115, 131-132)
- **Required:** Yes
- **Vendor must expose:** A flag or subcommand that resumes a prior session by id.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### `--resume <src> --fork-session --session-id <new>` (fork triple)
- **Need:** Branch a new session from an existing one with a new pre-assigned id.
- **Claude:** `--resume <src> --fork-session --session-id <new>` (claude/cli.py:118-121, 224-225) — the vendor documents `--fork-session` with `--resume`/`--continue` and `--session-id` only as "a valid UUID"; the triple is our own proven combination, so re-prove it on a CLI upgrade; `AgenticContext.fork_session` (cli_worker_base_driver.py:103)
- **Codex:** not supported
- **Required:** Claude-only
- **Vendor must expose:** A fork primitive that takes a source session + a new session id.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** L

### `--model <name>`
- **Need:** Per-process model override.
- **Claude:** `--model <name>` (claude/cli.py:128, 232)
- **Codex:** `-m <model>` (codex/cli.py:110-111, 127-128)
- **Required:** Yes
- **Vendor must expose:** A flag that selects a model by name.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### `--effort <level>`
- **Need:** Forward the caller's optional `cli_config.effort` across both transports. When omitted, preserve the vendor default unless the selected provider requires a compatibility fallback.
- **Claude and Copilot:** `--effort <level>`
- **Codex:** `-c model_reasoning_effort=<level>`
- **Required:** Only on workers supporting reasoning effort.
- **Vendor must expose:** A per-invocation reasoning-effort knob (flag or config override).
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### `--permission-mode` / dangerous-bypass flag
- **Need:** Choose between a gated mode and full bypass.
- **Claude:** `--permission-mode {plan,default,acceptEdits,auto,dontAsk}` or `--dangerously-skip-permissions` (claude/cli.py `_emit_flags`). `auto` is a classifier mode; `dontAsk` denies instead of prompting.
- **Codex:** `--dangerously-bypass-approvals-and-sandbox` only (codex/cli.py:107, 119-120)
- **Required:** Yes
- **Vendor must expose:** At minimum a non-interactive bypass flag; plan/edit gating optional.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### `--add-dir <path>` (repeatable, must precede `--`)
- **Need:** Mount extra dirs so skills/agents and generated process instruction assets are discovered in print-mode runs. What a vendor DISCOVERS from a mounted dir is per artifact type and must be tested, not assumed: Claude's own pages disagree (the skills page says a mounted dir's `.claude/skills` loads; the CLI reference says most `.claude/` configuration is not discovered there, and its `CLAUDE.md` is not read by default).
- **Claude:** `--add-dir <path>` repeated, emitted BEFORE the `--` instruction (claude/cli.py:133-134, 241-245); `AgenticContext.add_dirs` (cli_worker_base_driver.py:119)
- **Codex:** `--add-dir <path>` repeated (codex/cli.py:112-113, 129-130)
- **Required:** Yes
- **Vendor must expose:** A repeatable directory-mount flag parsed as a flag (not positional).
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### Embedded sub-agents and process instructions
- **Need:** Deliver per-process instructions and embedded sub-agent persona/body text without mutating the user prompt.
- **Flowpad mechanism:** `ProcessAssets` composes instructions under `<record_dir>/execution/assets/`; `WorkerDriver.prepare_instruction_assets()` writes the canonical `CLAUDE.md` prompt plus its own discovery file (`AGENTS.md` for Codex/OpenCode, `.github/instructions/flowpad.instructions.md` for Copilot). Files are written only for nonempty text; `resolved_add_dirs` includes the mount whenever process assets are active.
- **Claude:** receives `--append-system-prompt-file <assets>/CLAUDE.md`; legacy `--agents <json>` can still be emitted for existing `cli_config.agents_json`.
- **Codex:** receives `-c developer_instructions=<generated text>`; embedded sub-agent names may be surfaced as `skill_names` for command visibility.
- **Copilot:** receives `COPILOT_CUSTOM_INSTRUCTIONS_DIRS=<assets>`; the generated `.github/instructions/flowpad.instructions.md` is the custom instruction source.
- **Required:** Yes
- **Vendor must expose:** one reliable per-turn instruction sink (file flag, config override, or custom-instruction directory) plus a way to mount the generated assets dir when directory discovery is required.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** L

### `--debug`, `--verbose`, `--chrome`, `--worktree` (operational flags)
- **Need:** Optional operator toggles for the PTY surface. `--worktree` is not a debug toggle: it moves the session into a git worktree, so the working directory and the transcript location change with it.
- **Claude:** `--debug` / `--verbose` / `--chrome` / `--worktree` (claude/cli.py:105-112, 212-219); `--verbose` auto-on when `output_format == "stream-json"` (claude/cli.py:78)
- **Codex:** not supported
- **Required:** Optional
- **Vendor must expose:** Nothing required; any operator-debug flags are nice-to-have.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### `-p` (print mode trigger)
- **Need:** Headless one-shot mode where the CLI prints and exits.
- **Claude:** `-p` (claude/cli.py:136-137, 238-239)
- **Codex:** `codex exec` subcommand is itself the non-interactive shape (codex/cli.py:118)
- **Required:** Yes
- **Vendor must expose:** A non-interactive / print-once mode (flag or dedicated subcommand).
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** L

### `--output-format {text,json,stream-json}`
- **Need:** Stream structured events to stdout for the parser.
- **Claude:** `--output-format {text,json,stream-json}` (claude/cli.py:113-114, 220-221)
- **Codex:** `--json` (codex/cli.py:123)
- **Required:** Yes
- **Vendor must expose:** A JSONL/stream-JSON output mode.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** L

### `--` separator before instruction
- **Need:** Pass the user prompt as a positional after a hard separator so flags after it aren't reparsed.
- **Claude:** `-- <instruction>` (claude/cli.py:247-248); POSIX shell-string builder appends `-- $'...'` (cli_worker_base_driver.py:250)
- **Codex:** prompt sent via stdin (`-` positional) (codex/cli.py:133-134)
- **Required:** Yes
- **Vendor must expose:** Either a `--`-terminated positional prompt OR a stdin prompt channel.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### env-var emission: shell command (PTY) vs argv+env tuple (`to_spawn_args`)
- **Need:** Inject env vars (including auto-injected `CLAUDE_PROJECT_DIR`, `FLOWPAD_EXECUTION_SCOPE`) on both the PTY shell-string path and the direct-spawn path.
- **Claude:** `to_shell_string` emits `cd … && K=v … claude …` (cli_worker_base_driver.py:235-251); `to_spawn_args` returns `(argv, env_dict)` (claude/cli.py:187, 250); `CLAUDE_PROJECT_DIR` auto-set from `workdir` (claude/cli.py:86-87)
- **Codex:** `to_spawn_args` returns `(argv, env_dict)` (codex/cli.py:91, 116, 135); inherits base `_build_posix` for shell-string form
- **Required:** Yes
- **Vendor must expose:** Both a shell-string serialization (for PTY injection) and an argv+env tuple (for direct subprocess spawn).
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

---

## 2. Headless Mode + JSON Event Stream

### Headless invocation mode
- **Need:** Spawn the vendor CLI in a non-PTY, prompt-in / JSON-out mode that iterates tools to `end_turn` without per-turn user input
- **Claude:** `claude -p --output-format stream-json --verbose` (claude/stream_worker.py:196-202)
- **Codex:** `codex exec --json --skip-git-repo-check --dangerously-bypass-approvals-and-sandbox --ephemeral` (codex/stream_worker.py:2-4)
- **Required:** Yes
- **Vendor must expose:** A non-interactive subprocess mode emitting structured events to stdout until turn completion
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** L

### Newline-delimited JSON on stdout
- **Need:** One JSON event per stdout line so the worker can stream-parse without buffering
- **Claude:** `async for line in self._proc.stdout: ... convert_line(decoded)` (claude/stream_worker.py:105-108)
- **Codex:** `async for raw_line in self._proc.stdout: ... convert_line(decoded)` (codex/stream_worker.py:133-145)
- **Required:** Yes
- **Vendor must expose:** stdout = sequence of single-line JSON objects, UTF-8
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** L

### Event envelope fields
- **Need:** Stable per-event identity for ProcessEntry wrapping (id, session, timestamp, parent, sidechain flag)
- **Claude:** the converter reads `uuid` / `sessionId` / `timestamp` / `parentUuid` / `isSidechain` (claude/event_to_flowdata.py) — the TRANSCRIPT line's keys. The vendor documents the stdout stream envelope as `uuid` / `session_id` / `parent_tool_use_id`, with sub-agent output attributed by `parent_tool_use_id`; confirm against a captured stream before relying on either set.
- **Codex:** `thread_id` only — no per-event uuid/parent/sidechain envelope
- **Required:** Yes
- **Vendor must expose:** Per-event `id`, `session_id`, `timestamp` fields on the JSON envelope
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### `system:init` event with `session_id`
- **Need:** Capture session_id at turn start, before any transcript file exists on disk
- **Claude:** `system` event, `subtype="init"`, carries `session_id` (claude/stream_worker.py:110-113, 278-290)
- **Codex:** `thread.started` event carries `thread_id` (codex/stream_worker.py:141-144, 278-288)
- **Required:** Yes
- **Vendor must expose:** A session/thread identifier emitted before any model output. It is not guaranteed to be the FIRST line — other events (plugin install, hooks) can precede it — so match it by type.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### `assistant` event with `message.content[]` blocks
- **Need:** Stream assistant text, thinking, and tool_use blocks as discrete events the converter can map to CHAT / REASONING / TOOL_CALL FlowData
- **Claude:** `type="assistant"`, blocks `text` / `thinking` / `tool_use` (claude/event_to_flowdata.py:141-208)
- **Codex:** parallel via codex-specific events (different envelope; mapped in `codex/event_to_flowdata.py`)
- **Required:** Yes
- **Vendor must expose:** Assistant events carrying typed content blocks for text, reasoning, and tool calls (with `name`, `id`, `input`)
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** L

### `user` event with `tool_result` blocks
- **Need:** Surface tool outputs back into the FlowData stream so consumers can render TOOL_RESULT entries
- **Claude:** `type="user"`, blocks `tool_result` keyed by `tool_use_id` with `content` + `is_error` (claude/event_to_flowdata.py:211-238)
- **Codex:** parallel via codex tool-result events
- **Required:** Yes
- **Vendor must expose:** Events that pair each tool result with the originating tool-use id
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** L

### API retry event (`system` / `api_retry`)
- **Need:** Signal in-stream that the vendor is retrying an upstream API error so the stream loop can keep waiting
- **Claude:** every `system` event is surfaced as a STATUS frame named by its `subtype` (claude/event_to_flowdata.py). The stream's retry event is `api_retry` (`attempt`, `max_retries`, `retry_delay_ms`, `error_status`, an error category); `api_error` is the TRANSCRIPT subtype the status logic reads (§3, §4).
- **Codex:** not supported
- **Required:** Optional
- **Vendor must expose:** Mid-stream system event distinguishable by subtype, non-terminal
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### `rate_limit_event`
- **Need:** Surface rate-limit backoff to the UI as a status frame
- **Claude:** `type="rate_limit_event"` → STATUS subtype `rate-limit` (claude/event_to_flowdata.py:77-78)
- **Codex:** not supported
- **Required:** Optional
- **Vendor must expose:** Distinguishable rate-limit event type in the JSON stream
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### `result` terminal event
- **Need:** Terminal event carrying turn outcome, cost, usage, and duration so the worker can emit a RESULT + `<flow-end>` frame
- **Claude:** `type="result"` carries `subtype`, `total_cost_usd`, `usage`, `duration_ms` (claude/event_to_flowdata.py). `subtype` is `success` or an error (`error_max_turns`, `error_during_execution`, `error_max_budget_usd`, …); the result also lists `permission_denials`. A later `result` can follow the first when background work starts another turn, so find it by `type`, never as the last line.
- **Codex:** `turn.completed` terminal event (codex/stream_worker.py:173-174)
- **Required:** Yes
- **Vendor must expose:** A terminal event per turn, found by type, with cost/usage/duration payload
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### Prompt input channel
- **Need:** Deliver the user prompt to the subprocess
- **Claude:** `--` positional arg via `ClaudeAgentOptions.to_spawn_args(instruction=prompt)`; stdin is DEVNULL (claude/stream_worker.py:90, 203)
- **Codex:** stdin pipe: `self._proc.stdin.write(prompt.encode("utf-8"))` then close (codex/stream_worker.py:109, 121-125)
- **Required:** Yes
- **Vendor must expose:** A documented prompt-injection channel (arg or stdin)
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Subprocess `cwd` + env passthrough
- **Need:** Spawn the CLI in the process's workdir with `os.environ` overlay and caller-supplied env_vars winning last
- **Claude:** `cwd=context.workdir`, env stripped of `CLAUDECODE*` then overlaid (claude/stream_worker.py:88, 208-210)
- **Codex:** `cwd=context.workdir`, `env = dict(os.environ); env.update(env_from_opts)` (codex/stream_worker.py:107, 215-217)
- **Required:** Yes
- **Vendor must expose:** Honour subprocess `cwd` and inherited env (no hardcoded global config dir)
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Multi-step continuation until `end_turn`
- **Need:** Worker iterates tool_use → tool_result → next assistant message in a single subprocess invocation until the model signals end of turn — no single-tool-per-turn cap
- **Claude:** `-p` mode "keeps Claude iterating until ``end_turn``, which is required for multi-step prompts (the legacy PTY path forces single-tool turns)" (claude/driver.py:114-117)
- **Codex:** `codex exec --json` runs to `turn.completed` (codex/stream_worker.py:173)
- **Required:** Yes
- **Vendor must expose:** Headless mode that drives the full tool loop server-side until terminal `result`. The process may outlive that result: Claude's `-p` can wait (up to 10 minutes) for background work before it exits.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** L

---

## 3. Transcript on Disk

### Discoverable transcript location keyed by session_id
- **Need:** AgenticProcess must resolve a stable on-disk JSONL path from `session_id` alone.
- **Claude:** `~/.claude/projects/<encoded-cwd>/<session-id>.jsonl` (claude/driver.py:112; fs_store/indexer/functions/claude_sessions.py)
- **Codex:** `<process_dir>/codex_transcript.jsonl` (process-local) or `~/.codex/sessions/.../rollout-*.jsonl` (codex/driver.py:220-250)
- **Required:** Yes
- **Vendor must expose:** deterministic path from `session_id` (+ optional cwd)
- **Caveats (Claude):** the vendor calls the transcript format unstable between versions — the parser tolerates unknown lines for that reason; transcripts are swept after `cleanupPeriodDays` (30 by default); the file moves with the working directory (a `cd`, a worktree); `CLAUDE_CONFIG_DIR` relocates the root.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### TranscriptDescriptor return shape (path + format + source + session_id)
- **Need:** Driver returns a typed descriptor so the analyzer picks the right parser.
- **Claude:** `TranscriptDescriptor(path, format=CLAUDE_JSONL, source=WORKER_SESSION, session_id)` (claude/driver.py:299-304; transcript_analyzer/formats.py:26-41)
- **Codex:** `format=CODEX_STREAM` (process-local) or `CODEX_ROLLOUT` (worker session) (codex/driver.py:225-250)
- **Required:** Yes
- **Vendor must expose:** `transcript_descriptor(process) -> TranscriptDescriptor | None`
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### JSONL line discriminator field `type`
- **Need:** Parser dispatches per line on a single string discriminator.
- **Claude:** `type` ∈ `{assistant, user, system, progress, summary, attachment, file-history-snapshot, queue-operation, custom-title, ai-title, pr-link, permission-mode, last-prompt}` (transcript_analyzer/parsers/claude.py:56-66, 97, 112-150)
- **Codex:** `type` ∈ `{thread.started, turn.started, turn.completed, item.started, item.completed, session_meta, response_item, event_msg, turn_context, compacted, token_count, task_started, task_complete}` (transcript_analyzer/parsers/codex.py:71-85)
- **Required:** Yes
- **Vendor must expose:** flat `type` string on every line
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Per-line `uuid` with type-keyed fallback
- **Need:** Every entry must resolve to a stable id for dedup / cross-line linking.
- **Claude:** `uuid`; falls back to `messageId` (file-history-snapshot), `leafUuid` (summary), `sessionId` (queue-operation/custom-title/pr-link); else `"<sid>:<line_index>"` (transcript_analyzer/parsers/claude.py:46-79, 104)
- **Codex:** `item.id` / `payload.id`; else `"<thread>:<line_index>"` (transcript_analyzer/parsers/codex.py:197-212)
- **Required:** Yes
- **Vendor must expose:** stable per-line id (any field; parser registers fallback)
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Per-line `sessionId` carried on every line
- **Need:** Parser is line-stateless for Claude; line carries its own session binding.
- **Claude:** `sessionId` per line (transcript_analyzer/parsers/claude.py:1-6, 99-106)
- **Codex:** stateful — `thread_id` from `thread.started` or `session_meta.payload.id` backfills subsequent lines (transcript_analyzer/parsers/codex.py:138-146)
- **Required:** Optional
- **Vendor must expose:** session id on first line at minimum
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Per-line ISO 8601 `timestamp`
- **Need:** Time-ordered rendering and duration math across entries.
- **Claude:** `timestamp` (transcript_analyzer/parsers/claude.py:106)
- **Codex:** `timestamp` on each line (transcript_analyzer/parsers/codex.py:159)
- **Required:** Yes
- **Vendor must expose:** ISO 8601 timestamp on every line
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### `parentUuid` threading
- **Need:** Reconstruct conversation tree (assistant → tool_result chains, sub-agents).
- **Claude:** `parentUuid` (transcript_analyzer/parsers/claude.py:108)
- **Codex:** not supported (parent_id always None) (transcript_analyzer/parsers/codex.py:162)
- **Required:** Optional
- **Vendor must expose:** parent line id, or empty
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### `isSidechain` sub-agent marker
- **Need:** Distinguish parent-thread lines from sub-agent lines (spawned by the `Agent` tool, formerly `Task`).
- **Claude:** `isSidechain` bool (transcript_analyzer/parsers/claude.py:109)
- **Codex:** not supported
- **Required:** Claude-only
- **Vendor must expose:** sidechain bool when vendor supports sub-agent dispatch
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### assistant entry shape: `message.content[]` with text / thinking / tool_use blocks
- **Need:** Render assistant turns and route tool calls to semantic entries.
- **Claude:** `message.content[]` block types `text`, `thinking`, `tool_use{id,name,input}` (transcript_analyzer/parsers/claude.py:155-185, 164-175)
- **Codex:** `response_item.payload.content[]` blocks with `output_text`; `function_call`/`custom_tool_call` lines for tool use (transcript_analyzer/parsers/codex.py:466-509, 628-639)
- **Required:** Yes
- **Vendor must expose:** assistant content blocks + tool-call records
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** L

### assistant `message.usage` token-accounting dict
- **Need:** Per-turn cost/usage attribution disaggregated by cache tier.
- **Claude:** `message.usage` with `input_tokens`, `output_tokens`, `cache_read_input_tokens`, `cache_creation.ephemeral_{5m,1h}_input_tokens`, `server_tool_use.{web_search,web_fetch}_requests` (transcript_analyzer/parsers/claude.py:191-279)
- **Codex:** `event_msg.token_count.info.{last_token_usage,total_token_usage}` with `input_tokens`, `output_tokens`, `cached_input_tokens`, `reasoning_output_tokens` (transcript_analyzer/parsers/codex.py:332-395)
- **Required:** Yes
- **Vendor must expose:** token counts per turn (input, output, cache read/write)
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### assistant `message.model` (drives pricing dispatch)
- **Need:** Cost math picks the right `pricing.ItemPrice` rule.
- **Claude:** `message.model` per assistant line (transcript_analyzer/parsers/claude.py:159)
- **Codex:** carried on `turn_context.payload.model`, cached and propagated onto subsequent assistant/usage lines (transcript_analyzer/parsers/codex.py:149-153)
- **Required:** Yes
- **Vendor must expose:** model id reachable on every assistant/usage line
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### assistant `message.id` dedup key
- **Need:** Streaming snapshot + final snapshot share an id; dedup prevents 1.78×-2.95× cost inflation.
- **Claude:** `message.id` (transcript_analyzer/parsers/claude.py:86-94, 210-215)
- **Codex:** not supported (no observed double-billing path)
- **Required:** Yes (if vendor writes streaming snapshots)
- **Vendor must expose:** stable message id reused across snapshot rewrites
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### user entry `tool_result` blocks
- **Need:** Pair tool outputs back to their `tool_use_id`, surface errors/exit codes/durations.
- **Claude:** `message.content[]` block with `{tool_use_id, content, is_error}`; sibling `toolUseResult.{filePath, durationMs, totalDuration, exitCode}` (transcript_analyzer/parsers/claude.py:402-432)
- **Codex:** `response_item.function_call_output` / `custom_tool_call_output` / `event_msg.{exec_command_end,mcp_tool_call_end,patch_apply_end}` keyed by `call_id` (transcript_analyzer/parsers/codex.py:480-525, 686-704)
- **Required:** Yes
- **Vendor must expose:** tool result payload keyed by the originating tool_use/call id
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** L

### system entry subtypes used by status logic
- **Need:** Status projection reads `init` / `api_error` subtypes from the tail.
- **Claude:** `type=system` with `subtype` ∈ {`init`, `api_error`, ...} (transcript_analyzer/parsers/claude.py:116-125)
- **Codex:** `event_msg.error` and `event_msg.{task_started,task_complete,turn_aborted,context_compacted,update_plan}` (transcript_analyzer/parsers/codex.py:668-685)
- **Required:** Yes
- **Vendor must expose:** terminal/error signal observable from JSONL tail
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### `last-prompt` queue-ack marker
- **Need:** Terminal signal that the queued prompt has been accepted by the worker.
- **Claude:** `type=last-prompt` (transcript_analyzer/parsers/claude.py:56-66)
- **Codex:** not supported (uses `event_msg.task_started`/`task_complete` instead) (transcript_analyzer/parsers/codex.py:668-679)
- **Required:** Claude-only
- **Vendor must expose:** any "turn started" sentinel line
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Append-only JSONL, tail-readable while live
- **Need:** `tail_status` reads the last 4 KB to derive `WorkerStatus` while the session is still being written.
- **Claude:** `_tail_status(jsonl_path)` reads tail bytes; `from_jsonl` reads head + tail without locking (claude/driver.py:311-313; fs_store/indexer/functions/claude_sessions.py)
- **Codex:** `codex_tail_status(transcript_path)` (codex/driver.py:257-258)
- **Required:** Yes
- **Vendor must expose:** append-only writes, no rewriting prior lines, no exclusive lock
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** L

### Unknown line types tolerated (MetaEntry / UnknownEntry)
- **Need:** Forward-compat — new vendor line types must not crash the parser.
- **Claude:** `_META_TYPES` → `MetaEntry`; everything else → `UnknownEntry` (transcript_analyzer/parsers/claude.py:56-66, 149-151)
- **Codex:** unknown `response_item.type` → `MetaEntry(meta_kind="response_item:<type>")`; unknown line type → `UnknownEntry` (transcript_analyzer/parsers/codex.py:597-602, 751, 790)
- **Required:** Yes
- **Vendor must expose:** stable shape only on documented fields; parser tolerates the rest
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Ephemeral mode opt-in (no vendor-side session proliferation)
- **Need:** Test invariant: `external_session_dirs()` must not grow when running headless.
- **Claude:** test asserts no new `flow-records-agentic` dirs accumulate in `~/.claude/projects/` (claude/driver.py:403-414). The vendor flag is `--no-session-persistence` (print mode only); FlowPad does not pass it, because resume needs the transcript.
- **Codex:** `--ephemeral` flag on `codex exec`; toggled off only when `process.visible` (codex/cli.py:50-122; codex/driver.py:87-90, 316-326)
- **Required:** Optional
- **Vendor must expose:** flag to suppress vendor-managed persistent session storage
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

---

## 4. Status Determination from Transcript Tail

### WorkerStatus enum coverage
- **Need:** Vendor state must collapse into the canonical WorkerStatus values consumed by AgenticProcess and UI projections.
- **Claude:** `WorkerStatus` enum (transcript_analyzer/worker_status.py)
- **Codex:** `_classify_codex_entry` mapping (codex/status.py:130-198)
- **Required:** Yes
- **Vendor must expose:** `tail_status(path: Path) -> WorkerStatus`
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### mtime-based INACTIVE rule
- **Need:** Stale transcript (>5 min since mtime, no terminal signal) must collapse to INACTIVE so dead workers don't show RUNNING forever.
- **Claude:** `ACTIVE_SECONDS = 300` + `is_active` check (transcript_analyzer/worker_status.py)
- **Codex:** `ACTIVE_SECONDS = 300` + `is_active` (codex/status.py:31, 85, 116-126)
- **Required:** Yes
- **Vendor must expose:** Transcript file with reliable mtime on append
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### `last-prompt` marker → COMPLETE
- **Need:** Vendor idle/ack marker must promote to COMPLETE only after at least one assistant entry and no pending tool execution.
- **Claude:** `last_type == "last-prompt"` branch (transcript_analyzer/worker_status.py)
- **Codex:** not supported
- **Required:** Claude-only
- **Vendor must expose:** Optional terminal idle marker in JSONL
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### `stop_reason=end_turn` → COMPLETE
- **Need:** Clean turn termination must yield COMPLETE so callers exit their wait loop.
- **Claude:** `last_stop_reason == "end_turn"` (transcript_analyzer/worker_status.py)
- **Codex:** `turn.completed` / `task_complete` / `response_item.phase=="final_answer"` (codex/status.py:135-136, 160-161, 183-184)
- **Required:** Yes
- **Vendor must expose:** Per-turn terminal completion event
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### `stop_reason=stop_sequence` → ERROR
- **Need:** Abnormal stop / crash must surface as ERROR (terminal, non-resumable).
- **Claude:** `last_stop_reason == "stop_sequence"` (transcript_analyzer/worker_status.py)
- **Codex:** `error` / `turn.failed` / `item.failed` and `event_msg` payload containing "error" (codex/status.py:137-138, 164-165)
- **Required:** Yes
- **Vendor must expose:** Distinct abnormal-termination signal
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### `stop_reason=tool_use` (no tool_result yet) → TOOL_CALL
- **Need:** Distinguish "model dispatched a tool, runtime hasn't replied" from THINKING/TOOL_RUNNING.
- **Claude:** `last_type == "assistant" and last_stop_reason == "tool_use"` (transcript_analyzer/worker_status.py)
- **Codex:** `response_item` with `payload.type in _TOOL_CALL_ITEMS` (codex/status.py:186-187)
- **Required:** Yes
- **Vendor must expose:** Assistant-side tool dispatch event distinct from tool execution
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### `system, subtype=api_error` recent → API_ERROR
- **Need:** Mid-turn API errors (e.g. 529) must surface as API_ERROR — running, but degraded.
- **Claude:** `last_type == "system" and last_subtype == "api_error"` (transcript_analyzer/worker_status.py)
- **Codex:** not supported
- **Required:** Optional
- **Vendor must expose:** Distinct system/api-error envelope
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### `last_type=assistant` and no `stop_reason` → THINKING
- **Need:** Streaming assistant tokens (turn not yet stopped) must surface as THINKING.
- **Claude:** `last_type == "assistant" and last_stop_reason is None` (transcript_analyzer/worker_status.py)
- **Codex:** `response_item` message with assistant/developer role and non-final phase, plus `reasoning` (codex/status.py:182-185, 190-191)
- **Required:** Yes
- **Vendor must expose:** Streaming assistant entries before turn-end
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### `last_type=progress` → TOOL_RUNNING
- **Need:** Tool runtime "still running" heartbeats must surface as TOOL_RUNNING (distinct from TOOL_CALL).
- **Claude:** `last_type == "progress"` (transcript_analyzer/worker_status.py)
- **Codex:** `item.started` with `item.type == "command_execution"` and `event_msg` `*_begin` events (codex/status.py:148-149, 166-167)
- **Required:** Yes
- **Vendor must expose:** Tool-side progress / begin event
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### `last_type=user` and (now − user_ts) > 90s → API_TIMEOUT
- **Need:** Detect connection hang / model never started by timing-out a stuck WAITING state.
- **Claude:** `last_user_ts` + `> 90` branch (transcript_analyzer/worker_status.py)
- **Codex:** not supported
- **Required:** Optional
- **Vendor must expose:** ISO timestamp on user entries
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### `_has_pending_tool_use` forward walk
- **Need:** Decide whether a `last-prompt` / idle marker is premature by checking for unclosed `tool_use` (no following `tool_result` / `end_turn` / `file-history-snapshot`).
- **Claude:** `_has_pending_tool_use` (transcript_analyzer/worker_status.py), invoked from the `last-prompt` branch
- **Codex:** not supported
- **Required:** Claude-only
- **Vendor must expose:** Pairable open/close envelopes for tool dispatch
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### `_last_user_is_tool_result` discrimination
- **Need:** Distinguish "user just typed" (WAITING) from "tool runtime returned a tool_result" (safe to settle).
- **Claude:** `_last_user_is_tool_result` (transcript_analyzer/worker_status.py)
- **Codex:** `response_item` `payload.type in _TOOL_OUTPUT_ITEMS` (codex/status.py:188-189)
- **Required:** Yes
- **Vendor must expose:** Tool-result envelope distinguishable from user prompt
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### Interrupted-by-user detection
- **Need:** User Escape / Ctrl-C must yield INTERRUPTED (terminal, separate from ERROR).
- **Claude:** `last_type == "user" and "interrupted" in _last_user_text(chunk).lower()` (transcript_analyzer/worker_status.py)
- **Codex:** `turn.aborted` / `interrupt` / `event_msg` `turn_aborted` (codex/status.py:139-140, 67-69, 162-163)
- **Required:** Yes
- **Vendor must expose:** Explicit user-abort signal in transcript
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### INITIALIZING fallback
- **Need:** Worker spun up but transcript missing or unparseable must be INITIALIZING (not UNKNOWN / RUNNING).
- **Claude:** `stat` OSError + empty `last_type` branches (transcript_analyzer/worker_status.py)
- **Codex:** `stat` OSError + `not saw_parseable` + `thread.started` / `turn_context` / `session_meta` (codex/status.py:80-83, 93-94, 123-124, 141-142, 194-195)
- **Required:** Yes
- **Vendor must expose:** Tolerate missing / partially-written transcript file
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### UNKNOWN fallback (never default to RUNNING)
- **Need:** Unrecognised tail entry must surface as UNKNOWN so new vendor event types are visible, not silently masked.
- **Claude:** trailing `return WorkerStatus.UNKNOWN` (transcript_analyzer/worker_status.py)
- **Codex:** trailing `return WorkerStatus.UNKNOWN` (codex/status.py:127)
- **Required:** Yes
- **Vendor must expose:** Classifier returns UNKNOWN, never RUNNING, on unmatched tail
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Tail-window read (no full re-scan)
- **Need:** Status derivation runs on every serialize; must read only the last ~few KB, not the whole transcript.
- **Claude:** `_TAIL_BYTES = 4096` + `f.seek(sz - _TAIL_BYTES)` (transcript_analyzer/worker_status.py)
- **Codex:** `_TAIL_BYTES = 64 * 1024` + seek (codex/status.py:30, 87-92)
- **Required:** Yes
- **Vendor must expose:** Append-only JSONL with line-delimited entries (tolerant of partial first line)
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Ignored-types list (no false last_type)
- **Need:** Session-prologue/epilogue entries that carry no state must be skipped so they don't mask terminal signals.
- **Claude:** `_IGNORED_TYPES` (transcript_analyzer/worker_status.py) mirrors the transcript parser's `_META_TYPES` minus `last-prompt` — `file-history-snapshot`, `permission-mode`, `mode`, `agent-name`, `bridge-session`, `ai-title`, `custom-title`, `queue-operation`, `pr-link`, `attachment`. Kept in parity by `test_ignored_types_match_meta_types`. A stale 2-element set (`permission-mode`/`file-history-snapshot`) previously let the `mode`/`agent-name`/`bridge-session` envelope epilogue mask real status as UNKNOWN; the tail read also now widens past an envelope run longer than 4 KB.
- **Codex:** `token_count` / `compacted` return `(None, False)` (codex/status.py:196-197)
- **Required:** Yes
- **Vendor must expose:** Classifier can declare entries as state-neutral
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Post-tool-idle soft-COMPLETE settle
- **Need:** Claude PTY writes `last-prompt` between `stop_reason=tool_use` and the actual file write; the settle logic walks forward to avoid premature COMPLETE.
- **Claude:** `_has_pending_tool_use` + `_has_completed_assistant` gating on `last-prompt` (transcript_analyzer/worker_status.py)
- **Codex:** not supported (vendor emits `turn.completed` promptly, so no settle needed)
- **Required:** Claude-only
- **Vendor must expose:** Emit `end_turn`-equivalent promptly to opt out of this contract
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** L

---

## 5. Session Lifecycle

### Pre-assignable session UUID
- **Need:** Reserve a session id before spawn so transcript discovery doesn't race `system:init`.
- **Claude:** `--session-id <uuid>` emitted only when no resume/fork is set (claude/cli.py `_emit_flags`); driver advertises `preassign_interactive_session_id = True` (claude/driver.py:61); `_perform_open` pre-allocates `self.session_id = self.session_id or str(uuid4())` (agentic_process.py)
- **Codex:** not supported — codex mints its own rollout id, so `CodexDriver` omits the attribute entirely and captures the real id from the stream
- **Copilot:** supported — `--session-id <uuid>` on a fresh start; `preassign_interactive_session_id = True` (copilot/driver.py:64)
- **Required:** Optional
- **Vendor must expose:** a CLI flag accepting a caller-supplied session id on fresh launches, plus a `preassign_interactive_session_id` class attribute on the driver.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### Plain resume by id
- **Need:** Multi-turn against the same worker session by single flag.
- **Claude:** `--resume <session_id>` (claude/cli.py `_emit_flags`); `ClaudeDriver.cli_options` flips `cmd.resume = True` once a transcript exists for `process.session_id`; factory `AgenticProcess.resume(session_id=...)` pre-bakes `ClaudeAgentOptions(resume=True)`; headless multi-turn auto-detects via `transcript_path(process) is not None`
- **Codex:** supported — `resume <id>` **positional subcommand**, not a flag (codex/cli.py:93-94); gated on `find_codex_session_jsonl(session_id) is not None` (codex/driver.py:326-327), because `codex exec resume <unknown-id>` errors
- **Copilot:** supported — `--resume=<id>` when a session file exists, else a fresh `--session-id` (copilot/cli.py:69-72; `_has_session` also counts a non-empty process-local tee)
- **Required:** Yes
- **Vendor must expose:** a single CLI flag that resumes an existing session by id, plus a driver hook that toggles it when a transcript for that id already exists on disk.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### Fork (branch session into a fresh id)
- **Need:** Branch a session into a fresh id sharing prior history.
- **Claude:** `--resume <src> --fork-session --session-id <new>` triple (claude/cli.py:117-121, 224-225); factory `AgenticProcess.fork()` pre-allocates the new uuid and sets all three fields (agentic_process.py:562-595); `headless_prompt` strips `fork_session_id` from `cli_config` once the new transcript materialises (claude/driver.py:242-257); `ClaudeDriver.cli_options` also clears `cmd.fork_session_id` when the transcript exists (claude/driver.py:77-79)
- **Codex:** not supported (no fork primitive)
- **Copilot:** not supported (no fork primitive)
- **Required:** Claude-only
- **Vendor must expose:** if forking is supported, a triple-flag spawn shape plus a driver-side strip that removes the fork-source pointer once the new session's transcript lands.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** L

### Cancel mid-turn
- **Need:** Stop an in-flight turn promptly without leaking zombies.
- **Claude:** `ClaudeCLIStreamWorker.close_session()` → `_terminate_process()` issues SIGTERM, waits `CANCEL_GRACE_SECONDS = 5.0`, then SIGKILL (claude/stream_worker.py:147-149, 231-251, 49)
- **Codex:** supported, but by a *different* channel — SIGINT to the root so codex reaps its own tool child and records `turn_aborted` in the rollout; tree-kill escalation only after the grace (codex/stream_worker.py:221-238)
- **Copilot:** supported — SIGTERM → grace → SIGKILL tree kill (copilot ignores SIGINT); the worker synthesizes a `flowpad.interrupted` frame (copilot/stream_worker.py:240)
- **Signals differ per vendor, and the docs matter:** Claude documents SIGINT (or its `interrupt` control request) as ending the turn with a result, and SIGTERM as exiting 143 with the turn unfinished and NO result — so after a SIGTERM the transcript carries no interrupted marker and FlowPad's own sidecar marker is the record.
- **Note:** a worker that stops the turn through the *vendor's own* cancellation channel (claude's `control_request/interrupt`, codex's SIGINT) must report `cancelled_gracefully = True` so the cancel choke point skips the duplicate flowpad sidecar marker.
- **Required:** Yes
- **Vendor must expose:** an `AgenticWorker.close_session()` implementation that signals the live subprocess with a graceful-then-hard kill escalation under a bounded grace window.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Restart-required detection
- **Need:** Hash a canonical launch payload so phantom restart-glow doesn't fire on transient fields.
- **Claude:** `restart_payload_from_cli_options` strips `FLOWPAD_EXECUTION_SCOPE`, `resume`, and `fork_session_id` (cli_worker_base_driver.py:274-300); `ClaudeDriver.restart_snapshot` delegates to it (claude/driver.py:93-98); `_perform_open` clears `restart_required` after a successful start using the snapshot (agentic_process.py:840-844)
- **Codex / Copilot:** supported — both `restart_snapshot` implementations delegate to the same `restart_payload_from_cli_options` (codex/driver.py:110; copilot/driver.py:91)
- **Required:** Yes
- **Vendor must expose:** a `restart_snapshot(process, options)` that returns a dict free of runtime-only / driver-derived fields so equality is stable across spawns.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Reattach gate after server restart
- **Need:** Allow a fresh subprocess to resume the same session id without colliding with a stale process lock.
- **Claude:** reattach path requires both `shell.has_attachable_pty()` AND `shell.worker_alive()` (psutil PID + cmdline match); failure drops the stale shell (agentic_process.py:732-758)
- **Codex / Copilot:** same path — the reattach gate lives on the entity, not the driver, so it is vendor-agnostic
- **Required:** Yes
- **Vendor must expose:** a vendor that tolerates a brand-new subprocess re-opening an existing session id (no process-level lockfile that survives the dead worker).
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** L

### Worker exit propagation
- **Need:** Subprocess exit must transition AgenticProcess lifecycle to STOPPED/FAILED.
- **Claude:** `_make_pty_exit_callback` is wired into `shell.start_pty(on_exit=...)` and writes STOPPED on clean exit / FAILED on non-zero (agentic_process.py:799-816, 2998-3041)
- **Codex / Copilot:** same path — `start_pty(on_exit=...)` is entity-level and vendor-agnostic
- **Required:** Yes
- **Vendor must expose:** subprocess managed via `shell.start_pty(on_exit=...)` so the entity callback fires on child exit with the returncode.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### `close_session` contract
- **Need:** Idempotent, safe even when no live worker exists.
- **Claude:** `AgenticWorker.close_session()` defaults to a no-op (cli_worker_base_driver.py:168-169); Claude override early-returns when `proc is None or proc.returncode is not None` and tolerates `ProcessLookupError` on both terminate and kill (claude/stream_worker.py:231-251)
- **Codex / Copilot:** same contract — both early-return on a dead/absent process and tolerate `ProcessLookupError`
- **Required:** Yes
- **Vendor must expose:** `close_session` may be called multiple times and against an already-dead worker without raising.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Session-id discovery fallback
- **Need:** Back-fill `process.session_id` when no pre-assignment happened.
- **Claude:** stream worker captures the id from the first `system:init` event and stores it on `self._session_id`, exposed via `get_session_id()` (claude/stream_worker.py:109-113, 151-152, 15-17)
- **Codex:** required, not optional — codex ignores a preassigned id, so the real rollout id is captured from the `thread.started` event and persisted back onto the process
- **Copilot:** supported — the id is captured from the stream when no `--session-id` was accepted
- **Required:** Yes
- **Vendor must expose:** an early init/handshake event on the worker's event stream carrying the session id, plus `AgenticWorker.get_session_id()` returning it once captured.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### Idempotent `start_pty`
- **Need:** Calling twice on a live process is a no-op returning the existing payload.
- **Claude:** `_perform_open` checks `status in (STARTING, RUNNING)` with a live shell, requires `has_attachable_pty()` AND `worker_alive()`, and returns `_build_open_payload(shell, is_resume=False)` without relaunching (agentic_process.py:728-748); HTTP `http_restart` is the explicit exit + start_pty path (agentic_process.py:911-916)
- **Codex / Copilot:** same path — the liveness check is entity-level and vendor-agnostic
- **Required:** Yes
- **Vendor must expose:** driver/worker tolerates the entity treating an alive PTY+PID pair as authoritative and refusing to spawn a second subprocess.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

---

## 6. Context Injection

### Working directory selection (CWD for tool execution)
- **Need:** Pin worker subprocess CWD so tool execution resolves relative paths inside the AgenticProcess workdir.
- **Claude:** subprocess `cwd=` + auto-injected `CLAUDE_PROJECT_DIR` env from `workdir` (claude/cli.py:86-87; claude/driver.py:80-81)
- **Codex:** `-C <workdir>` flag (codex/cli.py:108-109, 125-126)
- **Required:** Yes
- **Vendor must expose:** workdir argument on CliOptions + flag/env path to communicate it to the subprocess
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Arbitrary env-var passthrough
- **Need:** Worker subprocess inherits a caller-controlled `dict[str, str]` of env vars.
- **Claude:** `env_vars` dict on `ClaudeAgentOptions`, returned by `to_spawn_args()` as the env dict (claude/cli.py:55-56, 250)
- **Codex:** `env_vars` dict on `CodexAgentOptions`, returned by `to_spawn_args()` (codex/cli.py:46-47, 116, 135)
- **Required:** Yes
- **Vendor must expose:** mutable `env_vars` mapping flowed verbatim into the subprocess environment
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### `FLOWPAD_EXECUTION_SCOPE` env injection
- **Need:** Hook routing back to originating process — worker subprocess gets a JSON-encoded `[{type, id}]` identifying its AgenticProcess (see Hooks section for the full handshake).
- **Claude:** `cmd.add_env("FLOWPAD_EXECUTION_SCOPE", json.dumps([{"type": ..., "id": ...}]))` (PTY path); same dict-set in headless path (agentic_process.py:783-786; claude/driver.py:167-171)
- **Codex:** Same path — `add_env` is on the shared `AgentOptions` base (agentic_process.py:783-786)
- **Required:** Yes
- **Vendor must expose:** ability to set arbitrary env vars at launch time (covered by env-var passthrough)
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### `FLOWPAD_PYTHON` env injection
- **Need:** Skills that run Flowpad's own Python (flow-diagnose's `report.py`, and any co-located script that does `import flow_sdk`) get an absolute path to the interpreter that can import it. Resolution by name is not available to a worker: `uv run` walks up from the working directory — a user workspace — and finds no Flowpad; bare `python`/`python3` is subject to the capability bin folder being prepended after our PATH pin at spawn time, and a Windows venv ships no `python3.exe`.
- **Claude:** `env["FLOWPAD_PYTHON"] = sys.executable` in `apply_worker_env`, the shared chokepoint (cli_worker_base_driver.py:437-460; claude/driver.py:168). Assigned, not `setdefault`-ed — a stale value persisted in `cli_config["env_vars"]` would outlive the install it points at.
- **Codex:** Same path — `apply_worker_env` is driver-agnostic (codex/driver.py:141, copilot/driver.py:127)
- **Required:** Yes
- **Vendor must expose:** ability to set arbitrary env vars at launch time (covered by env-var passthrough)
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### `--add-dir <path>` (repeatable) for skill / agent discovery
- **Need:** Mount additional roots so the worker discovers Flowpad-shipped skills/agents plus caller-supplied `additional_dirs`; must register the Flowpad Assistant project root when `ServiceConfig.load_flowpad_assistant` is True.
- **Claude:** repeated `--add-dir <path>` flags built from `[flowpad_assistant_project_root()] + additional_dirs` (claude/driver.py:82-87; claude/cli.py:133-134, 244-245; flow_sdk/config.py:64, 626)
- **Codex:** repeated `--add-dir <path>` flags from `add_dirs` (codex/cli.py:112-113, 129-130)
- **Required:** Yes
- **Vendor must expose:** repeatable directory-mount flag honored at CLI parse time
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### `--add-dir` parse order (must precede `--` separator)
- **Need:** When passing the instruction via `--` positional, `--add-dir` flags must appear BEFORE `--` or the CLI silently fails to register the mounted skills/agents.
- **Claude:** `to_spawn_args` emits all `--add-dir` flags before `argv.extend(["--", instruction])`; `to_shell_string` splits `--add-dir` out and appends it after the instruction (PTY path quirk) (claude/cli.py:241-248, 141-160)
- **Codex:** Not applicable — codex reads prompt from stdin (`-`), no `--` positional (codex/cli.py:133-134)
- **Required:** Claude-only
- **Vendor must expose:** argv builder that respects the vendor's own flag/positional ordering rules
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Embedded sub-agents via process instruction assets
- **Need:** Make embedded sub-agent definitions affect the worker while preserving the exact user instruction.
- **Flowpad mechanism:** `load-embedded-subagent` materializes the sub-agent markdown under `<assets>/.claude/agents/<name>.md`; `prepare_system_instruction_assets()` parses materialized/legacy sub-agents and writes persona/dispatch instructions into the generated instruction files.
- **Claude:** generated file is passed with `--append-system-prompt-file`; legacy `--agents <json>` remains a compatibility path.
- **Codex:** generated text is passed through `developer_instructions`; no prompt inlining.
- **Copilot:** generated `.github/instructions/flowpad.instructions.md` is discovered through `COPILOT_CUSTOM_INSTRUCTIONS_DIRS`; no prompt inlining.
- **Required:** Yes for embedded-agent support
- **Vendor must expose:** a dependable instruction channel that works in both headless and interactive launches.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### `compose_prompt` compatibility hook
- **Need:** Preserve an extension point for vendors that truly must transform the user prompt.
- **Current drivers:** passthrough. Embedded-agent/persona instructions are delivered through generated process instruction assets instead.
- **Required:** Optional
- **Vendor must expose:** `compose_prompt(instruction, agents_json) -> str` hook on the driver, preferably passthrough.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Permission modes
- **Need:** Per-session permission stance: `bypassPermissions` (FlowPad's default for an agentic worker — NOT the vendor's: a headless Claude run with no mode starts in manual and DENIES an approval-needing call), `plan` (unlocks `ExitPlanMode`), `default`, `acceptEdits`, `auto` (classifier), `dontAsk` (deny instead of prompt).
- **Claude:** `bypassPermissions` → `--dangerously-skip-permissions`; the others → `--permission-mode <mode>` (claude/cli.py `_emit_flags`). Bypass is not absolute: deny and ask rules, hooks and protected paths still apply, sub-agents inherit the mode, and it can be refused outright (managed policy, running as root).
- **Codex:** only `bypassPermissions` maps → `--dangerously-bypass-approvals-and-sandbox`; other modes not honored (codex/cli.py:106-107, 119-120)
- **Required:** Yes (`bypassPermissions` minimum); `plan` Claude-only
- **Vendor must expose:** `permission_mode` field on CliOptions with at least a bypass-equivalent flag
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

---

## 7. Agent Hooks

**Process hooks are cross-vendor.** Claude, Codex, Copilot and OpenCode all declare
`supports_process_hooks = True` and implement the hook group of the `WorkerDriver`
Protocol: `hook_capabilities()` (which events, at which scope), `process_hook_snapshot()`,
`prepare_process_hooks()` → `ProcessHookRuntime`, `normalize_process_hook_data()`,
`render_hook_response()` → `HookOutcome`. They differ in the ARTIFACT:
`process_hooks_use_assets` is `True` for Claude/Copilot/OpenCode (a settings/plugin file
under the process asset dir — OpenCode's is executable code, `opencode/hook_plugin.py`) and
`False` for Codex (config overrides). The harness × scope × event matrix is pinned by
`tests/unit/test_hook_capability_matrix.py`; real-CLI acceptance by
`tests/long_tests/test_process_hooks_multi_vendor.py` against the shared fixture
`tests/fixtures/process_hook_acceptance.json`.

The per-item evidence below is the CLAUDE wire format (settings.json `hooks`,
`flow hooks report`); treat every "Required: Yes" as "required *for hook-derived
features*", not as an adoption gate. A vendor with no hook channel is viable: it declares
`supports_process_hooks = False` (Deep Agents does), loses the live trace gutter,
`PermissionRequest` auto-approve and inline plan-path capture, and keeps status, history,
usage and cancellation, which are transcript-derived.

### Hook delivery channel (HTTP webhook)
- **Need:** Vendor must POST hook events to flowpad's `/api/v1/webhook/listen` endpoint (or equivalent IPC) so AgenticProcess can ingest them.
- **Claude:** `~/.claude/settings.json` `hooks` array (hooks also load from project `.claude/settings.json`, `settings.local.json`, managed policy, plugins, and skill/sub-agent frontmatter); entries shell out to `flow hooks report` wrapper which POSTs to `AGENT_HOOKS_REPORT_URL` (claude_settings_sync.py:79; cli/flow_cli.py:787)
- **Codex:** not supported
- **Required:** Yes
- **Vendor must expose:** A per-event command/webhook hook config that resolves to `POST <flowpad>/api/v1/webhook/listen` with the JSON envelope below.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** L

### `FLOWPAD_EXECUTION_SCOPE` env routing
- **Need:** Worker process env must carry `FLOWPAD_EXECUTION_SCOPE` (JSON array of `{type, id}`) so hook payloads route back to the originating AgenticProcess via `_route_to_source_process`.
- **Claude:** `ClaudeAgentOptions` injects `FLOWPAD_EXECUTION_SCOPE` via `add_env`; `ClaudeDriver.headless_prompt` mirrors it for print-mode (claude/cli.py:29; claude/driver.py:164)
- **Codex:** not supported (no scope injection in `CodexAgentOptions`)
- **Required:** Yes
- **Vendor must expose:** Ability to inject arbitrary env vars into the worker subprocess (inherited by hook child processes).
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Fallback routing by `session_id`
- **Need:** When scope env is absent, hook payload's `session_id` must let flowpad find the source `AgenticProcess` via `QueryFilter(session_id=...)`.
- **Claude:** payload `session_id` field; matched against `AgenticProcess.session_id` (app/actions/listen.py:116, 430)
- **Codex:** not supported (no session_id surfacing in hook path)
- **Required:** Yes
- **Vendor must expose:** A stable per-session id emitted in every hook payload AND set on the `AgenticProcess.session_id` field.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### Hook payload envelope
- **Need:** Webhook body must be `{webhook_type, agent_hook_id, hook_data: {hook_event_name, session_id, tool_name?, tool_input?, raw_hook_data?, ...}, hook_entry_id, hook_metadata, hook_file_path}`.
- **Claude:** `AgentHookData` Pydantic model; `convert_hook_event` reads these exact keys (claude/hook_to_flowdata.py:52; app/actions/listen.py:399)
- **Codex:** not supported
- **Required:** Yes
- **Vendor must expose:** A payload shape that maps cleanly onto `AgentHookData` (or an adapter that does).
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### `PreToolUse` / `PostToolUse` events
- **Need:** Tool-event visibility for the trace gutter and FlowData stream.
- **Claude:** `HookEventType.PRE_TOOL_USE = "PreToolUse"`, `HookEventType.POST_TOOL_USE = "PostToolUse"` (builtin/agent_hook.py:59-60)
- **Codex:** not supported
- **Required:** Yes
- **Vendor must expose:** Pre/post tool-invocation hook events carrying `tool_name` and `tool_input`.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** L

### `UserPromptSubmit` event
- **Need:** User-input echo — the prompt-anchor source for terminal row alignment. This is a **process-local** hook concern (`prepare_process_hooks` → `flow hooks report --process-id`), not a global-settings one. The process-hook tier supports `UserPromptSubmit`, `SessionStart` and `SessionEnd` (`process_hooks.py:SUPPORTED_PROCESS_HOOK_EVENTS`).
- **Claude:** `HookEventType.USER_PROMPT_SUBMIT = "UserPromptSubmit"` (builtin/agent_hook.py:55)
- **Codex:** supported as a process-local hook (`-c hooks.UserPromptSubmit=…`, codex/driver.py)
- **Required:** Yes
- **Vendor must expose:** A hook event fired on user prompt submission carrying the `prompt` text.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### `SessionStart` / `SessionEnd` events
- **Need:** Session lifecycle markers (worker boot/shutdown). Process-local, same transport as `UserPromptSubmit`.
- **Claude:** `HookEventType.SESSION_START = "SessionStart"`, `HookEventType.SESSION_END = "SessionEnd"` (builtin/agent_hook.py:51-52). `SessionStart` carries `source` (`startup|resume|clear|compact|fork`), `SessionEnd` carries `reason`.
- **Codex:** supported as process-local hooks (`-c hooks.SessionStart=…` / `-c hooks.SessionEnd=…`, codex/driver.py). Payload is snake_case with `hook_event_name`; `reason` is currently always `other`.
- **Copilot:** supported via the PascalCase VS Code-compatible aliases (copilot/driver.py). Copilot's own keys are `sessionStart`/`sessionEnd`, but projecting `SessionStart`/`SessionEnd` makes it stamp `_vsCodeCompat` and emit the Claude-shaped payload — which is the only form carrying `hook_event_name`, since its native payload has no event field.
- **Vocabularies are NOT canonicalized:** `source`/`reason` values are passed through per vendor (claude `startup`, copilot `new`; claude `prompt_input_exit`, copilot `complete`).
- **Firing is not once-per-process:** claude re-fires `SessionStart` on resume/clear/compact; copilot fires `sessionEnd` per agentic loop by default. Callbacks must be idempotent, and ordering relative to `UserPromptSubmit` differs by vendor (copilot emits the prompt hook first).
- **Required:** Optional
- **Vendor must expose:** Lifecycle hook fired at session begin/end.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### `PostToolUseFailure` event
- **Need:** Error surfacing distinct from PostToolUse success.
- **Claude:** `HookEventType.POST_TOOL_USE_FAILURE = "PostToolUseFailure"` (builtin/agent_hook.py:61)
- **Codex:** not supported
- **Required:** Optional
- **Vendor must expose:** Failure variant of post-tool-use carrying an `error` field.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### `Notification` event
- **Need:** Status/progress notifications surfaced in sniffer panel.
- **Claude:** `HookEventType.NOTIFICATION = "Notification"` (builtin/agent_hook.py:56)
- **Codex:** not supported
- **Required:** Optional
- **Vendor must expose:** A generic notification hook carrying a `message` string.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### `SubagentStart` / `SubagentStop` events
- **Need:** Sub-agent lifecycle for nested task visibility.
- **Claude:** `HookEventType.SUBAGENT_START = "SubagentStart"`, `HookEventType.SUBAGENT_STOP = "SubagentStop"` (builtin/agent_hook.py:67-68)
- **Codex:** not supported
- **Required:** Optional
- **Note:** Claude's `SubagentStop` also carries `agent_transcript_path` and `last_assistant_message`, and a hook can keep the sub-agent running with `decision: "block"`. Hook payloads in a sub-agent context carry `agent_id` / `agent_type`.
- **Vendor must expose:** Hook events at sub-agent spawn and exit.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### `PermissionRequest` event (synchronous)
- **Need:** Access-control prompt with `--wait-for-response` semantics; flowpad replies `{hookSpecificOutput: {decision: {behavior: "allow"}}}` for auto-approve.
- **Claude:** `HookEventType.PERMISSION_REQUEST = "PermissionRequest"`; `generate_hook_command` appends `--wait-for-response` for this event (builtin/agent_hook.py:62; claude_settings_sync.py:123; app/actions/listen.py:355)
- **Codex:** not supported
- **Required:** Optional
- **Vendor must expose:** A blocking permission-request hook that respects flowpad's allow/deny JSON response.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** L

### Hook → FlowData conversion
- **Need:** Hook payload must surface a `hook_event_name` subtype plus tool/session fields so `convert_hook_event` can synthesize a `ProcessEntry` and tag attributes (`subtype`, `tool-name`, `tool-use-id`, `session-id`, …).
- **Claude:** `convert_hook_event` reads `merged["hook_event_name"]`, `tool_name`, `tool_use_id`, `transcript_path`, `session_id` (claude/hook_to_flowdata.py:65-81)
- **Codex:** not supported (no `convert_hook_event` equivalent)
- **Required:** Yes
- **Vendor must expose:** Payload fields named (or aliased) to `hook_event_name`, `tool_name`, `tool_input`, `session_id`, `transcript_path`.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### Best-effort delivery (no ACK block)
- **Need:** Worker must not block on hook ACK; flowpad returns `ApiSuccessResponse({"status": "disconnected"})` on `ClientDisconnect`.
- **Claude:** fire-and-forget POST tolerated via `ClientDisconnect` handler (app/actions/listen.py:951)
- **Codex:** not supported
- **Required:** Yes
- **Vendor must expose:** Async/fire-and-forget hook dispatch (vendor must not stall the worker on hook HTTP latency, except for the explicit `PermissionRequest` synchronous case).
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

---

## 8. Token Usage & Cost

### Per-assistant-message `message.usage` dict
- **Need:** Each assistant turn in the JSONL transcript carries a `usage` dict so the parser can attribute spend to that message.
- **Claude:** `message.usage` on `type=="assistant"` lines (transcript_analyzer/parsers/claude.py:206)
- **Codex:** `event_msg.token_count.payload.info.last_token_usage` (transcript_analyzer/parsers/codex.py:344)
- **Required:** Yes
- **Vendor must expose:** Per-turn usage dict on the JSONL line that produced the assistant output
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** L

### Required usage fields: `input_tokens`, `output_tokens`
- **Need:** Bare input + output token counts per turn so the base $/MTok rules apply.
- **Claude:** `message.usage.input_tokens` / `output_tokens` (transcript_analyzer/parsers/claude.py:236-238)
- **Codex:** `last_token_usage.input_tokens` / `output_tokens` (transcript_analyzer/parsers/codex.py:372-373)
- **Required:** Yes
- **Vendor must expose:** Two integer fields per usage dict
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Cache-tier fields
- **Need:** Cache-read + per-tier cache-write counts so 0.1× / 1.25× / 2× multipliers apply correctly.
- **Claude:** `usage.cache_read_input_tokens`, `usage.cache_creation.ephemeral_5m_input_tokens`, `usage.cache_creation.ephemeral_1h_input_tokens` (transcript_analyzer/parsers/claude.py:241-258)
- **Codex:** `last_token_usage.cached_input_tokens` only (cache-read; no write-tier split — transcript_analyzer/parsers/codex.py:374)
- **Required:** Optional
- **Vendor must expose:** Cache-read count; optionally per-tier cache-write counts (else fall back to flat `cache_creation_input_tokens` assumed-5m at transcript_analyzer/parsers/claude.py:263)
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### Server-tool usage fields
- **Need:** Per-request counters for vendor-billed server tools (priced per-1k-request, not per-token).
- **Claude:** `usage.server_tool_use.web_search_requests`, `usage.server_tool_use.web_fetch_requests` (transcript_analyzer/parsers/claude.py:269-278); rate rules at transcript_analyzer/pricing/claude.py:34-35
- **Codex:** not supported
- **Required:** Claude-only
- **Vendor must expose:** Per-tool request counters under a `server_tool_use` dict, plus matching `{"unit": "request", "tool": <name>}` rule in the rate table
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### `message.model` drives pricing dispatch
- **Need:** Exact-string model identifier on the same JSONL line as the usage dict — feeds prefix-match pricing lookup.
- **Claude:** `message.model` read at transcript_analyzer/parsers/claude.py:159, propagated onto each `UsageEntry` at :230; dispatch at transcript_analyzer/pricing/__init__.py:67-71; fallback to Sonnet-4 at transcript_analyzer/pricing/claude.py:73,90
- **Codex:** Sticky `turn_context.payload.model` cached on the parser and stamped on usage entries (transcript_analyzer/parsers/codex.py:149-153, 367)
- **Required:** Yes
- **Vendor must expose:** Exact model string on every usage-bearing line (or sticky per-session model captured from a metadata line)
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Dedup by `message.id` (keep-last)
- **Need:** Streaming + final snapshots share an id, and `output_tokens` GROWS across them — parser must bill each id exactly once **from its final snapshot**. Keeping the first snapshot under-counts output (partial/zero); summing all over-counts (1.78×-2.95× inflation).
- **Claude:** `_usage_entries_by_msg_id` map — a repeated id zeroes the prior snapshot's entries and re-emits from the latest (transcript_analyzer/parsers/claude.py).
- **Codex:** not supported (Codex `token_count` events aren't duplicated; no dedup needed — transcript_analyzer/parsers/codex.py:332-395)
- **Required:** Yes (if worker emits streaming + final snapshots with shared ids)
- **Vendor must expose:** Stable `message.id` per logical assistant turn — repeated snapshots reuse the same id
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### Pricing dispatch by vendor key
- **Need:** Worker name registers a rate table under a vendor key; unknown models for that vendor fall back to its default.
- **Claude:** `worker == "claude"` branch + `_claude_pricing_for` (transcript_analyzer/pricing/__init__.py:67-68); registry at transcript_analyzer/pricing/claude.py:51-70; default fallback at transcript_analyzer/pricing/claude.py:73, 90
- **Codex:** `worker == "codex"` branch + `_codex_pricing_for` (transcript_analyzer/pricing/__init__.py:69-70)
- **Required:** Yes
- **Vendor must expose:** A `pricing/<vendor>.py` module exporting a `pricing_for(model)` resolver and a `<VENDOR>_PRICING` registry, wired into the top-level dispatcher; otherwise inherits the Sonnet-4 default table (transcript_analyzer/pricing/__init__.py:71)
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### USD totalling is server-derived
- **Need:** Bottom-line USD is computed from the JSONL by the analyzer; a worker's own dollar figure never enters the pipeline. (Claude does report one — `total_cost_usd` on the result — but it is a local list-price estimate; only the token counts are relied on.)
- **Claude:** `total_cost_usd(worker, jsonl_path)` walks `AgentTranscriptFile.usage` and applies `pricing_for` per entry (transcript_analyzer/pricing/__init__.py:35-57)
- **Codex:** same path — `total_cost_usd` is worker-agnostic (transcript_analyzer/pricing/__init__.py:35-57)
- **Required:** Yes
- **Vendor must expose:** Nothing — must NOT emit pre-computed USD into usage entries; only raw token/request counts
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

---

## 9. Semantic Tool Entries

### Plan: ExitPlanMode tool_use
- **Need:** AgenticProcess must detect when the worker finalizes a plan, with both the markdown body and the persisted file path.
- **Claude:** `assistant.message.content[].tool_use` with `name == "ExitPlanMode"`, `input.plan`, `input.planFilePath` (transcript_analyzer/parsers/claude.py:305-306; transcript_analyzer/entries/exit_plan_mode.py:19-30)
- **Codex:** not supported
- **Required:** Claude-only
- **Vendor must expose:** a tool_use block (or driver-translated equivalent) carrying plan text + absolute plan file path
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### AgenticProcess.plan_path surfacing
- **Need:** The driver layer must turn an emitted plan event into `AgenticProcess.plan_path` (and a `plan:` Annotation) for the UI gutter.
- **Claude:** `PreToolUse:ExitPlanMode` hook with `tool_input.planFilePath` (newer) or cached `PostToolUse:Write` path under `.claude/plans/*.md` (older) (app/actions/listen.py:267-318, 50-53)
- **Codex:** not supported
- **Required:** Required (when vendor supports plan mode)
- **Vendor must expose:** either an inline `planFilePath` on the plan tool_use OR a deterministic last-write path the driver can cache via PostToolUse-equivalent
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### TodoWrite tool_use
- **Need:** Surface the agent's evolving todo list as a typed entry the UI can render as a checklist. On current Claude models `TodoWrite` is off by default in favour of `TaskCreate` / `TaskGet` / `TaskList` / `TaskUpdate`; the parser keeps `TodoWrite` for older transcripts, and the trace synthesizer reads `TaskCreate` / `TaskUpdate` (transcript_analyzer/synthesizers/agent_trace.py).
- **Claude:** `tool_use` with `name == "TodoWrite"`, `input.todos[]` where each item is `{content, status, activeForm}` (transcript_analyzer/parsers/claude.py:386-392; transcript_analyzer/entries/todo_update.py:15-45)
- **Codex:** not supported (placeholder noted in transcript_analyzer/entries/todo_update.py:3-4 — `update_plan` event_msg could fold here)
- **Required:** Optional
- **Vendor must expose:** tool_use (or equivalent event) carrying an ordered list of `{content, status, activeForm}` items
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Sub-agent dispatch: Agent tool_use (formerly Task)
- **Need:** Detect when the worker spawns a sub-agent so the UI can thread the child transcript under the parent call.
- **Claude:** `tool_use` with `name in ("Task", "Agent")` — `Agent` is the current name, `Task` its alias since the rename — `input.subagent_type` (or `input.agent_type`), `input.prompt`, `input.description` (transcript_analyzer/parsers/claude.py:393-399; transcript_analyzer/entries/agent_spawn.py:15-43)
- **Codex:** a `collab_tool_call` item with `tool == "spawn_agent"`: one spawn per `receiver_thread_ids` entry, the thread id standing for the call and the prompt for its description (no agent type); a later `wait` call's `agents_states` says how each ended. The subagent's own output is not in the stream (transcript_analyzer/parsers/codex.py:688-719)
- **Required:** Optional
- **Vendor must expose:** a tool_use carrying agent type, prompt, and description for each spawned sub-agent
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### Sidechain marker on sub-agent entries
- **Need:** Mark assistant entries authored inside a sub-agent context so the UI can thread them off the main timeline.
- **Claude:** raw line `isSidechain: true`, lifted to `TranscriptEntry.is_sidechain` (transcript_analyzer/parsers/claude.py:109)
- **Codex:** not supported
- **Required:** Optional (paired with Task/Agent)
- **Vendor must expose:** a per-line boolean flag distinguishing sub-agent output from main-agent output
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### parentUuid linking sub-agent entries
- **Need:** Chain sub-agent entries back to the parent `Task` tool_use so the UI can render the nested thread.
- **Claude:** raw line `parentUuid`, lifted to `TranscriptEntry.parent_id` (transcript_analyzer/parsers/claude.py:108)
- **Codex:** not supported
- **Required:** Optional (paired with sidechain)
- **Vendor must expose:** per-line parent pointer threading sub-agent entries to the spawning tool_use id
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Canonical `tool_use` block shape
- **Need:** All three semantic tools (ExitPlanMode / TodoWrite / Agent) ride the same `tool_use` content-block schema — no per-tool envelope.
- **Claude:** assistant entry where `first_block_of_type(content, "tool_use")` yields `{name, id, input}` (transcript_analyzer/parsers/claude.py:164-175)
- **Codex:** not supported (codex emits its own event_msg shapes)
- **Required:** Required (for any tool_use-based semantic entry)
- **Vendor must expose:** assistant entries whose content arrays contain `tool_use` blocks with `name`, `id`, `input` fields
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** L

### Tool-name dispatch in parser
- **Need:** Parser routes a `tool_use` block to a typed entry purely by the `name` string; unrecognized names fall through to generic `ToolUseEntry` without dropping fields.
- **Claude:** `build_semantic_tool_entry` switch on `tool_name` (transcript_analyzer/parsers/claude.py, module-level — shared by the JSONL parser and the live stream-json converter); generic `ToolUseEntry` fallback at the end of that switch
- **Codex:** not supported (codex parser dispatches on its own event types)
- **Required:** Required
- **Vendor must expose:** a stable, documented tool-name string per semantic operation so the driver can extend the dispatch table
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

---

## 10. Driver Registration & Wiring

The `WorkerDriver` Protocol keeps `agentic_process.py` free of vendor branches. Most
name-keyed registries are now DERIVED from the `VENDORS` row (§0); what remains below is
the hand-written residue. Each is a table row, never an `if` — a missing row fails silently
(wrong parser, generic icon, Sonnet pricing) rather than loudly.

### Worker type enum
- **Need:** One wire name for the vendor, spelled identically everywhere.
- **All vendors:** `Vendor.worker_type` in `flowpad_types/vendors.py` is authoritative; it must also be a member of `WorkerType` in `flow_sdk/flowpad_types/enums/worker_enums.py`, and `Vendor.key` a member of the driver-facing `WorkerType` in `flow_sdk/builtin/worker_history.py` (exactly the vendor keys). `tests/unit/test_vendors_table.py` fails until all three agree.
- **Required:** Yes
- **Vendor must expose:** nothing — a FlowPad-side edit of three places that one test keeps in step.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Driver + options resolution
- **Need:** `AgenticProcess.driver` resolves a driver from a worker_type value; persisted `cli_config` rehydrates into the right options class.
- **All vendors:** no registry, no alias map. `get_driver(worker_type)` → `vendor_or_none()` → `<Vendor.package>.driver.DRIVER()`; `factory(cli_json, worker_type)` → `<Vendor.package>.cli.AGENT_OPTIONS.from_json()` (§0). Aliases are `Vendor.aliases`. `FLOWPAD_DEFAULT_WORKER` selects the default when worker_type is None (`default_vendor()`).
- **Required:** Yes
- **Vendor must expose:** a stable lowercase name that is a valid Python package name.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Model tiers
- **Need:** `sm`/`md`/`lg` must resolve to a valid selection for this vendor, so prompts/tests stay portable.
- **Device login (no endpoint):** `CLAUDE_MODEL_TIERS` is the claude CLI's own size words (haiku/sonnet/opus); other harnesses resolve sizes through their device-login endpoint row (`LLMEndpoint` kind `device`, edited in the endpoint editor). An unmapped explicit size is refused; an omitted model inherits the device size preference. The initial size and the explicit session choice `na` delegate to the worker. Every driver must expose the effective selection via a read-only `get_current_model(process)`, returning `None` when unknown. No model ids live in code: all maps are in `agentic_process/model_tiers.py`, preserve the raw persisted tier, and resolve only when the command is emitted. **Funded by an LLM endpoint:** the worker runs the model the endpoint declares for the size (its `tiers`, inherited down the hub chain; see §11), and a size the endpoint does not declare is refused.
- **Required:** Yes
- **Vendor must expose:** three valid tier outcomes: concrete model names or an explicit vendor-auto/no-flag outcome. An empty map means pass-through only, and every tier-valued config breaks.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Transcript format, parser, resolver, streamer
- **Need:** Four independent lookups agree on how this vendor's JSONL is found and read.
- **Claude/Codex/Copilot:** `TranscriptFormat` members (`transcript_analyzer/formats.py` — codex and copilot each need TWO: the canonical rollout/events file and the stdout tee); parser module + `PARSERS` map (`transcript_analyzer/parsers/`); `_resolve_<vendor>` (`transcript_analyzer/resolver.py`). The path sniff is no longer vendor work: `transcript_streamer/registry.py` delegates to `vendor_for_path`, which reads `Vendor.dot_dir`, else `Vendor.transcript_stems` — an unrecognised path still raises, so a vendor with no dot-dir MUST declare its stems. The live converter (`<vendor>/event_to_flowdata.py`) wraps the same parser, so live frames and replayed history cannot disagree (`transcript_analyzer` may not import `builtin`).
- **Required:** Yes
- **Vendor must expose:** a transcript whose location is distinguishable by path, plus a documented line schema (see §3). A vendor whose event stream is OURS (Deep Agents' runner) documents that schema in its own package.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** L

### Pricing registration
- **Need:** Cost math dispatches on the worker key; an unregistered vendor inherits Claude's default table and reports wrong dollars.
- **Claude/Codex/OpenCode:** `transcript_analyzer/pricing/<vendor>.py` exporting `<VENDOR>_PRICING` + `pricing_for`, wired into `pricing/__init__.py`, dispatched on `Vendor.model_prefixes`. **Copilot / Deep Agents:** no table — `model_prefixes=()` falls back to the claude table (the documented fallback; dollars are then indicative only).
- **Required:** Optional
- **Vendor must expose:** published $/MTok rates per model (see §8).
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### Session entity + indexer
- **Need:** Vendor sessions become browsable/searchable entities, not just files.
- **Claude/Codex/Copilot:** `EntityType.<VENDOR>_SESSION` (`schema/types.py`); `schema/type_info/<vendor>_session_type_info.py` (also the home of the entity's `icon` name); an indexer function under `fs_store/indexer/functions/`, imported in `indexer/registrations.py` and registered with `add_function` in `indexer/builtin.py`. Vendor sessions expand under `USER_HOME_FOLDER`, not under a project (`indexer/roots.py`). **OpenCode / Deep Agents:** none — `Vendor.session_entity_type = None` because sessions live in a store (SQLite), not per-session files; history is projected from the store by `<vendor>/session_history.py`.
- **Required:** Only when the vendor writes per-session FILES worth browsing
- **Vendor must expose:** a per-session file (or dir) with a stable identity key derivable from its path.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### Asset placement harness
- **Need:** Skills/agents/instructions written for this worker land in the directory convention it actually reads.
- **All vendors:** `Vendor.harness` names a `HarnessType` in `flow_sdk/assets/placement.py`; `coerce_harness` resolves any vendor spelling through the `VENDORS` table (there is no name→type map to edit). `WORKER_PREFIX` there holds the dot-dir per harness — claude speaks `.claude`, codex/opencode/deepagents speak the `.agents` standard, copilot speaks `.github`.
- **Required:** Yes
- **Vendor must expose:** which of the three existing conventions it reads (or a fourth prefix, which is a larger change).
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

---

## 11. Authentication & Installation

### Install discovery / capability
- **Need:** FlowPad must know whether the CLI is installed, and prepend its bin folder to the spawn PATH (workers do not inherit the user's shell PATH — nvm shims in particular are absent).
- **Claude/Codex/Copilot:** `CapabilityKind.<VENDOR>_CLI` (`core/capabilities/models.py`), a `CapabilitySpec` (display name, `icon`, `homepage_url`, optional `install_prompt`) in `get_default_capability_specs`, with per-platform `install_commands` — in `core/capabilities/registry.py`. The runner registration is NOT hand-written: `_build_default_registry` loops `VENDORS` and builds a `CliCapabilityRunner(executable=vendor.key, worker_type=vendor.worker_type)`, or a `PythonModuleCapabilityRunner` when `Vendor.python_module` is set (installed ⇔ the distribution is importable; executable = `sys.executable`; the `--version` probe must answer from package metadata, never by importing a heavy harness inside the probe budget). The driver layer reads it through `worker_capability_kind` → `harness.<vendor>.cli`, `worker_bin_folder`, `worker_path_env`.
- **Required:** Yes
- **Vendor must expose:** a single discoverable executable (`shutil.which`-resolvable) OR an importable Python distribution, and a stable install story.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### Login-state probe
- **Need:** Answer "is this CLI logged in?" in ≤5s without raising, so the UI can offer login instead of letting a spawn fail mysteriously.
- **Claude:** `claude auth status` prints JSON — decided on the `loggedIn` field, never the exit code (which is 0 either way); `verified`.
- **Codex:** `codex login status` — exit 0 = logged in; `verified`.
- **Copilot:** no status subcommand. Heuristic only: `COPILOT_GITHUB_TOKEN` / `GH_TOKEN` / `GITHUB_TOKEN`, else a past-login marker in `~/.copilot/config.json` — never `verified`.
- **OpenCode / Deep Agents:** answer from the driver's own `auth_probe()` — there is no vendor account to be logged into (Deep Agents is funded only by an LLM endpoint, so it reports `UNKNOWN` with that reason).
- The claude/codex/copilot probes live in `cli_drivers/auth_probe.py`, which is deliberately stdlib-only (importable by file path inside a bare container) and surfaces through `WorkerDriver.auth_probe()`. Known debt: `probe_worker_auth` there is still an explicit `if worker_type ==` ladder — the last vendor branch in the layer; a vendor that needs it adds a branch, one that does not answers from its driver.
- **Required:** Yes
- **Vendor must expose:** a non-interactive, machine-readable auth-state check. "Couldn't tell" must map to `UNKNOWN`, never `LOGGED_OUT`.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### Device / link login
- **Need:** Drive the vendor's browser login from FlowPad without vendor-specific orchestration code.
- **Claude:** auth-code + PKCE — a normal browser redirect; pasting the code back into the CLI is the fallback when the redirect cannot reach it.
- **Codex / Copilot:** RFC-8628 device flow — the CLI prints a verification URL + one-time code and polls.
- Declared per driver as a `DeviceLoginSpec` trait (`auth_probe.py`), executed by the generic engine in `device_login.py`.
- **Required:** Optional (but a vendor with no scriptable login is a manual-setup worker)
- **Vendor must expose:** a login command whose prompts/URL/code are parseable from stdout.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### API-key auth (BYO provider)
- **Need:** Run the CLI against a provider key (e.g. OpenRouter) instead of the vendor's own login.
- **Claude:** `ANTHROPIC_BASE_URL` / `ANTHROPIC_AUTH_TOKEN` + blank `ANTHROPIC_API_KEY`, thinking off, slug via `--model`. Credential precedence is `ANTHROPIC_AUTH_TOKEN` > `ANTHROPIC_API_KEY` > key helper > long-lived token > login, which is why the key is blanked.
- **Open:** the binding turns thinking off with `MAX_THINKING_TOKENS=0` + `DISABLE_INTERLEAVED_THINKING=1` (api_auth.py); the vendor says that variable does nothing on its current models and names `CLAUDE_CODE_DISABLE_THINKING` instead.
- **Codex:** `OPENROUTER_API_KEY` + `-c model_providers.openrouter.*` (`wire_api=responses`), slug via `-m`.
- **Copilot:** `COPILOT_ENABLE_ALT_PROVIDERS=1` + `COPILOT_PROVIDER_*`, slug in `COPILOT_*MODEL*` env (no GitHub token needed).
- **OpenCode:** a generated provider block in the per-process `opencode.json`. **Deep Agents:** `FLOWPAD_DEEPAGENTS_BASE_URL` / `FLOWPAD_DEEPAGENTS_API_KEY` read by our own runner (OpenAI wire).
- Declared as an `ApiAuthSpec` per vendor — a `<VENDOR>_API_AUTH_SPEC` literal plus a row in `_SPECS` (`cli_drivers/api_auth.py`): `token_env_var`, `base_env`, `supported_providers`, `model_env_vars`, `prompt_model_env_vars`, the user-config pointer fields (`pointer_env`, `pointer_is_dir`, `user_config_path`, `user_config_fmt`, `config_filename`, `user_config_note`), `hub_endpoint_binding` and `has_device_login`.
- **Funding is one resolver, three sources** (`cli_drivers/llm_source.py`): the vendor's device login, a stored provider key, or a hub `LLMEndpoint`. A vendor reachable from a hub endpoint supplies `_<vendor>_hub_binding(url)`; `HUB_ENDPOINT_HARNESSES` is derived from `_SPECS`. A vendor with NO account of its own sets `has_device_login=False` — otherwise an unproven rank-0 device login outranks real funding and the worker spawns with no credentials.
- Applied by `resolve_worker_api_auth` via `apply_worker_secret_env` into the transient spawn env. Everything explicit is HARD: a missing key raises `WorkerSpawnError` — it must never silently fall back to the device-login picker.
- **Required:** Optional for a vendor with its own login; REQUIRED for one without
- **Vendor must expose:** env-var (or config) overrides for base URL, key, and model slug.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

---

## 12. Directories, Structures & Folder Formats

### Vendor home + session dirs on `InstanceSettings`
- **Need:** Every vendor path must be redirectable per instance, so tests and parallel instances never share (or clobber) a real user session store.
- **Claude:** `claude_home` (resolved from `FLOWPAD_CLAUDE_HOME` / `CLAUDE_CONFIG_DIR`, default `~/.claude`) plus derived `projects/`, `skills/`, `agents/`, `commands/`, `plans/`, `settings.json`, `mcp.json`, … on `InstanceSettings` (`flow_sdk/instance_settings/base_settings.py`).
- **Legacy:** `commands/` still loads, but the vendor merged custom commands into skills.
- **Open:** the vendor documents user MCP config in `~/.claude.json` (project: `.mcp.json`); `claude_mcp_json_path` still points at `<home>/mcp.json`.
- **Codex:** `codex_home`, `codex_sessions_dir`, `codex_config_path`, `codex_history_path`, `codex_session_index_path`.
- **Copilot:** `copilot_home`, `copilot_session_state_dir`, `copilot_config_path`. Copilot publishes no home env var of its own, so the redirect is Flowpad's `FLOWPAD_COPILOT_HOME` — a vendor without a documented config-dir override needs one invented for it, or test sandboxes read and write the real user's sessions.
- **Required:** Yes
- **Vendor must expose:** a config/session root overridable by env var, and no hardcoded absolute paths.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### Process-local transcript path
- **Need:** When the vendor's own store is unusable (ephemeral mode, no rollout yet), the worker tees its stdout to a process-owned file so history and status still work.
- **All tee vendors:** the shared `transcript_path_for_process(vendor_key, process_id)` (`cli_drivers/session_paths.py`) — there are no per-vendor helpers. The file stem must be one `vendor_for_path` recognises (`Vendor.transcript_stems` for a vendor with no dot-dir). `transcript_descriptor` prefers the canonical vendor file and falls back to the tee — the tee has assistant output but no user-message entry, so a tee-only descriptor yields empty `prompts`.
- **Required:** Yes when the vendor store isn't resolvable from `session_id` alone
- **Vendor must expose:** stdout that is a complete-enough event log to stand alone.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### Generated instruction assets (one dialect per vendor)
- **Need:** One instruction body, written in every vendor's discovery format, under the process's own asset dir — never inlined into the user prompt.
- **Flowpad mechanism:** `ProcessAssets` composes instructions under `<record_dir>/execution/assets/`; `WorkerDriver.prepare_instruction_assets()` writes the canonical `CLAUDE.md` prompt plus its own discovery file (`AGENTS.md` for Codex/OpenCode, `.github/instructions/flowpad.instructions.md` for Copilot). Files are written only for nonempty text; `resolved_add_dirs` includes the mount whenever process assets are active.
- **Claude:** consumes `CLAUDE.md` via `--append-system-prompt-file`; **Codex:** `-c developer_instructions=<text>`; **Copilot:** `COPILOT_CUSTOM_INSTRUCTIONS_DIRS=<assets dir>` → the `.github/instructions/` file.
- **Required:** Yes
- **Vendor must expose:** one dependable instruction sink — an existing file convention, a config override, or a custom-instruction directory. A fifth file written next to these four is acceptable; prompt inlining is not.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### Skills root
- **Need:** Materialized skill folders must land where this worker discovers them, without the orchestrator branching on vendor.
- **Claude:** `assets_dir/.claude/skills`; **Copilot:** `assets_dir/.github/skills` (both mounted via `--add-dir` — copilot loads a mounted dir's `.github/skills`, not claude's dot-dir); **OpenCode:** `assets_dir/.claude/skills`, registered in the generated `opencode.json` because it has no `--add-dir` (NOT `.opencode/skills` — its `**/SKILL.md` scan skips dot-dirs of its own name); **Deep Agents:** `assets_dir/.claude/skills`, handed to the runner as a skills source (its loader reads the `<name>/SKILL.md` layout natively); **Codex:** `$CODEX_HOME/skills` — global, not per-process, so codex skills are not isolated between processes.
- Routed through `WorkerDriver.skills_root(process, assets_dir)`.
- **Required:** Yes
- **Vendor must expose:** a documented skill/extension discovery directory, ideally one that honours mounted dirs.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### External-session hygiene probe
- **Need:** Headless runs must not accumulate vendor-side session dirs.
- **Claude:** `~/.claude/projects/` entries containing `flow-records-agentic`; **Codex:** `~/.codex/sessions/**/rollout-*.jsonl` names; **Copilot:** `~/.copilot/session-state/` dir names — all via `WorkerDriver.external_session_dirs()`, asserted by tests.
- **Required:** Yes
- **Vendor must expose:** enumerable session storage, ideally with an ephemeral/no-persist flag.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

---

## 13. Interactive PTY & UI Surfacing

### Paste-submit behaviour
- **Need:** Deliver a prompt into the vendor's interactive TUI without losing it or firing it twice.
- **Claude:** `pty_submits_on_paste = False` — a single-write `text + "\r"` is read as a paste with an invisible CR, so the Enter is a separate write.
- **Codex / Copilot:** `False` — the trailing `\r` is literal text; the prompt needs a discrete Enter once the paste settles (`Shell.paste_then_submit`).
- **Headless-only vendor (Deep Agents):** `Vendor.interactive = False` — this whole section is N/A; there is no interactive launch command and `pty_mode` is coerced off at open.
- **Interrupt key:** `pty_interrupt_sequence` — Ctrl-C by default; OpenCode's TUI wants `ESC` (`b"\x1b"`).
- **Required:** Yes (if interactive mode is supported)
- **Vendor must expose:** deterministic paste semantics in its TUI.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Composer-ready marker
- **Need:** A typed first prompt must wait for the composer, or a boot interstitial (directory-trust, login, migration screen) eats it.
- **Claude:** `❯ Try "` / `❯ ───`; **Codex:** its own state (OSC 7501 `state=idle`), or the status line before 0.178; **Copilot:** `Session: <n> AIC used`. Declared as `pty_composer_ready_pattern` and matched against ANSI-stripped PTY output by `pump_composer_ready`; `None` falls back to legacy settle-then-type.
- **Required:** Yes (if interactive mode is supported)
- **Vendor must expose:** a stable, greppable line printed exactly when the input composer is ready.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** M

### Icon / logo pair
- **Need:** The vendor is visually identifiable in the tab strip, the openers, and the entity tree — three separate resolvers, and skipping one silently falls back to Claude's glyph or a generic mark.
- **Process chips/openers:** `AgenticProcess.icon` (`ts_sdk/src/process/agentic-process.ts`) maps `worker_type` × restored/fresh onto a `ProcessIconKey`; the UI resolves it through `PROCESS_ICONS` in `ui/src/components/icons/process-icons.ts`. Each vendor ships a **pair**: `<Vendor>Icon.tsx` + `<Vendor>RestoreIcon.tsx`. An unbranched worker_type lands on `generic`.
- **Terminal strip chip:** `PROVIDER_META` in `ui/src/tabs/provider-meta.tsx` — icon component, colour class, label.
- **Entity icon:** the session type's `TypeInfo.icon` name (e.g. `icon="Copilot"`), resolved at render time via `iconForType` through `ui/src/lib/lucide-by-name.tsx`. Never hardcode a glyph for an entity type at a call site.
- **Capability card:** the `CapabilitySpec.icon` (a lucide name) shown in the harness/capabilities view.
- **Required:** Yes
- **Vendor must expose:** a monochrome-able mark that reads at 12–16 px, in a fresh and a "restored session" variant.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

### Naming
- **Need:** The vendor's nouns must not collide with taken words.
- **Flowpad rule:** check [docs/glossary.md](../../../../docs/glossary.md) before minting a noun — say whether a concept mirrors the provider or is ours, and don't reuse `Flow`, `Graph`, `Workflow`, or bare `Agent`. A provider mirror follows the provider's format and lives under its dot-dir.
- **Required:** Yes
- **Vendor must expose:** n/a — FlowPad-side discipline.
- [ ] Supported · [ ] Partial · [ ] Not supported · [ ] N/A
- **Maps to:** _____________________
- **Effort if missing:** S

---

## Tally

| Section | Supported | Partial | Not supported | N/A | Effort |
|---|---|---|---|---|---|
| 0. VENDORS row & driver package | | | | | |
| 1. CLI Invocation & Switches | | | | | |
| 2. Headless Mode + JSON Stream | | | | | |
| 3. Transcript on Disk | | | | | |
| 4. Status Determination | | | | | |
| 5. Session Lifecycle | | | | | |
| 6. Context Injection | | | | | |
| 7. Agent Hooks | | | | | |
| 8. Token Usage & Cost | | | | | |
| 9. Semantic Tool Entries | | | | | |
| 10. Driver Registration & Wiring | | | | | |
| 11. Authentication & Installation | | | | | |
| 12. Directories & Folder Formats | | | | | |
| 13. Interactive PTY & UI Surfacing | | | | | |
| **Total** | | | | | |

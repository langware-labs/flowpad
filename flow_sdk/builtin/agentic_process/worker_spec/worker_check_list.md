---
id: e0938eb7-ebd5-57f1-99c6-38627abaddab
---

# Worker Implementation Pre-Development Checklist

This checklist must be completed before implementing a new AgenticProcess
worker. The purpose is to prove the candidate CLI can satisfy FlowPad's worker
driver contract before any development work begins.

Do not write worker code until the critical acceptance gate at the end of this
document is complete. Every item should produce evidence: command output,
captured JSONL, notes from vendor documentation, or a short explanation of the
observed behavior.

Use this document together with `AgenticWorkerSpec.md`. That spec defines what
FlowPad needs; this checklist defines how an agent validates a concrete vendor
before implementation.

## Status Legend

- `Supported`: verified directly with evidence.
- `Partial`: available, but needs an adapter or workaround.
- `Unsupported`: not available and no viable workaround is known.
- `Unknown`: not yet proven. Treat as blocking for critical checks.
- `N/A`: not required for this worker or execution mode.

## Evidence Packet

Before starting, create a short research packet for the candidate worker:

- [ ] Candidate worker name:
- [ ] Vendor/product name:
- [ ] Executable name:
- [ ] Minimum CLI version tested:
- [ ] Install source:
- [ ] Authentication mechanism:
- [ ] Vendor documentation links:
- [ ] Local OS/shell used for validation:
- [ ] Test workspace path:
- [ ] Date of validation:

For every command below, record:

- [ ] Command:
- [ ] Exit code:
- [ ] Stdout sample:
- [ ] Stderr sample:
- [ ] Result: Supported / Partial / Unsupported / Unknown / N/A
- [ ] Follow-up:

## 1. Vendor CLI Discovery

Goal: prove the CLI can be found, invoked, versioned, and diagnosed before any
FlowPad integration code is written.

- [ ] Confirm executable name.
- [ ] Confirm binary is discoverable from Python with `shutil.which("<binary>")`.
- [ ] Run `<binary> --version` and record output.
- [ ] Run `<binary> --help` and record top-level usage.
- [ ] Run command-specific help for headless mode, if separate.
- [ ] Run command-specific help for interactive mode, if separate.
- [ ] Confirm install method and package manager.
- [ ] Confirm login/auth status command, if available.
- [ ] Confirm unauthenticated failure mode is machine-detectable.
- [ ] Confirm missing-binary failure mode is clear enough for a user-facing error.
- [ ] Confirm CLI does not require a TTY for version/help/headless commands.
- [ ] Identify environment variables used by the vendor.
- [ ] Identify configuration directory used by the vendor, and the env var that relocates it.
- [ ] Identify the install channels, which of them auto-update, and how to pin a
      version or turn updates off on an unattended box.
- [ ] Identify a read-only diagnostics command (install / health check), if any.
- [ ] Take every name and value list below (flags, modes, effort levels, tools, hook
      events) from the vendor's CURRENT reference, not from memory — vendors rename
      them and the lists grow.

Suggested commands:

```bash
command -v <binary>
<binary> --version
<binary> --help
python -c 'import shutil; print(shutil.which("<binary>"))'
```

Exit criteria:

- [ ] Executable is known.
- [ ] Version is known.
- [ ] Auth failure behavior is known.
- [ ] Basic invocation does not block.

## 2. Headless Mode Validation

Goal: prove the worker can run a full prompt turn without a PTY or interactive
input.

- [ ] Identify the documented headless, print, exec, programmatic, or one-shot mode.
- [ ] Validate a minimal prompt returns a useful answer.
- [ ] Validate prompt passed as a CLI argument.
- [ ] Validate prompt passed through stdin, if supported.
- [ ] Prefer stdin if both argument and stdin modes work.
- [ ] Confirm process exits after one complete turn, and how long it may linger for
      background work after the turn ends (and the knob that bounds the wait).
- [ ] Confirm non-interactive mode works without a TTY.
- [ ] Confirm command respects subprocess `cwd`.
- [ ] Confirm command works from a git repo.
- [ ] Confirm command works from a non-git temp directory, or document required repo checks.
- [ ] Confirm command can complete a multi-step task with tool calls in one invocation.
- [ ] Confirm command does not pause for user approval when configured for bypass mode,
      and list what still asks or denies under bypass (deny/ask rules, hooks, protected paths).
- [ ] Identify the permission mode a headless run starts in when none is named — a
      vendor may DENY an approval-needing call rather than prompt.
- [ ] Validate a structured multi-turn stdin channel (a stream of JSON user messages), if supported.
- [ ] Identify run caps (max turns, max budget) and the terminal signal each one produces.
- [ ] Identify structured final output (a JSON-schema flag) and how its absence is signalled.
- [ ] Confirm timeout behavior when model/API is unavailable.

Suggested prompts:

```text
Say hello in one sentence.
Create a file named worker_probe.txt containing "ok", then report done.
Run a harmless command that prints the current directory, then summarize it.
```

Exit criteria:

- [ ] Headless command is known.
- [ ] Prompt input channel is known.
- [ ] Full turn completion is proven.
- [ ] Any required non-interactive permission flags are known.

## 3. JSON Stream Validation

Goal: prove FlowPad can consume the worker output as a live structured stream.

- [ ] Identify JSON/JSONL/stream-json flag.
- [ ] Confirm stdout contains newline-delimited JSON events.
- [ ] Confirm stderr is separate from structured stdout events.
- [ ] Confirm each stdout line is valid UTF-8.
- [ ] Confirm each stdout line parses as a single JSON object.
- [ ] Confirm stream emits events before final completion, not only one final blob.
- [ ] Confirm long assistant output is streamed incrementally, if supported.
- [ ] Confirm tool-call events appear in stdout.
- [ ] Confirm tool-result events appear in stdout.
- [ ] Confirm terminal success event appears in stdout.
- [ ] Confirm terminal error event appears in stdout or stderr with parseable signal.
- [ ] Confirm interrupted/cancelled event appears when process is terminated.
- [ ] Confirm rate-limit/API-error events appear, or mark unsupported.
- [ ] Confirm unknown or diagnostic JSON events can be ignored safely.
- [ ] Confirm whether events can PRECEDE the session/init event (plugin install, hook events).
- [ ] Confirm whether more than one terminal event can appear in one invocation
      (background work starting another turn) — find terminal events by type, never
      as "the last line".
- [ ] Confirm permission-denial events: per call, and summarised on the terminal event.
- [ ] Confirm retry events carry the attempt, the delay and an error category
      (rate limit, overloaded, billing, authentication).
- [ ] Confirm context-compaction boundary events.
- [ ] Confirm sub-agent output is attributed (a parent tool-call id) and whether
      sub-agent text is forwarded by default.
- [ ] Confirm partial-message (token delta) events, their flag, and how a cut stream ends.

Capture required fixtures:

- [ ] `hello.jsonl`: minimal assistant response.
- [ ] `tool_use.jsonl`: at least one tool call and tool result.
- [ ] `error.jsonl`: invalid prompt, auth failure, model error, or forced command error.
- [ ] `cancel.jsonl`: process interrupted mid-turn.
- [ ] `denied.jsonl`: a tool call refused by the permission mode in a headless run.
- [ ] `long_stream.jsonl`: enough output to prove streaming behavior.

Validation commands:

```bash
<binary> <headless-json-flags> <prompt-args> > hello.jsonl 2> hello.stderr
python -m json.tool hello.jsonl
```

If `python -m json.tool` is not suitable for JSONL, validate line by line:

```bash
python -c 'import json,sys; [json.loads(line) for line in open(sys.argv[1], encoding="utf-8") if line.strip()]' hello.jsonl
```

Exit criteria:

- [ ] JSONL is line-parseable while the process is live.
- [ ] Required fixture files are captured.
- [ ] Stream terminal behavior is known.

## 4. JSON Schema Analysis

Goal: map vendor event shapes to FlowPad's parser and live `FlowData` model
before writing parser code.

For every captured event family, record one representative JSON object.

- [ ] Identify event discriminator field, usually `type`.
- [ ] Identify session/thread/conversation id field.
- [ ] Identify first event that carries session id.
- [ ] Identify per-event id field.
- [ ] Define fallback id if the vendor lacks per-event ids.
- [ ] Identify timestamp field and timezone format.
- [ ] Identify parent id or causality field, if available.
- [ ] Identify assistant text event.
- [ ] Identify assistant reasoning/thinking event, if available.
- [ ] Identify user prompt event, if available.
- [ ] Identify tool-call start event.
- [ ] Identify tool-call arguments payload.
- [ ] Identify tool-call id/call id.
- [ ] Identify tool-running/progress event, if available.
- [ ] Identify tool-result event.
- [ ] Identify tool-result error flag or exit code.
- [ ] Identify terminal success event.
- [ ] Identify terminal error event.
- [ ] Identify interrupted/cancelled event.
- [ ] Identify API/rate-limit/retry event, if available.
- [ ] Identify token usage event or payload.
- [ ] Identify model id field.
- [ ] Identify cost fields, if available.
- [ ] Identify the terminal event's subtypes (success, max turns, budget, execution error).
- [ ] Identify a capability list on the init event, if the vendor publishes one.
- [ ] Identify unsupported or opaque event families.

Required schema table:

| FlowPad need | Vendor field/event | Fixture | Status | Notes |
| --- | --- | --- | --- | --- |
| Session id |  |  | Unknown |  |
| Event id |  |  | Unknown |  |
| Timestamp |  |  | Unknown |  |
| Assistant text |  |  | Unknown |  |
| Reasoning |  |  | Unknown |  |
| Tool call |  |  | Unknown |  |
| Tool result |  |  | Unknown |  |
| Terminal success |  |  | Unknown |  |
| Terminal error |  |  | Unknown |  |
| Permission denial |  |  | Unknown |  |
| Sub-agent attribution |  |  | Unknown |  |
| Token usage |  |  | Unknown |  |
| Model id |  |  | Unknown |  |

Exit criteria:

- [ ] Parser discriminator is known.
- [ ] All critical event categories are mapped or explicitly unsupported.
- [ ] Fixture coverage is sufficient for unit tests.

## 5. Transcript Storage Validation

Goal: decide whether FlowPad should rely on vendor-managed transcripts, a
process-local transcript, or both.

- [ ] Determine whether vendor writes an on-disk transcript.
- [ ] Determine transcript root directory.
- [ ] Determine transcript filename pattern.
- [ ] Determine whether transcript path can be resolved from session id alone.
- [ ] Determine whether the vendor documents the transcript format as STABLE; if it
      does not, the stdout stream is the contract and the file is a fallback.
- [ ] Determine the transcript retention / cleanup period and its setting.
- [ ] Determine whether the transcript moves when the working directory changes
      mid-session (a `cd`, a worktree).
- [ ] Determine how compaction appears in the transcript and whether the full
      history stays on disk.
- [ ] Determine where sub-agent transcripts are written.
- [ ] Determine whether `cwd` is part of transcript lookup.
- [ ] Determine whether transcript is append-only.
- [ ] Determine whether transcript is tail-readable while the worker is live.
- [ ] Determine whether the vendor rewrites prior lines.
- [ ] Determine whether transcript file mtime updates on append.
- [ ] Determine whether an ephemeral/no-persist mode exists.
- [ ] Determine whether persistent vendor sessions proliferate in headless mode.
- [ ] Decide canonical FlowPad transcript strategy.
- [ ] If process-local transcript is needed, define path name.
- [ ] If vendor transcript fallback is needed, define lookup strategy.

Decision:

- [ ] Use process-local transcript only.
- [ ] Use vendor transcript only.
- [ ] Use process-local transcript first, vendor transcript fallback.
- [ ] Other:

Exit criteria:

- [ ] TranscriptDescriptor strategy is known.
- [ ] Tail-read strategy is known.
- [ ] History replay source is known.

## 6. Session Lifecycle Validation

Goal: prove FlowPad can create, persist, resume, cancel, and restart sessions.

- [ ] Validate new session creation.
- [ ] Capture session id before first assistant output, if possible.
- [ ] If session id is delayed, define when it becomes available.
- [ ] Validate explicit `--session-id` or equivalent, if available, and its constraints (a UUID).
- [ ] Validate resume by session id.
- [ ] Validate continue latest session, if available, and whether headless-created
      sessions are included in "latest".
- [ ] Identify which launch options a resume restores and which must be passed
      again (extra dirs, MCP config, settings, tool lists, system prompt).
- [ ] Validate fork/branch from existing session, if available.
- [ ] Validate cancellation with SIGINT — a vendor may end the turn cleanly on
      SIGINT and record nothing on SIGTERM.
- [ ] Validate cancellation with SIGTERM.
- [ ] Validate cancellation with SIGKILL fallback.
- [ ] Validate what the stream and the transcript contain after each signal: an
      interrupted marker, or an unfinished turn with no terminal event.
- [ ] Identify background / detached session commands, if any, and where their state lives.
- [ ] Validate worker exit code on success.
- [ ] Validate worker exit code on model/API error.
- [ ] Validate worker exit code on user cancellation.
- [ ] Validate visible PTY restart behavior, if interactive mode is supported.

Exit criteria:

- [ ] Session id source is known.
- [ ] Resume support is known.
- [ ] Cancel behavior is known.
- [ ] Unsupported lifecycle features are documented.

## 7. CLI Option Mapping

Goal: map FlowPad's generic context to vendor CLI flags or documented
workarounds.

- [ ] Map executable argv head.
- [ ] Map workdir flag or subprocess `cwd` behavior.
- [ ] Map prompt argument or stdin prompt.
- [ ] Map model flag.
- [ ] Map reasoning effort flag or config.
- [ ] Map permission mode.
- [ ] Map full bypass / yolo mode.
- [ ] Map safer approval modes, if available.
- [ ] Map add-dir / extra workspace directories.
- [ ] Map environment variable passthrough.
- [ ] Map env vars that must be stripped or overwritten.
- [ ] Map debug/verbose flags.
- [ ] Map JSON stream flag.
- [ ] Map no-persist/ephemeral flag.
- [ ] Map the system prompt: append, replace, and from-file forms.
- [ ] Map tool allow / deny lists.
- [ ] Map the settings-injection flag and which setting sources a run loads.
- [ ] Map a minimal mode that skips project config discovery, if any.
- [ ] Confirm whether a worktree flag changes the working directory.
- [ ] Map resume flag.
- [ ] Map fork flag, if available.
- [ ] Confirm flag ordering constraints.
- [ ] Confirm `--` separator requirement, if any.
- [ ] Confirm shell-string command and argv+env command can be rendered consistently.
- [ ] Identify any flag whose value is structured (JSON or TOML) and confirm it
      can be emitted as ONE raw argv value — quoting belongs to shell rendering,
      never to the value builder (`cli_serialization.py`).

Required mapping table:

| FlowPad option | Vendor flag/behavior | Required | Status | Notes |
| --- | --- | --- | --- | --- |
| `workdir` |  | Yes | Unknown |  |
| `env_vars` |  | Yes | Unknown |  |
| `model` |  | Yes | Unknown |  |
| `permission_mode` |  | Yes | Unknown |  |
| `add_dirs` |  | Yes | Unknown |  |
| `session_id` |  | Yes | Unknown |  |
| `resume_session_id` |  | Yes | Unknown |  |
| `effort` |  | Optional | Unknown |  |
| `mcp_config` |  | Optional | Unknown |  |
| `system_prompt` |  | Optional | Unknown |  |
| `fork_session` |  | Optional | Unknown |  |

Exit criteria:

- [ ] Headless argv shape is known.
- [ ] Interactive argv shape is known or marked unsupported.
- [ ] Serialization requirements for `AgentOptions` are known.

## 8. FlowData Parser Feasibility

Goal: prove vendor events can be converted to FlowPad live events and history
entries.

- [ ] Map assistant message to `FlowElementType.CHAT`.
- [ ] Map user message to `FlowElementType.USER_MESSAGE`.
- [ ] Map reasoning/thinking to the existing reasoning representation.
- [ ] Map tool dispatch to `FlowElementType.TOOL_CALL`.
- [ ] Map tool output to `FlowElementType.TOOL_RESULT`.
- [ ] Map progress/diagnostic events to `FlowElementType.STATUS`.
- [ ] Map terminal success to `FlowElementType.RESULT` plus final end frame.
- [ ] Map terminal error to `FlowElementType.ERROR` plus final end frame.
- [ ] Define `ProcessEntry` ids.
- [ ] Define dedup keys for repeated or snapshot events.
- [ ] Define ordering when timestamps are missing.
- [ ] Define parser fallback for unknown event types.
- [ ] Confirm parser can operate line by line for live streaming.
- [ ] Confirm parser can replay full transcript for history.
- [ ] Confirm no event family must buffer the entire transcript.

Exit criteria:

- [ ] Live stream conversion is feasible.
- [ ] History replay conversion is feasible.
- [ ] Unknown events will not crash parsing.

## 9. WorkerStatus Mapping

Goal: define `tail_status(path)` before implementation.

Map vendor transcript evidence to every canonical status:

| WorkerStatus | Vendor evidence | Required | Status | Notes |
| --- | --- | --- | --- | --- |
| `INITIALIZING` |  | Yes | Unknown |  |
| `WAITING` |  | Yes | Unknown |  |
| `THINKING` |  | Yes | Unknown |  |
| `TOOL_CALL` |  | Yes | Unknown |  |
| `TOOL_RUNNING` |  | Yes | Unknown |  |
| `API_ERROR` |  | Optional | Unknown |  |
| `COMPLETE` |  | Yes | Unknown |  |
| `ERROR` |  | Yes | Unknown |  |
| `INTERRUPTED` |  | Yes | Unknown |  |
| `INACTIVE` | mtime stale fallback | Yes | Unknown |  |
| `API_TIMEOUT` |  | Optional | Unknown |  |
| `UNKNOWN` | parseable but unmapped active tail | Yes | Unknown |  |

Validation requirements:

- [ ] Terminal success beats stale mtime.
- [ ] Terminal error beats stale mtime.
- [ ] Interrupted beats stale mtime.
- [ ] Non-terminal stale transcript becomes `INACTIVE`.
- [ ] Missing transcript becomes `INITIALIZING`.
- [ ] Empty transcript becomes `INITIALIZING`.
- [ ] Parseable unknown active tail becomes `UNKNOWN`.
- [ ] Tool call without result becomes `TOOL_CALL` or `TOOL_RUNNING`.
- [ ] Tool result without terminal event does not falsely become `COMPLETE`.

Exit criteria:

- [ ] Status mapping is complete enough for UI readiness.
- [ ] Stale/dead worker handling is defined.

## 10. History and Transcript Analyzer

Goal: prove stored transcripts can become durable session history.

- [ ] Choose worker type string.
- [ ] Choose transcript format enum name.
- [ ] Decide whether one parser handles stream and persisted transcript formats.
- [ ] Decide whether separate stream and rollout parsers are needed.
- [ ] Confirm history loader can find process-local transcript.
- [ ] Confirm history loader can find vendor transcript fallback, if used.
- [ ] Confirm token usage maps to `RunUsage` or transcript usage entries.
- [ ] Confirm model id maps to pricing.
- [ ] Identify pricing table source.
- [ ] Define fallback pricing behavior for unknown models.
- [ ] Determine whether the vendor reports its own cost figure and whether it is a
      list-price estimate; rely on token counts, not on that figure.
- [ ] Confirm transcript route can parse this worker type.
- [ ] Confirm transcript streamer can infer or receive this worker type.
- [ ] Confirm search/indexing expectations for session records, if applicable.

Exit criteria:

- [ ] Transcript analyzer strategy is known.
- [ ] Usage/cost limitations are documented.
- [ ] API transcript compatibility is known.

## 11. Interactive PTY Mode Validation

Goal: determine whether visible terminal mode can be supported.

- [ ] Validate bare interactive command starts in a PTY.
- [ ] Validate interactive command can accept initial prompt, if supported.
- [ ] Validate interactive command respects workdir.
- [ ] Validate interactive command supports model flag.
- [ ] Validate interactive command supports permission flags.
- [ ] Validate interactive command supports add-dir flags.
- [ ] Validate interactive command can resume a session.
- [ ] Validate worker PID/name detection.
- [ ] Validate process exits cleanly on terminal close.
- [ ] Validate restart reuses or resumes expected session.
- [ ] Validate transcript is discoverable after visible launch.
- [ ] Determine whether a pasted prompt ending in `\r` self-submits, or needs a
      discrete Enter (`pty_submits_on_paste`).
- [ ] Capture the exact composer-ready line printed when input is accepted
      (`pty_composer_ready_pattern`), from ANSI-stripped output.
- [ ] Enumerate blocking boot interstitials (directory trust, login, migration,
      update prompts) and how to suppress each.
- [ ] Mark interactive mode unsupported if vendor is headless-only.

Exit criteria:

- [ ] Interactive support is proven or explicitly out of scope.
- [ ] PTY argv shape is known if supported.
- [ ] Prompt-delivery timing is grounded in an observed marker, not a sleep.

## 12. Embedded Sub-Agents and Context Injection

Goal: prove FlowPad context can be delivered to the worker.

- [ ] Determine whether vendor supports native sub-agents.
- [ ] Determine whether vendor supports skills or custom instructions.
- [ ] Determine whether vendor discovers mounted directories, PER ARTIFACT TYPE
      (skills, agents, commands, instruction files) — vendor pages can disagree
      with each other and with behaviour, so test each one.
- [ ] List the instruction files the vendor reads on its own (its own file, another
      vendor's such as `AGENTS.md`, rules directories, imports) and confirm a file
      FlowPad writes for a different vendor in the same tree is not picked up twice.
- [ ] Determine whether unknown frontmatter keys in a generated agent or skill file
      are dropped silently.
- [ ] MCP servers: config sources and their precedence, the config flag and strict
      mode, tool naming, and whether project-level servers load without a prompt in
      headless mode.
- [ ] Determine whether a user-enabled plugin or extension loads into worker sessions.
- [ ] Pin experimental multi-agent / team features off.
- [ ] Record the names of the vendor's task, todo, plan and sub-agent tools, and any
      alias an old name survives under.
- [ ] Determine whether process `add_dirs` are visible in headless mode.
- [ ] Determine whether process `add_dirs` are visible in interactive mode.
- [ ] Confirm generated process instruction assets are created under `<record_dir>/execution/assets`.
- [ ] Confirm the worker consumes its driver-projected prompt / discovery files as expected.
- [ ] Confirm embedded sub-agent specs are delivered through instruction assets, not prompt inlining.
- [ ] Confirm prompt composition preserves the original user instruction unchanged.
- [ ] Confirm large embedded sub-agent specs fit the worker's instruction sink.
- [ ] Confirm process-local assets are accessible.
- [ ] Confirm environment variables are visible to tools.
- [ ] Confirm project/workspace metadata can be injected safely.

Exit criteria:

- [ ] Agent/context injection strategy is known.
- [ ] MCP delivery is proven or declared unsupported.
- [ ] Unsupported native agent features have a documented workaround or are out of scope.

## 13. Security and Permissions

Goal: document safety implications before wiring the worker into FlowPad.

- [ ] Document default permission behavior.
- [ ] Document full bypass behavior and exact flag.
- [ ] Document narrower allow-list modes, if available.
- [ ] Document every permission mode, including any that decides by itself and any
      that denies instead of prompting.
- [ ] Document when bypass is REFUSED (a policy, the user it runs as) and how that
      failure shows.
- [ ] Sandbox: on or off by default, how it is enabled, which tools it wraps, what
      it leaves readable, and what happens where it is unavailable.
- [ ] Directory trust in headless mode: what project config still acts in an
      untrusted folder (hooks, env, MCP servers) and how to restrict setting sources.
- [ ] Confirm whether sub-agents inherit the parent's permission mode.
- [ ] Confirm whether tool execution prompts can block headless mode.
- [ ] Confirm network access behavior.
- [ ] Confirm file write scope behavior.
- [ ] Confirm shell command scope behavior.
- [ ] Confirm secrets/env vars are not printed into JSONL by default.
- [ ] Confirm prompts are not exposed in `ps` when stdin mode is used.
- [ ] Confirm vendor config directory does not need repo writes.
- [ ] Confirm workspace boundary behavior.
- [ ] Identify any destructive default behavior.

Exit criteria:

- [ ] Permission model is documented.
- [ ] Required bypass mode is explicit.
- [ ] Security risks are known before implementation.

## 14. Failure Mode Validation

Goal: make failure behavior predictable for user-facing errors and tests.

- [ ] Missing binary.
- [ ] Unauthenticated user.
- [ ] Expired token.
- [ ] Unsupported model.
- [ ] Invalid flag.
- [ ] Invalid workdir.
- [ ] Permission denied on file write.
- [ ] Tool command failure.
- [ ] Tool call denied by the permission mode.
- [ ] Bypass mode refused by policy.
- [ ] Run cap reached (max turns, max budget).
- [ ] Network/API failure.
- [ ] Rate limit.
- [ ] Context length exceeded.
- [ ] Process timeout.
- [ ] Process killed by SIGTERM.
- [ ] Process killed by SIGKILL.
- [ ] Malformed JSON line.
- [ ] Non-JSON stderr warning.

For each failure:

- [ ] Exit code:
- [ ] Stdout shape:
- [ ] Stderr shape:
- [ ] Transcript tail:
- [ ] Desired `WorkerStatus`:
- [ ] Desired user-facing message:

Exit criteria:

- [ ] Critical failure modes have fixture evidence.
- [ ] Worker can emit a final end frame on failure.

## 15. Test Fixture Requirements

Goal: collect enough vendor evidence to write deterministic tests without
calling the real CLI.

Required fixtures:

- [ ] Minimal success JSONL.
- [ ] Tool call and tool result JSONL.
- [ ] Multi-step tool loop JSONL.
- [ ] Terminal error JSONL.
- [ ] Interrupted JSONL.
- [ ] Unknown event JSONL.
- [ ] Usage/cost JSONL, if available.
- [ ] Resume session JSONL.
- [ ] Visible/interactive transcript sample, if supported.

Each fixture must include:

- [ ] Original command used to capture it.
- [ ] CLI version.
- [ ] Redaction notes.
- [ ] Expected parsed entries.
- [ ] Expected final `WorkerStatus`.

Exit criteria:

- [ ] Fixture set is enough for parser, status, and stream-worker tests.
- [ ] Sensitive data has been redacted without changing schema.

## 16. Registration Surfaces

Goal: list every registry the worker name must appear in, so nothing falls back
silently. Each item is a table row in FlowPad code, not vendor behavior — see
`AgenticWorkerSpec.md` §10 for the file for each.

- [ ] A `Vendor` row in `VENDORS` (`flowpad_types/vendors.py`) — THE registration. Driver
      resolution, aliases, the capability-runner loop, placement and the transcript path
      sniff all derive from it; there is no `get_driver` registry or `factory()` key to edit.
- [ ] The declared facts are set honestly: `hidden`, `bootstrap`, `interactive`,
      `python_module` + `python_requires`, `transcript_stems` (required when `dot_dir` is None).
- [ ] `cli_drivers/<key>/driver.py` exports `DRIVER`; `cli_drivers/<key>/cli.py` exports
      `AGENT_OPTIONS` — the two module-level aliases ARE the handshake.
- [ ] Worker type added to both `WorkerType` enums (`test_vendors_table.py` keeps them in step).
- [ ] Capability kind and `CapabilitySpec` (the runner itself is built by the `VENDORS` loop).
- [ ] Model tier map (`sm`/`md`/`lg` → concrete models or vendor auto/no flag).
- [ ] `ApiAuthSpec` + `_SPECS` row with three DISTINCT tier slugs; `_<vendor>_hub_binding` if a
      hub `LLMEndpoint` can fund it; `has_device_login=False` if it has no account of its own.
- [ ] `TranscriptFormat` member(s) — one per canonical shape, plus the stdout tee.
- [ ] Transcript parser module and its `_REGISTRY` / `_BY_FORMAT` rows.
- [ ] Transcript resolver branch (only when the vendor has per-session files to resolve).
- [ ] Pricing module and dispatcher row — OPTIONAL (empty `model_prefixes` = the claude table).
- [ ] Session `EntityType`, `TypeInfo`, indexer function — ONLY for per-session files; a
      store-backed vendor sets `session_entity_type=None`.
- [ ] `Vendor.harness` names the placement convention the vendor reads.
- [ ] `InstanceSettings` paths for the vendor's home/session/config — a store of OURS lives
      under `instance_dir` (sandboxed by construction) and needs no redirect env var.
- [ ] Every capability the vendor lacks is DECLARED unsupported (see the spec's §0), and the
      vendor has joined the contract tests listed there.

Exit criteria:

- [ ] Every registry above has a row for this worker.
- [ ] No `if worker_type == ...` branch was added to `agentic_process.py`.

## 17. Authentication and Installation

Goal: prove FlowPad can detect, install-check, and log in this CLI without
guessing.

- [ ] Confirm the executable is discoverable and record its bin folder — or, for a harness
      that is a Python package, that its distributions are readable from package metadata
      and its `--version` answers WITHOUT importing the engine (the probe budget is 5s).
- [ ] Confirm the CLI runs with a PATH that does NOT include the user's shell
      profile (workers do not inherit nvm shims).
- [ ] Identify the auth-state command and whether its exit code is meaningful.
- [ ] Confirm "cannot determine" is distinguishable from "logged out".
- [ ] Record whether the probe can be `verified` (vendor-confirmed) or heuristic.
- [ ] Confirm the probe completes within the 5s budget.
- [ ] Identify the login command and whether it is a device flow or paste-back.
- [ ] Capture the exact stdout lines carrying the verification URL and code.
- [ ] Confirm login can be driven non-interactively enough to script.
- [ ] Identify env-var overrides for base URL, API key, and model slug.
- [ ] Record the credential PRECEDENCE order — a stray key in the environment can
      silently override the login.
- [ ] Identify a long-lived token for unattended use and how its expiry shows.
- [ ] Identify provider switches (cloud backends) and their project / region variables.
- [ ] Record the model resolution order (flag, env, settings) and whether aliases
      are moving targets or fall back silently when a pin is unavailable.
- [ ] Record the settings scopes and their precedence, and what a project file may not set.
- [ ] Identify the variables for an unattended run (non-essential traffic, telemetry,
      auto-update) and how each reads its value (some treat ANY value as on).
- [ ] Identify proxy and CA-certificate variables.
- [ ] Confirm a missing API key fails fast rather than falling back to a login prompt.
- [ ] Identify which credentials live in the OS credential store vs. on disk.

Exit criteria:

- [ ] Install detection is proven.
- [ ] Login state is machine-detectable.
- [ ] Login flow is classified (device / paste-back / manual only).
- [ ] API-key mode is proven or explicitly out of scope.

## 18. Presentation and Naming

Goal: make the worker visually and verbally distinct before it ships.

- [ ] Source a monochrome-able vendor mark that reads at 12–16 px.
- [ ] Produce the fresh icon component.
- [ ] Produce the restored-session icon variant.
- [ ] Register both in the process-icon map.
- [ ] Add the terminal-strip provider entry (icon, color class, label).
- [ ] Register the entity icon name on the session `TypeInfo`.
- [ ] Confirm no glyph is hardcoded at a call site.
- [ ] Choose the capability-card icon and homepage URL.
- [ ] Check every new noun against `docs/glossary.md`.
- [ ] Confirm the display name matches the vendor's own product name.

Exit criteria:

- [ ] Icons resolve in all three surfaces without falling back to generic.
- [ ] Names do not collide with taken vocabulary.

## 19. Agent Hooks

Goal: prove FlowPad can observe and gate the worker's tool calls, or declare that
it cannot. See `AgenticWorkerSpec.md` §7.

- [ ] Determine whether the vendor supports hooks at all; if not, declare it
      (`supports_process_hooks = False`) and skip the rest.
- [ ] List the hook events.
- [ ] List the handler types (command, HTTP, prompt, others).
- [ ] List the config locations and pick one FlowPad can write per process, outside
      the user's home.
- [ ] Capture the payload a hook receives: session id, cwd, tool name and input,
      and sub-agent attribution.
- [ ] Record the exit codes and the JSON decisions (allow, deny, ask, updated input,
      added context) and any deprecated form.
- [ ] Record matcher syntax, including how MCP tools are named.
- [ ] Record the timeout per handler type and whether async hooks exist.
- [ ] Confirm which hooks fire in a headless run and which managed switches disable
      them (directory trust is §13).
- [ ] Confirm whether hook commands run outside the vendor's sandbox.

Exit criteria:

- [ ] Hook support is proven or declared unsupported.
- [ ] The events FlowPad needs (tool start, tool end, turn end) are mapped.

## 20. Implementation Readiness Summary

Complete this summary before opening any implementation task.

- [ ] Worker type string:
- [ ] Executable:
- [ ] Minimum supported CLI version:
- [ ] Headless command:
- [ ] Interactive command:
- [ ] Prompt input channel:
- [ ] JSON stream flag:
- [ ] Transcript strategy:
- [ ] Session id source:
- [ ] Resume strategy:
- [ ] Cancel strategy:
- [ ] Parser strategy:
- [ ] Status strategy:
- [ ] History strategy:
- [ ] Usage/cost strategy:
- [ ] Permission strategy:
- [ ] Embedded sub-agent strategy:
- [ ] Hook strategy:
- [ ] MCP strategy:
- [ ] Unsupported features:
- [ ] Required implementation files:
- [ ] Required tests:
- [ ] Open risks:

## 21. Critical Acceptance Gate

Development may start only when every critical item below is `Supported` or
`Partial` with a documented workaround.

- [ ] Executable discovery.
- [ ] Authentication detection.
- [ ] Headless non-interactive mode.
- [ ] Prompt input channel.
- [ ] JSONL or stream-JSON output.
- [ ] Live line-by-line parsing.
- [ ] Session id capture or deterministic fallback.
- [ ] Terminal success signal.
- [ ] Terminal error signal.
- [ ] Tool-call signal.
- [ ] Tool-result signal.
- [ ] Transcript strategy.
- [ ] History replay strategy.
- [ ] `WorkerStatus.COMPLETE` mapping.
- [ ] `WorkerStatus.ERROR` mapping.
- [ ] `WorkerStatus.INTERRUPTED` mapping.
- [ ] `WorkerStatus.INACTIVE` stale mapping.
- [ ] Cancellation behavior.
- [ ] Permission bypass or non-blocking approval strategy.
- [ ] Test fixtures captured.
- [ ] Install/auth detection wired (§17) — a worker that cannot report "not
      installed" or "logged out" fails opaquely at spawn time.

Stop conditions:

- [ ] Stop if JSON schema is unknown.
- [ ] Stop if headless mode cannot complete a full turn without user input.
- [ ] Stop if there is no terminal completion signal.
- [ ] Stop if tool calls cannot be paired with tool results.
- [ ] Stop if no transcript or process-local transcript strategy is possible.
- [ ] Stop if permission prompts can neither be disabled nor turned into denials for headless execution.

Final sign-off:

- [ ] Checklist owner:
- [ ] Review date:
- [ ] Decision: Ready / Not Ready
- [ ] If not ready, blocking items:

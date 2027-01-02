---
id: 63f697dd-b987-4ff5-94e2-cd42496559b5
---

# Live Sessions — unified prompt sessions (delivery ledger)

> **This document is the delivery ledger.** The design rationale, diagrams and
> mockups live on the design page *Unified Prompt Sessions* (Claude artifact,
> 2026-09-06); this file tracks WHAT is built, phase by phase, with a dated Log
> entry appended as each phase lands. Statuses: `☐ planned · ▶ in progress · ✅ done`.

**The decision (2026-09-06):** there is ONE way to run a prompt on a
collaborator's machine, and it is a session.

1. **Every prompt request is a session turn, and a conversation holds ONE open
   session per guest** (amended 2026-10-05; per guest 2026-11-10). A prompt sent
   from the conversation composer joins the sender's open session
   (`RemoteWorkerSession.open_for_conversation(conversation, guest)`: newest not
   ENDED/DECLINED) — queued while it is PENDING, run in order once approved, run
   again after an ERROR. Only when there is none does it start a new session whose
   `starting_message_id` is that message. Another member's prompt never joins it,
   even stamped with its id: it opens that member's own session, which waits for
   its own Approve, and a session's turns are only its guest's and its host's. The host's worker stays one
   headless `AgenticProcess` per (conversation, host).
2. **A session is ONE line in the conversation** (amended 2026-10-05):
   `Live session · <other side>` and its status — awaiting / Approve·Decline
   for the host (once) / connected with `N messages`, the time since approval
   and a red Disconnect (either side) / ended. The whole line opens the session
   view; the opening prompt (or request) is not drawn as a bubble.
   **The composer's live-session icon opens the session** — it is not a typing
   mode: `POST conversation/<id>/live-session` answers the open session, or
   starts one (guest row PENDING + a `requested` SESSION_EVENT whose carrier
   holds `session_start` and the snapshot — the host's mirror materializes
   PENDING from it and is notified like an opening prompt; that line is the
   session's `starting_message_id`). The guest lands in the session view with
   the cursor in a terminal-style `❯` input; prompts are typed there.
   **Where it runs** is decided once, at Approve, by the rule every start uses
   ([Starting work on an item](../interface/agentic-process.md#starting-work-on-an-item))
   and kept on the row. With no project for the conversation, Approve answers
   `needs_project`, approves nothing, and the host is asked. Their
   **"Run (Skip project)"** (`skip_project: true`) runs the session in the
   instance's one temp folder, `<instance_dir>/live-session-scratch` (host-only
   `workdir`; protected, so no Project is minted; never machine-wide). That
   folder is never used without the host saying so.
3. **Follow-up prompts never render in the main thread** — only in the session
   view (`/dock/live_session/<id>`).
4. **Replies never render in the main thread** either, including review drafts.
5. **A plain prompt is a prompt request** (amended 2026-11-04). A prompt sent when
   the conversation has no open LIVE session opens a session with
   `prompt_limit = 1`. It is shown as `Prompt request · <other side>` under the
   sender's message (text + prompt stay visible): the host answers **Run & Update
   <guest>** (`reply_policy=auto`, then approve) / **Run** (`review`: the answer stays
   a host draft, marked "not sent to <guest>" on the card, until **Send now** there or
   Send in the session view) / **Decline**; while it runs the guest has Open / Cancel; when done
   the guest sees the update under the row. The host counts answered turns in
   `prompts_used` and, once the limit is reached and the reply has gone out, ends
   the session (`end("ended")`, as Disconnect) — approving one prompt never leaves
   the machine open to the next. A prompt request is never joined
   (`open_for_conversation` returns live sessions only); the live-session button
   opens `prompt_limit = None` — no limit, unchanged.

6. **A session runs the kinds of turn its host approved** (2026-11-25). A turn is a
   `TurnKind`: `prompt` (the host's worker answers — it spends the host's LLM tokens),
   `command` (a shell command in the session's folder) or `control` (a script in the
   host's open Flowpad tab, with the SDK). The last two need no LLM on the host, which is
   what makes a machine with no tokens diagnosable. The guest asks for kinds
   (`requested_turn_kinds`, all three by default), the request line shows a tick per
   kind, and Approve keeps what stays ticked (`turn_kinds`) for that session only. A
   prompt request is always its one prompt.
   - **On the wire:** the text to run is the turn's inline PROMPT attachment; its kind is
     `{"turn": {"kind": "command"}}` on the session carrier, beside `session_start` and
     the snapshot. Absent = a prompt. No hub change.
   - **Refused twice:** the host fails a turn whose kind is not approved, and the SENDER
     refuses to send one the host did not report. A host that predates the field reports
     none, so it is never handed a command to run as a prompt. Approve also stamps
     `host_version`; an approved session without it is an old host, and the sender's refusal
     says so: "<host>'s Flowpad is too old to run a command … ask them to update Flowpad".
   - **Answers:** a command answers `exit <n>` and its output (`run_shell`; killed with its
     process group after `COMMAND_TURN_SECONDS`); a script answers `returned` + its JSON
     value, or `threw` + the error (`notifications/tab_script.py`: `run_script` out,
     `ui_command_result` back). A non-zero exit or a throw is an answer, not a failed
     session. No tab open fails the turn.
   - **Never replayed:** a command or script interrupted by a host restart is reported
     once; only a prompt is given back to the queue.
   - **CLI:** `flow conversation live-session <conv> [--kinds prompt,command]` asks for one;
     `--status` reads your newest one (any state, or `none`) and asks for nothing; `--end` ends the open one;
     `flow conversation send <conv> "<text>" --session <id> --command "<shell>" | --script "<js>"`.
     The assistant's `live-session-helper` skill is the guide for an agent on the guest side.

Session settings live on the session, proposed on the first prompt and editable
in the session view: `reply_policy` = `auto` (default) | `review`. Consent is
per session and only by the host's own click: nothing from another machine
ever starts approved, and approving one session remembers nothing for the next
(the standing grant, `ContactPermission`, was removed 2026-11-10 after a
contact's prompts ran on a host 2 s after arrival with no click).

## The model (normative)

| Field | Writer | Meaning |
|---|---|---|
| `starting_message_id` | guest at send; host fill-only | the main-thread prompt that opened the session |
| `reply_policy` | guest proposes via the start marker; host authoritative | `auto` sends replies; `review` saves a host draft inside the session |
| `status` | host authoritative | `DRAFT → PENDING → IDLE ⇄ RUNNING → ENDED / DECLINED`; `ERROR` returns to IDLE on the next turn |
| `approved_at`, `approved_via` | host | `manual` — the host clicked Approve (the only way) |
| `prompt_limit` | guest proposes via the start marker; host fill-only | `1` = prompt request; `None` = live session (no limit) |
| `prompts_used` | host authoritative | answered turns; a failed turn does not count |
| `requested_turn_kinds` | guest proposes via the start marker; host fill-only | the kinds the guest asked to run; None = prompts only |
| `turn_kinds` | host, at Approve | the kinds this session may run; never taken from a guest's snapshot |
| `approved_here` | host, at Approve | this machine is the one it was approved on, so the only one that runs its turns: not another member's, nor the host's second computer. Never shipped |
| `host_version` | host, at Approve | the host's Flowpad version; None on an approved session = a host that predates turn kinds |
| `host_process_id`, `project_id` | host, never shipped | host-local, excluded from `SNAPSHOT_FIELDS` |

**Wire contract (hub-optional, unchanged):** session state rides the
`remote_worker_session-<id>` TYPE_ID carrier attachment on every session
message; the starting prompt's carrier carries
`prompt_preview = {"session_start": {"reply_policy": …, "prompt_limit": 1}}` (`prompt_limit` only on a prompt request); lifecycle lines
carry `{"live_session_event": …}`. The hub stores and fans out; it never
inspects or approves. The host backend is the trust boundary.

**Who may act:** only the host approves, declines or changes its settings; the host or the guest ends it; anyone else in
the conversation reads it. What this machine already holds decides who the host is, never what a snapshot leaves out.

**The one inbound gate** (`decide_inbound_prompt(status)`):
terminal → ignore; IDLE/RUNNING/ERROR →
run; PENDING/DRAFT/none → park at PENDING until the host approves (the approve
action redrives the queued turns). PENDING never moves straight to RUNNING. The session is resolved-or-minted
BEFORE the gate; an unstamped prompt finds its session by
`starting_message_id == fm.id`, else joins the conversation's open session
(natural-key lookups, never a deterministic id).

**A failed turn is not a session state for the user.** `ERROR` keeps the session
live (the card reads "Live" with a "Last prompt failed" mark). The guest's
**Retry** re-sends the failed prompt into the same session — the follow-up path,
so it is hub-optional like any turn (`failedPromptOf`, `useRetryFailedPrompt`).
Per-turn idempotency stays on `FlowMessage.prompt_auto_handled` (local-only).

**Deleted, not deprecated:** `execute-prompt`, `approve-prompt`,
`save_prompt_response_draft`, `Attachment.proposer_id/approved_by`,
`PermissionAction.EXECUTE_PROMPT/AUTO_REPLY`, the ContactPermission fallthrough,
the Home-feed session-approval card; UI: `ExecutePromptDialog`,
`useApproveAndExecute`, "Start live session", "Suggest prompt",
`LiveSessionGroup`, the per-message Run action.

---

## Phase 1 — Backend model  ✅

`remote_worker_session.py`: `ReplyPolicy`, the four fields, snapshot whitelist,
`decide_inbound_prompt`, `approve()` + `remember_guest()`, `settings` action, `approve {remember}`.
`flow_message.py`: `SESSION_START_MARKER_KEY`,
`data_spec/session_spec.py`: `SessionStartSettings(DataSpec)` (kind `session.start`);
`session_start_settings(fm)`; approval stamps removed. `contact_permission.py`:
single action + legacy read-side mapper.

**Acceptance:** unit tests for FSM, snapshot merge, gate matrix, marker parsing;
`grep -rn "EXECUTE_PROMPT\|AUTO_REPLY\|approved_by\|proposer_id" flow_sdk` empty.

### Log

- 2026-09-06 — `ReplyPolicy`/`ApprovedVia`/`InboundDecision`, four session fields in `SNAPSHOT_FIELDS`, `decide_inbound_prompt`, `approve()` + `remember_guest()`, `settings` action; `SessionStartSettings` (`session.start`) + `session_start_settings()`; `ContactPermission` narrowed to `auto_approve_session` with a read-side legacy mapper; `Attachment.proposer_id/approved_by` and the `merge_hub_payload` override removed. Grep gate clean.

## Phase 2 — Backend engine  ✅

`execute_prompt.py`: `resolve_or_mint_session`, `process_inbound_prompt`,
`run_session_turn` (per-session lock), redrive via the turn runner;
`notification_action.py`: main-thread prompt mints the session and stamps the
start marker, terminal-session follow-ups rejected; `flow_message_action.py`:
draft send uploads the body; `hub_bridge.py` renamed callee.

**Acceptance:** `pytest tests/unit tests/api` green; no `execute-prompt` /
`approve-prompt` / `save-prompt-response-draft` actions registered; ruff clean.

### Log

- 2026-09-06 — `resolve_or_mint_session` (natural-key lookup on `starting_message_id`, uuid4 mint), `process_inbound_prompt` (one gate), `run_session_turn` under a per-session lock, `redrive_session_prompts` as an ORDERED queue drain (every RUN goes through it — a stress run proved the opening prompt could otherwise run after follow-ups, and once even twice); send side mints the session + start marker; draft send uploads the body and advances DRAFT→PENDING; `execute-prompt`/`approve-prompt`/`save-prompt-response-draft` deleted; bridge routes to the gate. `pytest tests/unit tests/api`: 8825 passed (5 unrelated order-dependent failures pass alone).

## Phase 3 — Backend tests  ✅

`test_session_gate.py`, `test_session_actions.py`, `test_run_session_turn.py`,
`test_session_start_marker.py`;
`test_live_session_loop.py` extended with park → approve;
`test_live_session_stress.py` (20 prompts, 2 sessions, fake worker).

**Acceptance:** `pytest tests/hub_tests` green on the local hub with both
identities; stress: one completion per prompt, per-session order, no leakage,
no `database is locked`.

### Log

- 2026-09-06 — `test_session_gate.py` (9), `test_session_actions.py` (7), `test_run_session_turn.py` (4), `test_session_start_marker.py` (6), FSM matrix + snapshot pins, `test_contact_permission.py` rewritten, `test_session_turn_marker_sync.py`; hub loop extended (park → approve, snapshot fields); `test_live_session_stress.py`: 20 prompts / 2 sessions over alice's real WS bridge, standing grant, fake worker — one completion per prompt, per-session order, one host process, no lock errors, settled in ~8 s. `pytest tests/hub_tests` (email files deselected: AgentMail quota): 56 passed, 16 skipped, 0 locks, 117 s. A hub-tier regression surfaced and was root-caused this pass: (a) ~740 accumulated conversations on the shared local-hub account (leaked by prior runs the tier could not reclaim) blew the cold conversation-list budget and the address-book learn — reclaimed to 89 and a per-batch roster memo added so one shared roster is learned once, not per conversation; (b) each test's own event loop closed with detached catch-up/persist tasks still pending, and a task killed inside a writer session never ran its `finally`, stranding its `BEGIN IMMEDIATE` connection until every later writer hit `busy_timeout` → `database is locked` — a hub-tier teardown now cancels pending tasks while the loop is still alive. Stress settled 20 completions in ~10 s, 0 locks. Email files run green (6/7) once an orphaned AgentMail inbox is released; the 7th (`test_an_outsider_emails_the_agent_and_gets_an_answer`) is a pre-existing agent-email-runner gap, unrelated to sessions.

## Phase 4 — SDK + UI  ✅

`anchorSessionItems` + `isSessionFollowUp`; `SessionCard`; composer
"Run on <host>'s machine" pill with reply-policy menu; session view title,
reply-policy select, standing-grant checkbox; deletions above; dedicated tab
per session kept.

**Acceptance:** `tsc --noEmit` clean; `npm run i18n:extract`; no import of
deleted components.

### Log

- 2026-09-06 — `anchorSessionItems`/`isSessionFollowUp`, `useConversationSessions`, `SessionCard` + `session-card-state`, composer "Run on {host}'s machine" pill with reply-policy popover (no client-side minting), session view title/reply-policy/standing grant, review drafts; `ExecutePromptDialog`, `useApproveAndExecute`, `LiveSessionGroup`, `PromptComposerDialog`, `useRemoteWorkerSessionForConversation`, Start button, Suggest prompt, per-message Run action deleted. `tsc` clean, i18n extracted. Also fixed `NewConversationDialog` wiping participants on every project-row update (reset now gated on the open transition).

## Phase 5 — UI tests  ✅

`conversation-session-anchors.test.ts`, `session-card-state.test.ts`,
`session-card.test.tsx`, `composer-session-start.test.ts`,
`send-reply-extras.test.ts`, `live-session-view-header.test.tsx`,
`message-composer-session-toggle.test.tsx`.

**Acceptance:** `npm run test:vitest:unit` green.

### Log

- 2026-09-06 — `conversation-session-anchors` (8), `session-card-state` (11), `session-card` (7), `composer-session-start` (3), `send-reply-extras` (2), `live-session-view-header` (4), `message-composer-session-toggle` (3); registry test rewritten; `npm run test:vitest:unit`: 5042 passed (one pre-existing env failure, `tab-project-cwd-fallback`).

## Phase 6 — Browser, e2e, stress  ✅

Two-instance rig (dev-1 guest, dev-2 host, local hub). Browser walkthrough,
`ui/tests/hub_playwright/live_session_flow.spec.ts`, browser stress (10 rapid
follow-ups + 3 new sessions during a run).

**Acceptance:** every verification row on the design page filled and passing:
unit+api, hub, hub stress, vitest, typecheck, browser, e2e, browser stress.

### Log

- 2026-09-06 (later) — e2e `live_session_flow.spec.ts` ✅ (pending card on the host in 1.3 s, both cards active 0.9 s after Approve, real worker reply in 11 s, hidden from both threads, shown in the session view); `live_session_settings.spec.ts` ✅ (follow-up only in the session view, review policy → host draft → Send delivers, standing grant auto-approves the next session); `live_session_stress.spec.ts` ✅ (10 rapid follow-ups + 3 new sessions during a run: 14 real turns in 106 s, 4 cards, per-session order, 1 worker, 0 `database is locked`). Six more defects found and fixed on the way: (6) the guest learned the host's approval only from the body bundle → the session snapshot now also rides the carrier's `prompt_preview` (`SESSION_SNAPSHOT_MARKER_KEY`) and `materialize_flow_message` adopts it on fan-out (`RemoteWorkerSession.adopt_snapshot`, shared with the bundle unpacker); (7) the review-draft composer discarded the draft and re-sent its text as a plain thread message → a session reply is promoted via the backend `send-draft` action; (8) every received single-file asset (each turn ships a prompt) re-walked the WHOLE project root inside ONE writer session (16–18 s on a 780-file project, 14 in a row = a lock storm) → `index_attachments` re-roots at the asset's family folder; (9) the turn lock was per session while every session of a conversation shares ONE worker → keyed by conversation; (10) session follow-ups/replies/lifecycle lines raised the thread's "new message" desktop notification → muted at the bridge (the opening prompt keeps it); (11) the card said "1 prompts · 1 replies" → lingui `Plural`.

- 2026-09-06 — rig: `scripts/instance_ctl.sh launch ups-1` (guest) / `ups-2` (host) from this checkout against the local hub; hub_playwright helpers repointed at the current `new-conversation-footer-button` on `/?viewMode=standard` and made to wait for network-idle before acting. Defects the e2e surfaced and fixed on the way: (1) `NewConversationDialog` reset effect keyed on the `projects` array identity → wiped participants mid-typing; (2) `get_all_projects` / `list_projects_from_indexer` walked the filesystem ON the event loop (3–8 s with ~1,200 workspace dirs) → every concurrent request queued behind a project picker; both walks now run in a thread; (3) the host session row was stamped with the host's LOCAL user id, so `isHost` (cloud id) never matched and the Approve control never rendered → stamped with the cloud identity; (4) the `add_message` response lacked `remote_worker_session_id`/`kind`/`is_draft`, so the sent bubble rendered without its card until the next refetch; (5) `find_or_create_prompt` auto-named prompts by their truncated first line and the second different prompt with the same prefix collided at the asset path ("already exists in this scope"), killing the whole send — names are now suffixed unique in scope.

## Deferred

Home-feed approval card with a structured session id; unread counters still
count follow-ups; per-host lanes in group conversations; denormalized
starting-prompt preview for tab titles; deleting `CollaborationRoom`.

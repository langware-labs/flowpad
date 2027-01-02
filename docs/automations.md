---
id: 2a3cd19f-cd79-41b2-9d07-43a890e77b2a
version: 2
---
# Automations

"When something happens, Flowpad does something for you." An **automation** is
what a person sees; the entity underneath is a `Trigger` row (`flow_sdk/builtin/trigger.py`).
The screen was the Events dock until 2026-10-05.

## Three places, one dock

| URL                                                       | Place          | For                                                                                                                              |
| --------------------------------------------------------- | -------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| `/dock/automations`                                       | My automations | Everyone. A name and one sentence per automation, grouped by whose it is; Flowpad's own folded into one line. A search (name, sentence, prompt, agent or session) narrows the list and the status counts; a package one of whose rules matches stays whole. |
| `/dock/automations?trigger=<id>` (`&tab=runs`)            | One automation | Build it as **When · Then**, with **Test** beside it (Check, recent real events, Run once now) and its Runs one tab away.        |
| `/dock/automations?creating=<kind>[&recipe=<id>]`         | A new one      | Same page, empty or from a starter.                                                                                              |
| `/dock/automations/runs` (`?status=failed&trigger=&run=`) | Runs           | Every fire: why it ran, what it did, what broke; "Run again with this event".                                                    |
| `/dock/automations/bus` (`?tag=&target=`)                 | Event bus      | Experts. Every event type, how often it happened, who listens, what they do; live stream; pattern sandbox; send a test event.    |

Simple first: a SAVED automation opens as three lines — When · Where · Then, each the backend's own
sentence (`useAutomationWords`), each unfolding to its form (`Block` with a `summary`); a new one opens
unfolded. Presets, a picker, a prompt. A schedule's time zone is not an "Advanced" field: a chip by
the time shows only when the zone is not this computer's, and one searchable list sets it — under
the calendar for "Once" (`blocks/TimeZonePicker.tsx`). The rest of Advanced is one click inside an
event or file block (the pattern) and at the bottom of the page (run once ever, storm guard, the
fields as JSON, an agent rule's code). The grammar is
`ui/src/components/automations/automations-pointer.ts`; `events`, `triggers`,
`cron` (→ the list) and `signals` (→ the bus) are retired ids
(`ts_sdk/src/utils/ui/retired-views.ts`, `flow_sdk/core/dock_address.py`).

## The chain

UI → `ui/src/hooks/automations/useAutomations.ts` → TS SDK `Trigger.*` methods
(`ts_sdk/src/entities/trigger.ts`, shapes in `automation-types.ts`) → actions on
`Trigger` → `flow_sdk/automations/*`. No component or hook in the screen builds
a request itself (`ui/tests/unit/triggers-view-url.test.ts` fails if one does).

| Action                                 | Library                                                         | Answers                                                                                                 |
| -------------------------------------- | --------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| `overview`                             | `automations/overview.py`                                       | `automation.summary[]` — sentence parts, group, last run, failures in the last five, next run, `tested` |
| `next_runs`                            | `automations/schedule.py`                                       | the next N times + the schedule's preset reading                                                        |
| `{id}/check`, `check_spec`             | `automations/check.py`                                          | `automation.check` — findings in words, no side effects                                                 |
| `{id}/test`                            | `automations/run_once.py`                                       | `automation.run_once` — *Run once now*                                                                  |
| `{id}/samples`, `recent_events`        | `automations/samples.py`                                        | recent real events to test with                                                                         |
| `runs`, `run`                          | `automations/runs.py`                                           | `automation.run` — history rows read as runs                                                            |
| `bus_map`, `match_pattern`             | `automations/bus_map.py`, `tags/bus.explain_subscription_match` | the bus map; the sandbox                                                                                |
| `create`, `{id}/update`, `{id}/delete` | `automations/spec_file.py` for file-defined rows                | —                                                                                                       |

## Execution is a wizard

The backend compiles the existing automation declaration into a `WizardSpec`
(`automations/compiler.py`) and calls the ordinary wizard runner
(`automations/execution.py`). It does not create a Wizard entity or rewrite the
automation's file. The automation screens, SDK methods and trigger fields keep
their existing forms.

The trigger handles delivery: subscription or schedule, enabled state, execution
location, cycle prevention and storm protection. The compiled wizard calls
ComputeOps for confirmation, subject preparation, the decision, acceptance,
GraphWorkflow activation and the work. Legacy `actions` and schedule `instruction`
are calls in that same sequence; legacy actions still continue after an action
fails, and launch-only actions still return admission rather than waiting for
their child to finish. A `then` keeps its awaited wizard behavior.

Acceptance stays after confirmation and decision, before effects: a declined
event spends no counter or `fire_once`; an accepted event spends them before
running its work, even if that work fails. The TAG invocation keeps its existing
per-trigger lock across those steps. Test runs omit confirmation and accounting,
while still evaluating the message decision. Decision previews run the decision
sequence without acceptance, effects or automation history; cached preview
answers remain cached. Check validates the same compiled definition without importing
executable blocks. The automation run ID is the wizard invocation ID.

Overlapping Wizard invocations are recorded as skipped and do not accept a
second fire. Execution exceptions produce terminal failed history with the
completed-step outline. Public history keeps outlines and invocation IDs,
not private prepared payloads or a new per-operation receipt store.

## The gate and the work (stream inbox automations)

An automation may carry an **`if`** and a **`then`** (`docs/snippets/stream-inbox-automations.md`):

- **`if`** is a `compute_op.decision` op (`Trigger.gate` on the row): questions for the Decision
  API and what each answer must be. A string in the file is the sentence a person typed, worded
  into one yes/no question by the event's **subject** (`automations/decision_subjects.py` — the
  stream inbox answers for `source_item` targets with a `stream_inbox.message.state`). The gate
  runs as a step in the compiled wizard after every cheap check and **before acceptance**: a "no" writes a
  `tag_declined` row (`reason_code` `decision_no` / `decision_unavailable`) and spends nothing —
  no counter, no `fire_once`, no `trigger.fired`. Every ask emits `trigger.decided`.
- **A step's text in a later prompt.** `{{NAME}}` in a rule's own prompt is the text a step before it answered
  (`with_answers`): a ready-made step that answers (`READY_ANSWERS`), or an inline op with `output: "string"` and a
  `bind`. Any other name is refused before the rule runs (`_check_names`), the message's own words included. "Find the
  pull request" (`find-pull-requests`) answers `{{PULL_REQUESTS}}`, the links of the pull requests the message is about,
  read by code and only in repositories that are projects here; with none the run ends there and starts no agent. A
  prompt that opens with a command (`/pr review {{PULL_REQUESTS}}`) is sent with it as its first line, ahead of what a
  run adds: anywhere else a command is words the model may skip.
- **`then`** is a wizard (`trigger.then`: a `ref`, inline `steps` + `ops`, or the `run_agent` /
  `run_script` sugar) composed by `automations/then.py` and called from the compiled wizard with the
  fire's scope: the subject's state under its key (`MESSAGE`), the `LaunchContext` the agent step
  stamps (the session keyed to the conversation, the message as a chip, what the rule decided
  under `context_data["automation"]`), the envelope under `EVENT`. The state is in scope only
  when a gate caught one: a `then` with no gate runs its agent with no input. An agent's session belongs to
  the project of what the fire is about (`DecisionSubject.project_id`: a message's conversation's), else to the
  rule's, the first that has a folder on this machine, and runs in that project's folder with its packages. A rule with a
  `then` runs that instead of `actions`. A `run_script` (in `then` or in the legacy `actions`) may
  be PROJECT-RELATIVE (`agentic-assets/trigger/<name>/run.sh`): it resolves under the rule's
  project folder, so a rule checked into a project runs the same on every clone; an absolute path
  still works but belongs to one checkout. A rule on `dataset.rows.changed` names its rows by KIND,
  or it fires for every dataset write on the machine: `"tag": {"on": "dataset.rows.changed", "scope": ["kind:--acme--.crm.task"]}` — the event's scope carries the row kind, which is the same on every
  clone. (`"target": "dataset:<id>"` — the row's `tag_target` — also works, but a dataset's id is one
  machine's, so it cannot be checked in.)
- **An agent says whether it did the work.** An agent that declares no `output` is asked for a result file
  (`launch_with_outcome`, `core/compute/process_call.py`): "could not", or no file, is a failed run with the agent's own
  sentence, and so is an agent that was killed. Its final message is still what is posted.
- **A script that fails is a failed run.** In `then` a failing step is the run's `error`; in the legacy
  `actions` an answer that did not reach its goal (a non-zero exit, a script stopped at its budget, a
  script that is not on disk) is too — `errors` on the row and `trigger.failed` on the bus. A place
  switched off or a slot that is busy stays quiet: refusing is not failing. `then.run_script` is the
  form to write (a shell one-liner run from the project folder, as a wizard step); `actions` stay for
  files written before it and for a file rule that needs the changed paths. A job longer than a step's
  budget starts its work and returns — no budget is configurable, on purpose.
- **`runs_on`** **belongs to the rule, whatever its kind**: `"runs_on": "<deployment id>"` at the top of
  `trigger.json` (a schedule file may still carry it inside `schedule`). Only the machine that place
  runs on arms the rule — an event rule or a file rule checked into a shared project then fires once,
  not once per clone. Empty: every machine that indexes it.
- **A process of your own fires a rule through the relay.** A project's server or a
  `run_script` posts `user_app.<anything>` to `POST /api/v1/tags/relay`, and a rule on
  `"tag": {"on": "user_app.<family>.*"}` catches it (`docs/tags.md`, "Another process's events").
- **The run a test started is one call away.** `run_once` answers `run_id` (`RunOnceStarted`);
  `Trigger.run(run_id)` — `GET trigger/run?id=`, TypeScript `Trigger.run(started.run_id)` — answers
  `status: "running"` while it works and its history row after. No status file, no polling of `runs`.
- Log rows gain `decision`, `subject_id` and `wizard` (an outline — each step's exit code, short
  detail and session, never its output); `AutomationRun` mirrors them;
  `AutomationSummary` gains `last_runs` and `passed_over`; the top bar's last-hour count is its own
  light call (`Trigger.started_last_hour`: the person's own rules, counted on the log tails). The verbs:
  `Trigger.on_message`, `rule.decide_on`, `rule.decide_on_recent`, `Trigger.runs(include_declined=)`,
  `run_once(message_id=)`, `Agent.runnable_here()`; the screen's "Would it catch this?" asks
  `decide_spec` with the fields as typed, before any save. A bare `gate: {sentence}` (the screen's,
  a file's string `if`) is worded by the row itself on construction (`Trigger._word_gate`), so every
  writer gates alike, and every reader takes the op from `Trigger.gate_op`. A subject also says how
  its rules read (`when_text`: "When a message arrives") on the list and in `describe_when`, and
  answers the lookups by id (`by_id`, `test_event`) so the automation code never names a message.
  Check reports a missing Decision API under its own area, `decider`: the rule is fine, the machine
  is not ready.

`Trigger.invoke` uses the same wizard execution path for callable hooks. The
removed `ActivationRule` engine is not restored: testing that unsupported legacy
rule-folder form returns the existing configuration-refusal response (422).

### Built from a message

The wand on a message is a **Vibe button** ([Vibe mode](modes/vibe_mode.md), "The Vibe button"): it opens a new
automation's page with the message's tag filled in, beside a chat on the shipped `auto-stream-inbox` skill that asks
what should happen with messages like it. Nothing runs until the person writes. The skill finds the right tag (adding
one if none fits), takes the simplest design that does the job — a ready-made step, a script, a prompt, or a new skill
a prompt uses — and puts it in the form. With the classifier off a tag never reaches a new message, so it uses a
condition alone. The same button is on the message itself, in its ⋮ menu, and in the Stream Inbox in the tag's menu.
`automateMessageTask` (`ui/src/components/conversation/AutomateMessage.tsx`) is what all of them open.

The chat carries the message in its context with the role `automate`. Once somebody wrote in it, the message shows how it
stands ("Automating…", "Automation needs you", failed), and "ready" once the chat is linked to a trigger.

### The automation page and the chat beside it

A message automation's page (`MessageRulePage`, new or saved) and the Vibe chat it is open beside work on the same form.
**Whatever the page can do, the chat can do, Save included.** The chat saves when the person tells it to, not because the
form is complete. On its own the page has a Vibe button in its header; not on a read-only automation, nor where local
sessions cannot run (the hub).

- **One chat per automation**, found by `context_key`: `automate:<message id>` until it is saved, then
  `automation:<trigger id>`. `POST trigger/{id}/link-chat` `{process_id}` moves it, whoever saved: it links the
  automation to the chat, drops what was proposed, and shows the saved automation beside the chat.
- **Page → chat** (`useTellChat`, `ui/src/hooks/use-chat-beside.ts`): the page writes the form as it is on screen as the
  chat's display context (`docs/interface/agentic-process.md`) whenever the person pauses. It names the automation,
  the form with its unsaved edits, which fields those are, what is missing, on/off, the message it came from, and
  what the last test answered.
- **Chat → page**: `POST trigger/propose` `{process_id, automation, form}` keeps a partial `AutomationForm`
  (`automation.form`; an unknown field is refused) in the chat's `context_data.automation_form`, with the automation it is
  for (null: a new one) and the version that proposed each field. That automation's page puts those fields in its draft,
  once each, and leaves the others alone. It survives a reload. Nothing is created, changed or switched on by it.
- **A change from anywhere shows on the page** (`useFollowAutomation`, on the page of every kind of automation): saved, or
  switched on or off, by the chat or another window. The fields the person is changing stay theirs (`rebase`).
- **The skill's commands** (`auto_stream_inbox_ctl.py`: `form`, `propose`, `save`, `on`, `off`, `decide`, `try`, `run`,
  `run-existing`, `delete`) are the page's own actions. They refuse when no automation page is beside the chat.
- **An automation nothing can read still opens.** Steps that cannot be read are one THEN part of kind `nothing` with
  its `problem`, in the list and on the page, so the person and the chat can put them right.

### The tag's other automations, beside the form

`TagAutomations` lists what the form's tags already start, a parent tag's automations included, so one is changed instead
of a second one made. It is the Automations list's own rows (`when.event.condition` and `when.event.channels` are the
"Only if … · Telegram"). An automation that is alone on its tag shows no list, unless it was opened from a new one.

A click only changes `trigger` in the address: `creating=message`, the tag and the message stay, so the way back to the
new one does too. Every form stays as it was left (`MessageRuleDrafts`) while the person goes from one to another, and one
with changes says "Not saved". Leaving the automation pages drops them, as it always did; a reload does too.

## On, off and recommended

**On/off belongs to the machine, never to the file.** A rule's switch is its row's `enabled` (with
`decided`), both PRIVATE and guarded like a projection: only `set_trigger_on` (`builtin/trigger.py`)
writes them, the row alone, so no re-index, `git pull` or edit to `trigger.json` can move a person's choice.
`trigger.json` says only `recommended` (default `true`; a legacy `enabled` key is read as it).

| The rule                                                                  | Starts                                                                                                                                                                    |
| ------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| made here (the rules API, a schedule added here, a seed)                  | on                                                                                                                                                                        |
| indexed from a file — it came with a project                              | off, undecided: it does not run                                                                                                                                           |
| Flowpad's own (`is_builtin`)                                              | as its seed or file says — except one its file ships off (`recommended: false`, e.g. the Daily usage summary): off, and its switch is the person's (`Trigger.switchable`) |
| on a machine the hub runs only for a deployed agent (`RuntimeKind.AGENT`) | on when recommended — the deploy was its owner's choice                                                                                                                   |

A recommended undecided rule is a row of the project's setup (`automation` requirement, `project_setup. _automations_here`): the setup window lists it under "Recommended automations" with **Enable / Disable**
(`POST project/<id>/setup-automation {typeid, on}`), and the "Setup required" button counts it. The
Automations screen's switch writes the same machine-local value.

## An agent's schedules, and who gets the result

A schedule is a trigger asset inside the agent's folder (`agentic-assets/trigger/<slug>/trigger.json`, one
`run_agent` action; writer `builtin/agent_schedule.py`).

**`deliver_to` says who gets each run's result** — an email or a hub user id, checked by `delivery_address`
because it is pasted into a command line. It is opt-in: without it the result stays in the run's own transcript.
It is **never in `trigger.json`** (the file is committed, the address is one person's): locally it is the row's
private `deliver_to`, written only by `set_trigger_delivery`, so it does not travel with the project. A Flowpad
cloud schedule keeps it on the hub row's action.

| Who runs the schedule | A run with `deliver_to` |
| --- | --- |
| this machine, signed in as a person | is told to open a NEW conversation with them (`flow conversation new`) |
| this machine, signed in as an agent | fails: an agent may not open a conversation |
| Flowpad cloud, on a machine signed in as an agent | writes into the schedule's one conversation, which the hub makes. Only the schedule's owner may receive it |

**Asked in a Flowpad conversation, a deployed agent reports there**, to everyone in it, when no `--deliver-to` is
given. The app sends the hub the message the session is answering (`_asked_in`, from the turn record, never the
agent's word); the hub checks that the agent's owner wrote it and that both are in that conversation.

**A deployed agent schedules itself** with `flow agent schedule <agent> "<prompt>" --name … --cron …
[--timezone …] [--deliver-to …]`; its system prompt tells it to (`schedule_block`). The row is made on Flowpad
cloud, whose clock wakes a paused machine; it belongs to the person who deployed the agent. The hub limits how
many it may have and how often they run. **It cancels only what it made** (`flow agent unschedule`).
`flow agent schedules` also lists the schedules that came as files with the project, marked `cancellable: false`:
a person wrote them, and only a person switches them off.

## A callback into a session

A session can set a one-time rule that calls back into ITSELF: `flow process schedule "<prompt>" --name "<short name>" --at <ISO time> | --in 2h` (`--name` is what the list calls it, else the start of the prompt; `schedules` lists the waiting ones, `unschedule <id>` removes one). It is an
ordinary `date` schedule made through `POST /graph/trigger` with one `prompt_process` action
(`ActionType.PROMPT_PROCESS`: `target_type_id` is the session, `prompt` what it is asked). Row-only — a
session id is one machine's, so no `trigger.json` can say it.

- **Linked both ways, in shared context.** `Trigger.link_process` puts the rule and the session in each
  other's shared context; the session's toolbar shows the rule as a chip that opens its quick card (`AutomationQuickCard`: runs, switch, delete, Run now) — several share one chip, whose list pauses or resumes a repeating one, cancels a live one in two clicks (it stays, as cancelled) and deletes an ended one — the rule's page shows the session
  as "Created through", and `pending_callbacks(process)` reads the waiting ones back through that link. The screen says it as "run process <name> with prompt"
  (`ThenPart` kind `run_process`): the name is the session's chip, "prompt" opens the text. At most `MAX_PENDING_CALLBACKS` wait per session.
- **The fire** (`PromptProcessActionHandler` → `AgenticProcess.deliver_when_idle`): the session's closed
  tab comes back (unselected), the prompt goes on its prompt queue — injected at the next idle edge —
  and a stopped terminal session is started, taking the queue head as its launch prompt. No wait loop.
  The session reads one line: `This is trigger <id> callback: <prompt> (… check it is still relevant …)`.
- **Or on a repeat, with an end.** `flow process schedule "<prompt>" --every 10m --times N | --for 8h | --until <ISO>`
  makes ONE `interval` rule. It counts its runs and ends by itself; the callback line says "run 3 of 4, every
  10m — it repeats by itself; do not schedule it again". A repeat without an end is refused, and so is any repeat
  shorter than 10 seconds (`MIN_INTERVAL_SECONDS`).
- **Runs, end and status — every kind** (`automations/lifecycle.py`). `max_runs` (`fire_once` = 1, a `date`
  one-shot = 1) and `expires_at` bound a rule's life; `lifecycle.end(rule, reason)` is the one way it ends
  (`ended_at`, `ended_reason` max\_runs | expired | cancelled): disarmed, kept on the session's chip and shown there as ended (only a deleted rule leaves it — `Trigger.leave_process`),
  `trigger.ended` emitted, a reply wait's end message posted. `enabled` stays the person's switch.
  `status` (active · off · done · expired · cancelled), `max_runs`, `runs_left`, `until` ride on every
  `AutomationSummary`; `POST trigger/<id>/cancel` (`flow process unschedule`) ends one now.
- **Or when a message is answered.** `flow conversation send|new … --on-reply "<prompt>" [--wait 2h]` makes the
  same callback woken by the reply instead of a clock (`builtin/reply_callbacks.py`): a TAG rule on
  `entity.child_created` for the conversation (every write path emits it), `awaits_reply` = the message,
  `fire_once`, `expires_at` (default 3 days). The first later message written by a person — not a session, not
  an agent — fires it, with two limits: a message that quotes another question a session asked answers that
  one, and a question that tags people is answered only by them. A message held for the user's approval of
  its sender is no reply; it wakes the session when the user lets it in. `--follow` keeps it firing on every such
  message until `expires_at`. The session reads the callback line, then the reply quoted under it and marked
  as the other side's words, with the text of what was asked. Arming checks the conversation once, so a reply
  that landed while nothing listened still fires. Unanswered at `expires_at`: a message in the rule's
  Automations conversation says so, the session is told, and it never fires. The session is also told when a
  person cancels the wait, and when the hub refuses the message it waits on.
- **Or when a live session is decided.** `flow conversation live-session <id> --on-reply "<prompt>"` waits on
  the request: only its approval or decline fires it — nothing the host chats meanwhile. A wait on a turn sent
  into a live session is fired by the line that says the host could not run it.
- **One wake-up per idle moment.** Callbacks that pile up behind a running turn are handed over as one prompt.
  A terminal session gets the next queued prompt at its ready edge, never straight after the last one was typed.
- **The same moves from Python.** `Conversation.send(text, by=session, on_reply="<prompt>", wait=<timedelta>)`
  is the session asking and waiting (`follow=True` for every answer, `form=` a `MessageForm`, `mentions=` the
  people tagged);
  `AgenticProcess.call_back(prompt, at=<time>)` or `(prompt, every="10m", times=N | until=<time>)` sets a
  clock and `callbacks()` lists what still waits; `Trigger.fire()` is the scheduler's tick and `cancel()` the
  end by hand (`tell_session=True` when it is not the session's own); `forked()` is a sibling that takes none of the callbacks; `session.queue.prompts` is what the
  session was handed. `tests/unit/automations/test_conversation_scenarios.py` walks the 30 scenarios of
  `docs/plans/conversation-trigger-scenarios.md` on these, one `test_<nn>_…` each, and a turn is run by a Python function standing in for the model (`Agent` in
  `tests/unit/automations/_helpers.py`).
- **What an automation posts is a card.** Every message an automation writes into its own conversation
  carries an `automation.result` (`AutomationResult`) as its `card.value.json`: `status` (done · expired ·
  cancelled · needs\_review · failed), a one-line `summary` (also the message's text) and `details` rows. The
  conversation draws that file in place with the kind's viewer (`MessageValueCard` → the
  `automation-result-viewer` asset) — any message carrying a `card.value.json` is drawn by its kind the same
  way, and its text is the fallback where the file is not on the machine. *Ask about this*
  is the Automations conversation app's (`docs/snippets/conversation-apps.md`), with the latest result beside the
  chat. `post_automation_result`
  (`app/automation_message.py`) is the one poster: a reply wait's end (answered, expired, cancelled), the
  Daily usage summary, and a real run that failed (`post_failure`, once per streak of the same error).
- **What an automation posts says which automation it is.** Every message an automation writes carries an
  `AutomationMark` (`FlowMessage.automation`, `automation_spec.py`): the rule and its name, `action` (what it does, one of
  `ACTION_WORDS`, from `describe.action_of`), `status` (how it ended), `why` (one sentence, from `describe.why_of` or the
  wait) and the run. It is private to this machine and written by the poster, never read from a request. Every place that
  lists or opens the message starts with it through one component (`AutomationPrefix`):
  `[⚡ Automations] : [Run script] : [Failed] : Back up the notes folder`. That is the Stream Inbox row, the conversation's title, the
  arrival notice, the private message's header, and a person's row with a private answer (`usePrivateAnswers`). A run
  that went well shows no outcome. The sender reads "Flowpad"; what the person writes there keeps their name.
- **Open the automation shows it beside the message.** The message's main button, under its *Why*, opens the
  conversation's **Automation** tab (`MessageAutomationPanel`, the calendar's own run card): how this one ended, when it
  runs, on or off, *Edit automation* and *View run*. Only *Edit automation* leaves the conversation.
- **A wait is called after who was asked and where**, "Dana Levi · Leftovers study" (`reply_callbacks.wait_name`): the people
  the question tagged, else everyone else in the conversation (two names, then `+N`); with nobody known, `Reply to “…”`.
- **A result a person acts on is an app message.** `post_app_message` posts a nano-app (`app.html`, see
  `docs/glossary.md`) and the value it opens on. The conversation draws the app's `block` slot in the bubble
  (`MessageWidget`), so the work is reviewed and done there (the app is handed the message's state
  key and reads its value, and what the person rejected, through it — so the same file opens in a browser too); the Stream Inbox row shows the message's
  `app.status` and `app.header` (the app's header slot, rendered once as text). Forward, the value and the
  rule that posted it are in the message's ⋮ menu. The message classifier's proposal is the first one
  (`classification-review.html`, posted by `classification.submit`): a long run never holds a window open —
  the window that started it only says the message is coming.
- **A message rule answers in the message's conversation.** When a real run ends well, `report_run`
  (called once, in `tag_triggers._run_tag_fire`) posts the answer of the last step that said something (a prompt
  followed by Archive posts the prompt's) — an agent's reply, a
  script's output, its value as `card.value.json` — where the rule reports (`report_to`): `conversation`,
  the conversation of the message that fired it, as a **private message** the person shares or dismisses
  (the default whenever the run has a conversation), or `automations`, the rule's own conversation. A test
  run posts nothing. The answer is linked to its run, its rule and the message it is about, and replies to that message
  when posted beside it. Those links are private context: sharing the answer sends none of them. The person sees them
  in the Related panel beside the private message (`PrivateMessageFrame`).
- **A person's "Remind me" is none of these.** It is a one-time schedule too, with the action `remind`
  (`builtin/reminder.py`), but it is the person's: the session is not told of it, and the Automations page, its run
  history and the last-hour count leave it out. Calendar shows it ([needs you](needs-you.md#dismiss-and-remind-me)).
- **Gone with the session.** Deleting a session deletes its waiting callbacks (`drop_callbacks`); a
  fired one stays, as every spent one-shot does.

## A monitor on a session's goal

`flow process monitor [-p <session>] --name <n> [--goal "<g>"] [--stop-condition "<s>"] --cron '<mask>'` writes, under
one key `<session id>_monitor_<name>`, a `Monitor` (`agentic-assets/monitor/<key>/monitor.json`, `MonitorSpec`: the
goal) and its cron trigger beside it (`agentic-assets/trigger/<key>/`, `recommended: false`, switched on). Each tick runs
`flow process monitor-nudge <key>`: skipped while the session is `busy`; otherwise it forks the session and asks the fork
in its own process (SDK, a second SQLite writer — accepted) for a `MonitorVerdict` (`goal_met` | `stop_condition_reached`
| `continue_to_work`, retried 3× with pydantic's error). `continue_to_work` prompts the session through its `prompt`
action (stream drained: a terminal turn is cancelled when its listener hangs up); met or reached removes both, quietly.
A session that cannot fork is prompted to judge for itself. `flow process unmonitor <key>` removes both.
The fork is deleted (`AgenticProcess.delete`: row and transcript) as soon as it has answered or failed to, so a check
adds nothing to the session list. Each nudge's result is appended to `nudge_log` in `monitor.json` (the newest 100:
a verdict, `skipped_busy`, `self_check`, or the failure's error code); it goes with the monitor when that is removed.

## Rules that are easy to break

- **A one-shot whose time passed still runs, once.** The scheduler drops a run more than 60s late and a
  `date` schedule has no next one, so a rule whose time fell while the app was closed or the machine
  asleep would never run. `Trigger._register_schedule_job` runs an overdue, never-fired one-shot when it
  is armed (boot, re-index, turning it on), and the scheduler's missed-run listener re-arms it. `_FIRING`
  keeps a re-arm during the fire from starting it twice.

- **Run once now** runs even when the automation is off and spends nothing a real
  fire spends: no counter bump (a once-only rule stays unspent), no storm budget,
  no confirm query. Its rows carry `is_test`.

- **"Not tested yet"** compares `spec_hash` (`automations/fingerprint.py`, the
  hash of what the rule DOES) against test rows and successful real runs.
  `updated_date` cannot answer it: every fire and every boot re-index moves it.

- **The history stays JSONL** (`fs_store/operations/trigger_log.py`, keyed by rule
  name). Readers always filter by `trigger_id` (names repeat). Keys added for
  runs: `error`, `duration_ms`, `cause_data` (capped at 300 characters — never a
  payload), `spec_hash`. An event fire writes a start row before the work and a
  `tag_fire_done` row after it, joined on `event_id`.

- **A file-defined automation saves to its** **`trigger.json`** and is re-indexed;
  a row-only write would be reverted by the next index.

- **Flowpad's own** (`Trigger.is_builtin`) refuse edits and deletes.

- **Another install's copy** of a shipped trigger is never armed
  (`trigger_arming.trigger_runs_here`); a boot sweep removes rows whose asset is
  gone (`builtin_triggers.reap_stale_trigger_rows`).

- **Crontab weekdays**: `_parse_trigger` spells the day-of-week field out by name
  — APScheduler 3.x counts Monday as 0, so `1-5` used to fire Tuesday to Saturday.

## Flowpad's own automations

Each built-in carries a `description` written for the person reading the
Automations screen — one or two calm sentences on what they get from it, saying
it stays on their computer where that is true; never implementation detail (that
lives in a code comment beside the spec) and never words that sound like
watching them. `tests/unit/automations/test_builtin_descriptions.py` holds every one to
that. Design notes that used to sit in those descriptions:

- **First-time setup** (`wizard/llm-setup/…/on-tab-ready`) is `fire_once`: it never runs
  on its own again; Settings → General → Run setup again runs the same two steps.
- **Search setup on Windows** (`wizard/install-vcredist/…/on-runtime-missing`) is
  deliberately NOT `fire_once`: search announces `rag.runtime.missing` at most once
  until a person acts (adds a folder, "index now"), so a "Not now" is not asked
  every tick, and a person who declined and later asks for search is asked again.


/**
 * The Automations screen's shapes — mirrors of `flow_sdk/schema/data_spec/automation_spec.py`.
 *
 * Every value the `Trigger` automation actions answer is one of these. The
 * sentence parts are structured so each surface renders them in its own
 * language; `text` is the backend's English rendering, for fallbacks only.
 */

import type { DecisionVerdict } from '../models/ReturnedValue';
import type { ReportTo, TriggerThen } from './trigger';

export type AutomationKind = 'schedule' | 'event' | 'file' | 'agent_hook';
export type AutomationGroup = 'project' | 'mine' | 'builtin';
export type RunStatus = 'running' | 'launched' | 'succeeded' | 'failed' | 'skipped';
/** Why a fire did not happen. The two `decision_*` codes are the gate's (docs/snippets/stream-inbox-automations.md). */
export type ReasonCode =
  | 'storm'
  | 'confirm_failed'
  | 'disabled'
  | 'self_loop'
  | 'already_fired'
  | 'decision_no'
  | 'decision_unavailable';
export type SchedulePreset = 'daily' | 'weekdays' | 'weekly' | 'monthly' | 'every' | 'once' | 'cron';
export type ThenKind = 'run_agent' | 'run_process' | 'run_script' | 'open_wizard' | 'builtin_step' | 'notify' | 'workflow' | 'mark_read' | 'archive' | 'find_pull_requests' | 'nothing';

/** The message automation page's form, or the part of it a chat proposes: a field not given is not touched. */
export interface AutomationForm {
  name?: string | null;
  message_tags?: string[] | null;
  condition?: string | null;
  /** `data_source:<id>` each; empty = any channel. */
  channels?: string[] | null;
  then?: TriggerThen | null;
  report_to?: ReportTo | null;
}

/** What a chat proposed for the form beside it (`context_data.automation_form`). `at` is the
 *  version each field was last proposed in: a page applies only what is newer than it applied. */
export interface AutomationProposal {
  /** Whose form it is for; null: a new automation's. */
  automation?: string | null;
  form?: AutomationForm;
  at?: Partial<Record<keyof AutomationForm, number>>;
  version?: number;
}

export interface ScheduleWhen {
  preset: SchedulePreset;
  expr: string;
  sched_type: 'cron' | 'interval' | 'date' | string;
  time?: string | null;
  /** 0 = Sunday … 6 = Saturday. */
  weekday?: number | null;
  month_day?: number | null;
  interval_seconds?: number | null;
  timezone?: string | null;
}

export interface EventWhen {
  pattern: string;
  title: string;
  description: string;
  target?: string | null;
  /** A message rule's tags: it runs when a message is given any of them (or a tag under one). */
  message_tags?: string[];
  /** A message rule's condition, as the person typed it. Older backends omit it. */
  condition?: string;
  /** The channels a message rule listens on, `data_source:<id>` each; empty = any. */
  channels?: string[];
}

export interface FileWhen {
  path: string;
  glob?: string | null;
  recursive: boolean;
  /** The path is a folder (browse it) rather than one file (open it). */
  is_folder?: boolean;
}

export interface HookWhen {
  events: string[];
}

export interface WhenPart {
  kind: AutomationKind;
  text: string;
  schedule?: ScheduleWhen | null;
  event?: EventWhen | null;
  file?: FileWhen | null;
  hook?: HookWhen | null;
}

export interface ThenPart {
  kind: ThenKind;
  text: string;
  target?: string | null;
  target_name?: string | null;
  prompt?: string | null;
  /** "Run a skill": the skill the prompt worker is told to use; `prompt` is then only what the person told it. */
  skill?: string | null;
  /** What a built-in step does, in words. */
  detail?: string | null;
  /** The step cannot run as configured; says why. */
  problem?: string | null;
}

export interface AutomationRun {
  id: string;
  trigger_id?: string | null;
  automation_name: string;
  kind?: AutomationKind | null;
  ts: string;
  status: RunStatus;
  is_test: boolean;
  why: string;
  reason_code?: ReasonCode | null;
  error?: string | null;
  /** The data source driver that failed it, when the error is a data source's own. */
  data_driver?: string | null;
  duration_ms?: number | null;
  agentic_process_id?: string | null;
  process_status?: string | null;
  event_id?: string | null;
  cause_event_id?: string | null;
  cause_tag?: string | null;
  cause_target?: string | null;
  cause_data?: unknown;
  changed_path?: string | null;
  changes_total?: number | null;
  actions: string[];
  spec_hash?: string | null;
  /** What the rule's `if` decided — never the state. */
  decision?: GateDecision | null;
  /** The id of what it decided about (a stream inbox message's id); the state is rebuilt from it. */
  subject_id?: string | null;
  /** How the `then` wizard ended, step by step — outcomes only, never a step's output. */
  wizard?: WizardOutcome | null;
}

/** A `then` wizard's outcome as a run row keeps it (`WizardResult.outline`): the verdict and, by step id,
 *  each step's exit code, a short detail and the session it started — never a step's output. */
export interface WizardOutcome {
  exit_code: number;
  detail: string;
  stopped_at?: string;
  steps: Record<string, { exit_code: number; detail: string; executor?: string }>;
}

/** One execution mark on a list row: when, how it ended, and the session it opens. */
export interface RunMark {
  id: string;
  ts: string;
  status: RunStatus;
  agentic_process_id?: string | null;
}

/** The gate's decision as a run row keeps it (`tag_triggers.GateOutcome.row`). */
export interface GateDecision {
  caught: boolean;
  confidence: number;
  reason: string;
  answers: Record<string, unknown>;
  unavailable?: string | null;
  endpoint?: string | null;
  latency_ms?: number;
}

/** One row of the try list (`decide_on_recent`): a recent state and what the gate says of it. */
export interface TryRow {
  state: Record<string, unknown> & { message_id?: string; sender?: string; subject?: string; text?: string };
  /** What the gate says: asked now, or read from the log of a real run (`decided_at`). `met` either way. */
  verdict: Partial<DecisionVerdict>;
  /** Set when the verdict came from a real run's log — no call was made. */
  decided_at?: string | null;
  agentic_process_id?: string | null;
  /** A tag rule's rows: the tags the message carries now — what decides it. */
  tags?: string[];
}

/** Where an automation runs (`AutomationPlace` in `automation_spec.py`). */
export type AutomationPlaceKind = 'local' | 'cloud_machine' | 'hub';

export interface AutomationPlace {
  kind: AutomationPlaceKind;
  /** English, for the CLI: "This computer" | "Cloud · <deployment name>" | "Flowpad cloud". The UI words its own
   *  from `kind` / `deployment_name` and never reads this. */
  label: string;
  /** The runs_on Deployment, when there is one. */
  deployment_id?: string | null;
  /** That Deployment's name, when the backend knows it. */
  deployment_name?: string | null;
  /** A local row with empty runs_on: every machine that has it arms it. */
  every_machine?: boolean;
}

/** Which store an overview row lives in. `hub` rows are acted on with `hubReflect`. */
export type AutomationSource = 'local' | 'hub';

export interface AutomationSummary {
  id: string;
  name: string;
  description: string;
  kind: AutomationKind;
  group: AutomationGroup;
  project_id?: string | null;
  enabled: boolean;
  when: WhenPart;
  then: ThenPart[];
  last_run?: AutomationRun | null;
  recent_failures: number;
  recent_runs: number;
  /** The last five real runs, newest first — the row's execution marks. */
  last_runs: RunMark[];
  /** While its last run is a failed one: when it last ended well. */
  last_ok?: string | null;
  /** Fires the gate declined. */
  passed_over: number;
  next_run?: string | null;
  fires: number;
  /** Where it stands in its own life: active · off · done · expired · cancelled. */
  status?: 'active' | 'off' | 'done' | 'expired' | 'cancelled';
  max_runs?: number | null;
  runs_left?: number | null;
  until?: string | null;
  ended_at?: string | null;
  ended_reason?: 'max_runs' | 'expired' | 'cancelled' | null;
  tested: boolean;
  read_only: boolean;
  /** A person may turn it on or off here (read-only rules too, when Flowpad ships them off). Older backends omit it. */
  switchable?: boolean;
  /** The message classifier: the automation that gives each arriving message its tag. */
  classifier?: boolean;
  asset_ref?: string | null;
  /** Where it runs. Older backends omit it; read it through `placeOf`. */
  place?: AutomationPlace;
  /** The agent a run_agent row runs (`agent-<uuid>`), else null. */
  agent_type_id?: string | null;
  /** What the rule belongs to — an agent's own schedule names that agent. */
  parent_type_id?: string | null;
  /** That parent's name — the header the list groups its rules under. */
  parent_name?: string | null;
  /** Which store the row lives in; absent = local. */
  source?: AutomationSource;
}

/** A row's place, defaulting the way the backend does for a row that has none. */
export const placeOf = (row: Pick<AutomationSummary, 'place'>): AutomationPlace =>
  row.place ?? { kind: 'local', label: 'This computer' };

/** Whether a row lives on the hub (acted on with `hubReflect`). */
export const isHubRow = (row: Pick<AutomationSummary, 'source'> | null | undefined): boolean => row?.source === 'hub';

/** What *Run once now* answers. The run continues in the background unless `background` is false;
 * `Trigger.run(run_id)` answers it while it is still running and after. */
export interface RunOnceStarted {
  trigger_id: string;
  /** Null for a rule that ran to its end inside the call (a hook rule). */
  run_id?: string | null;
  event_id?: string | null;
  background: boolean;
  error?: string | null;
  detail: Record<string, unknown>;
}

export interface NextRuns {
  times: string[];
  schedule: ScheduleWhen;
  text: string;
}

/** An event a test runs with: a recent real one from the bus, or a stored run's cause. */
export interface AutomationTestEvent {
  tag: string;
  target?: string | null;
  data?: Record<string, unknown> | null;
}

export interface RunsQuery {
  triggerId?: string | null;
  status?: RunStatus | null;
  includeTests?: boolean;
  /** Rows the gate declined (`decision_no` / `decision_unavailable`); default false. */
  includeDeclined?: boolean;
  /** Flowpad's own automations' runs (default true). */
  includeBuiltin?: boolean;
  limit?: number;
}

/** One thing *Check* found. `area`: when | event | then | state. */
export interface CheckFinding {
  area: 'when' | 'event' | 'then' | 'state' | string;
  ok: boolean;
  message: string;
}

/** What *Check* answers — "would it run, and what would it do" — with no side effects. */
export interface AutomationCheck {
  ok: boolean;
  /** For an event automation checked against an event: would that event start it. */
  would_fire?: boolean | null;
  findings: CheckFinding[];
  when?: WhenPart | null;
  then: ThenPart[];
  next_runs: string[];
}

/** A recent real event an automation could be tested with. */
export interface AutomationSample {
  id?: string | null;
  ts?: string | null;
  tag: string;
  target: string;
  data: Record<string, unknown>;
}

export interface PatternMatch {
  matches: boolean;
  parts: { tag: boolean; target: boolean; scope: boolean };
  problem?: string | null;
}

export interface BusListener {
  id: string;
  name: string;
  pattern: string;
  enabled: boolean;
  group: AutomationGroup;
  /** False for a copy from another install — listed, never armed. */
  active: boolean;
  then: ThenPart[];
}

export interface BusEventType {
  name: string;
  title: string;
  description: string;
  family: boolean;
  /** A listener's pattern no event has matched yet. */
  pattern_only: boolean;
  count: number;
  last_ts?: string | null;
  last_target?: string | null;
  /** Reaches the app's live stream. */
  forwarded: boolean;
  listeners: BusListener[];
}

export interface BusMap {
  event_types: BusEventType[];
  forwarded_patterns: string[];
}

/** What an automation does, as the one kind its messages start with. Mirrors `AutomationActionKind`. */
export type AutomationActionKind =
  | 'wait_reply'
  | 'continue_session'
  | 'run_agent'
  | 'run_script'
  | 'start_workflow'
  | 'tag_messages'
  | 'report_usage'
  | 'run_setup'
  | 'notify'
  | 'mark_read'
  | 'archive'
  | 'find_pull_requests'
  | 'builtin_step';

/** The kind of the card that says how a run ended (`AutomationResult`). */
export const AUTOMATION_RESULT_KIND = 'automation.result';

/** What a message an automation wrote says before it is opened. Mirrors `AutomationMark`. */
export interface AutomationMark {
  trigger_id: string;
  name: string;
  /** Null when the automation is gone. */
  action?: AutomationActionKind | null;
  /** `AutomationResultStatus`: done | expired | cancelled | needs_review | failed | missed. */
  status?: string | null;
  /** Why the person got it, in one sentence. */
  why?: string;
  run_id?: string | null;
}

/** One run of a schedule as a calendar row: a fire at its time, or — for a schedule that fires several times a day —
 *  the whole day as one row (`all_day`, `runs` of them so far). Mirrors `AutomationOccurrence`. */
export interface AutomationOccurrence {
  /** The row's address on the Calendar page. */
  id: string;
  trigger_id: string;
  name: string;
  /** ISO. An all-day row: that date at UTC midnight, read in UTC. */
  start: string;
  all_day: boolean;
  when?: ScheduleWhen | null;
  /** `off`: when an automation that is switched off would run. */
  status: 'upcoming' | 'running' | 'done' | 'failed' | 'off';
  runs: number;
  run_id?: string | null;
  agentic_process_id?: string | null;
  /** What went wrong, for a row that failed. */
  error?: string | null;
  /** A one-time callback a session set for itself: that session, and its name. */
  session_type_id?: string | null;
  session_name?: string | null;
  /** A person's reminder, no automation: what it is about (a TypeId). */
  reminds?: string | null;
}

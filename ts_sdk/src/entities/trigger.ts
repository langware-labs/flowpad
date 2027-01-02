import { isAxiosError } from 'axios';
import { APIEntity, dataManager, registerEntity } from '../APIEntity';
import { QueryRequest } from '../FlowSync/query';
import { IEntity, EntityMerge } from '../IEntity';
import { ActionInfo } from '../models/ActionInfo';
import { HttpMethod } from '../models/ApiUrl';
import { TypeId } from '../models/TypeId';
import { parseTarget, targetOf } from '../tags/EventBus';
import { HookEventData, TriggerAction, RelationshipSubAction } from './agent-hook-enums';
import { AgentHook } from './agent-hook';
import type {
  BusMap,
  AutomationCheck,
  AutomationForm,
  AutomationRun,
  AutomationSample,
  AutomationSummary,
  PatternMatch,
  AutomationTestEvent,
  AutomationOccurrence,
  NextRuns,
  RunOnceStarted,
  RunsQuery,
  TryRow,
} from './automation-types';
import type { DecisionVerdict } from '../models/ReturnedValue';
import type { ApiWarning } from '../ApiResponse';
/** The overview's rows, plus the warnings its answer carried (e.g. `CLOUD_UNAVAILABLE`). */
export interface AutomationOverview {
  rows: AutomationSummary[];
  warnings: ApiWarning[];
}

/** A schedule that runs an agent on Flowpad cloud — what `Trigger.createOnCloud` sends to the hub. */
export interface CloudSchedule {
  name: string;
  description?: string;
  expr: string;
  sched_trigger_type?: 'cron' | 'interval' | 'date';
  /** IANA zone, always sent: the hub reads an empty one as UTC. */
  timezone: string;
  /** `agent-<uuid>`, or the bare uuid. */
  agent: string;
  prompt: string;
  project_id?: string | null;
  enabled?: boolean;
  /** The deployment each run goes to; empty: the agent's one deployment. */
  runs_on?: string;
  /** Who gets each run's result (email), in a new conversation per run. */
  deliver_to?: string;
}

/**
 * A call about one trigger (by id) always asks for the hub: the desktop's router
 * (`flow_sdk/server/routes/_hub_reflect.py` `decide`) answers it here when the row is stored here and
 * is not remote, and sends any other id — a Flowpad-cloud row — to the hub. No caller picks a side.
 */
const byId = (action: ActionInfo): ActionInfo => {
  action.hubReflect = true;
  return action;
};

/** One raw trigger-log row (`fs_store/operations/trigger_log.py`). The Automations screen reads runs instead. */
export interface TriggerLogRow {
  id: string;
  ts: string;
  hook_event: string;
  trigger: boolean;
  reason: string;
  is_test: boolean;
  rule_name: string;
  trigger_id?: string | null;
  trigger_type?: string | null;
  event_id?: string | null;
  cause_event_id?: string | null;
  cause_tag?: string | null;
  cause_target?: string | null;
  reason_code?: string | null;
  agentic_process_id?: string | null;
  error?: string | null;
  actions?: string[];
  [key: string]: unknown;
}

/** Every tag whose events name a projected stream inbox message (`stream_inbox_on_tag.py`). */
export const MESSAGE_PROJECTED = 'stream_inbox.*.message.projected';

/** Whether a tag pattern is one a rule on messages arriving listens to: every channel's, or one channel's
 *  (`stream_inbox.<segment>.message.projected`) — what the backend's subject answers for. */
const MESSAGE_PATTERN = /^stream_inbox\.[^.]+\.message\.projected$/;
export const isMessagePattern = (pattern: string | null | undefined): boolean => MESSAGE_PATTERN.test(pattern ?? '');

/** What a rule on messages arriving needs: the sentence, the channels, the agent and its prompt. */
export interface MessageRule {
  catch: string;
  message_tags?: string[];
  /** Data source ids (bare or `data_source:`-prefixed). Empty = any channel. */
  sources?: string[];
  /** The short form of a one-agent Then: `agent-<uuid>` (or the bare uuid) and what it should do. */
  agent?: string;
  prompt?: string;
  /** The Then as a sequence. When given it replaces `agent` + `prompt`. */
  steps?: RuleStep[];
  /** Where a run's answer is posted (`ReportTo`). Unset: the message's conversation. */
  report_to?: ReportTo | null;
  name?: string | null;
  enabled?: boolean;
  project_id?: string | null;
}

/** Where a real run's answer is posted: the conversation of the message that fired the rule, as a private
 *  message, or the rule's own conversation on the Automations channel. */
export type ReportTo = 'conversation' | 'automations';

/** What one step of a message rule does. `prompt` is `run_agent` on the shipped prompt worker. */
export type RuleStepKind = 'mark_read' | 'archive' | 'find_pull_requests' | 'run_script' | 'run_agent' | 'prompt';
export interface RuleStep {
  kind: RuleStepKind;
  /** `agent-<uuid>` (run_agent). */
  agent?: string;
  prompt?: string;
  script?: string;
}
/** The shipped agent a bare prompt runs on. */
export const PROMPT_WORKER = 'prompt-runner';
/** "Run a skill": the prompt the shipped prompt worker gets — the skill, then what the person told it. The backend
 *  reads it back into a step's `skill` (`_SKILL_PROMPT` in `flow_sdk/automations/describe.py`). */
export const skillPrompt = (skill: string, words = ''): string =>
  `Use the ${skill} skill.${words.trim() ? `\n${words.trim()}` : ''}`;
/** The ready-made steps, each the shipped block it names (`READY_STEPS` in `automation_spec.py`). */
export const READY_STEPS: Partial<Record<RuleStepKind, string>> = {
  mark_read: 'mark-message-read', archive: 'archive-conversation', find_pull_requests: 'find-pull-requests',
};
/** What the prompts after a ready-made step write for its answer (`READY_ANSWERS` in `automation_spec.py`). */
export const READY_ANSWERS: Partial<Record<RuleStepKind, string>> = { find_pull_requests: '{{PULL_REQUESTS}}' };
const readyKindOf = (ref: string) => (Object.keys(READY_STEPS) as RuleStepKind[]).find((kind) => READY_STEPS[kind] === ref);

const agentOf = (step: RuleStep): string =>
  step.kind === 'prompt' ? PROMPT_WORKER : step.agent && !step.agent.startsWith('agent-') ? `agent-${step.agent}` : step.agent ?? '';

/** The steps as a rule's `then`: one agent or one script is the short form, anything else a sequence. */
export function thenOfSteps(steps: RuleStep[]): TriggerThen {
  const [only] = steps;
  if (steps.length === 1 && (only.kind === 'run_agent' || only.kind === 'prompt')) {
    return { run_agent: { agent: agentOf(only), prompt: (only.prompt ?? '').trim() } };
  }
  if (steps.length === 1 && only.kind === 'run_script') return { run_script: (only.script ?? '').trim() };
  const ops: Record<string, Record<string, unknown>> = {};
  const sequence = steps.map((step, index) => {
    const id = `step-${index + 1}`;
    const ready = READY_STEPS[step.kind];
    if (ready) return { id, ref: ready };
    const script = (step.script ?? '').trim();
    ops[id] = step.kind === 'run_script'
      ? { subkind: 'cli', exe_data: { commands: { darwin: script, linux: script, win32: script } } }
      : { subkind: 'agent', exe_data: { agent: agentOf(step), prompt: (step.prompt ?? '').trim() } };
    return { id, ref: id };
  });
  return { steps: sequence, ops };
}

/** A rule's `then` as the steps the builder edits; empty when there is none or the builder does not write its shape. */
export function stepsOfThen(then: TriggerThen | null | undefined): RuleStep[] {
  const agentStep = (agent: string, prompt: string): RuleStep =>
    agent === PROMPT_WORKER ? { kind: 'prompt', prompt } : { kind: 'run_agent', agent, prompt };
  if (!then) return [];
  if (then.run_agent) return [agentStep(then.run_agent.agent, then.run_agent.prompt)];
  if (then.run_script) return [{ kind: 'run_script', script: then.run_script }];
  const steps: RuleStep[] = [];
  for (const step of then.steps ?? []) {
    const ref = String(step.ref ?? '');
    const op = then.ops?.[ref];
    const data = (op?.exe_data ?? {}) as { agent?: string; prompt?: string; commands?: Record<string, string> };
    const ready = readyKindOf(ref);
    if (ready) steps.push({ kind: ready });
    else if (op?.subkind === 'agent' && data.agent) steps.push(agentStep(data.agent, data.prompt ?? ''));
    else if (op?.subkind === 'cli' && data.commands) steps.push({ kind: 'run_script', script: Object.values(data.commands)[0] ?? '' });
    else return [];
  }
  return steps;
}

/** The fields a message rule is saved as — ONE row shape for the SDK builder and the screen's Save, and the
 *  one name rule ("Asks for a refund → Billing helper"). `agentName` only feeds the default name. */
export function messageRuleFields(rule: MessageRule, agentName = ''): Partial<ITrigger> & { name: string } {
  const sentence = rule.catch.trim().replace(/\.$/, '');
  const capitalised = `${sentence.charAt(0).toUpperCase()}${sentence.slice(1)}`;
  return {
    name: rule.name || `${capitalised || (rule.message_tags ?? []).join(', ')} → ${agentName || 'an agent'}`,
    trigger_type: 'tag',
    tag_pattern: MESSAGE_PROJECTED,
    tag_scope: (rule.sources ?? []).map((id) => targetOf('data_source', parseTarget(id)[1] ?? id)),
    gate: sentence ? { sentence } : null,
    ...(rule.message_tags !== undefined ? { message_tags: rule.message_tags } : {}),
    then: thenOfSteps(rule.steps ?? [{ kind: 'run_agent', agent: rule.agent, prompt: rule.prompt }]),
    ...(rule.report_to !== undefined ? { report_to: rule.report_to } : {}),
    enabled: rule.enabled ?? true,
    ...(rule.project_id !== undefined ? { project_id: rule.project_id } : {}),
  };
}

export interface ITrigger extends IEntity {
  ended_reason?: AutomationSummary['ended_reason'];
  message_tags?: string[];
  name: string;
  description?: string;
  trigger_type?: 'hook' | 'schedule' | 'fsop' | 'tag';
  /** Stable name minted by the reconciler, e.g. `wizard_<slug>_<i>`. It is the
   *  only join between a DECLARED trigger (in a document) and the row that
   *  records whether it has actually fired. */
  uname?: string;
  // TAG trigger fields — a bus subscription. A wizard declares these in its
  // own document and the backend reconciles them into a row at startup.
  /** Bus tag pattern, e.g. `app.ready`. Trailing `*` matches a suffix. */
  tag_pattern?: string;
  /** Only fire for events about this target (`type:id`). */
  tag_target?: string;
  /** Colon-form targets the event's `ctx.scope` must intersect (`data_source:<id>`). */
  tag_scope?: string[];
  /** Fire at most once per machine, ever — `counter` is the durable record, so
   *  a spent trigger is suppressed rather than deleted and still shows that it
   *  ran. */
  fire_once?: boolean;
  max_fires_per_minute?: number;
  /** Confirm-against-store gate: `{type, filter}` must match a row. */
  confirm?: { type?: string; filter?: Record<string, unknown> } | null;
  /** The `if`: a `compute_op.decision` op's exe_data (questions, require, input, sentence), asked
   *  before a fire counts. `sentence` is the line a person typed. */
  gate?: TriggerGate | null;
  report_to?: ReportTo | null;
  /** What runs on a fire, as a wizard: `{ref}` | `{steps, ops}` | `{run_agent}` | `{run_script}`. */
  then?: TriggerThen | null;
  // Hook trigger fields
  mask: Record<string, any>;
  action: TriggerAction;
  /** Every action dispatched on fire, in order. A scheduled agent run carries a
   *  `run_agent` action with the prompt; `target_type_id` empty = parent agent. */
  actions?: TriggerActionRow[];
  enabled?: boolean;
  last_triggered?: Date;
  counter?: number;
  scope?: string;
  hook_events?: string[];
  log_mode?: string;
  path?: string;
  // Schedule trigger fields
  expr?: string;
  sched_trigger_type?: 'cron' | 'interval' | 'date';
  /** IANA zone the schedule is read in; empty = the backend machine's zone. */
  timezone?: string | null;
  /** The place (Deployment id) a schedule runs on; empty = every machine (legacy). */
  runs_on?: string | null;
  /** Who gets each run's result — this machine's row only, never the trigger's file. */
  deliver_to?: string | null;
  next_run?: Date;
  last_run?: Date;
  instruction?: string;
  workdir?: string;
  project_id?: string | null;
  // FSOp trigger fields
  watch_path?: string;
  recursive?: boolean;
  watch_glob?: string;
  last_seen_mtime?: number;
  last_seen_size?: number;
}

/** The row's `gate` — `DecisionOp` in `compute_op_spec.py`, as a plain object. */
export interface TriggerGate {
  questions?: Record<string, Record<string, unknown>>;
  require?: Record<string, Record<string, unknown>>;
  /** The scope value the questions are about (`MESSAGE` for a stream inbox rule). */
  input?: string;
  sentence?: string;
}

/** The row's `then` — `ThenSpec` in `trigger_spec.py`. Exactly one form is present. */
export interface TriggerThen {
  ref?: string;
  steps?: Record<string, unknown>[];
  ops?: Record<string, Record<string, unknown>>;
  run_agent?: { agent: string; prompt: string } | null;
  run_script?: string | null;
}

/** One entry of a trigger row's `actions` — `flow_sdk/schema/data_spec/trigger_action.py`. */
export interface TriggerActionRow {
  action_type: 'nop' | 'notify_entity' | 'run_script' | 'callback' | 'run_agent' | 'prompt_process' | string;
  script_path?: string | null;
  script_filename?: string | null;
  callback_name?: string | null;
  target_type_id?: string | null;
  prompt?: string | null;
  deliver_to?: string | null;
}

// `implements ITrigger` only checks the class; it contributes no members, so every
// field declared solely on ITrigger read as "does not exist". deepAssign populates
// them from the wire — this merge makes them part of the class type.
// eslint-disable-next-line @typescript-eslint/no-empty-object-type
export interface Trigger extends EntityMerge<ITrigger> {}

/**
 * Entity representing a trigger that matches hook data and executes actions
 */
@registerEntity
export class Trigger extends APIEntity<Trigger> implements ITrigger {
  message_tags: string[] = [];
  static type: string = 'trigger';

  name: string = '';
  description?: string;
  trigger_type: 'hook' | 'schedule' | 'fsop' | 'tag' = 'hook';
  uname?: string;
  tag_pattern?: string;
  tag_target?: string;
  tag_scope?: string[];
  fire_once?: boolean;
  max_fires_per_minute?: number;
  confirm?: { type?: string; filter?: Record<string, unknown> } | null;
  gate?: TriggerGate | null;
  report_to?: ReportTo | null;
  then?: TriggerThen | null;
  // Hook trigger fields
  mask: Record<string, any> = {};
  action: TriggerAction;
  actions: TriggerActionRow[] = [];
  enabled: boolean = true;
  last_triggered?: Date;
  counter: number = 0;
  scope: string = 'system';
  hook_events: string[] = [];
  log_mode: string = 'activations';
  path?: string;
  // Schedule trigger fields
  expr?: string;
  sched_trigger_type?: 'cron' | 'interval' | 'date';
  timezone?: string | null;
  /** Why it will not run again; empty while it still may. */
  ended_reason?: AutomationSummary['ended_reason'];
  /** The place (Deployment id) a schedule runs on; empty = every machine (legacy). */
  runs_on?: string | null;
  deliver_to?: string | null;
  next_run?: Date;
  last_run?: Date;
  instruction?: string;
  workdir?: string;
  project_id?: string | null;
  // FSOp trigger fields
  watch_path?: string;
  recursive?: boolean;
  watch_glob?: string;
  last_seen_mtime?: number;
  last_seen_size?: number;

  constructor(entity: Partial<ITrigger> = {}) {
    super(entity);
    this.message_tags = entity.message_tags ?? [];
    this.name = entity.name || '';
    this.description = entity.description;
    this.trigger_type = entity.trigger_type || 'hook';
    this.mask = entity.mask || {};
    this.action = entity.action || { action_type: 'nop' as any };
    this.actions = entity.actions || [];
    this.enabled = entity.enabled !== undefined ? entity.enabled : true;
    this.last_triggered = entity.last_triggered;
    this.counter = entity.counter ?? 0;
    this.scope = entity.scope || 'system';
    this.hook_events = entity.hook_events || [];
    this.log_mode = entity.log_mode || 'activations';
    this.path = entity.path;
    // The constructor is the ONLY place a field is adopted — a declared field
    // that is not re-applied here is dropped from every fetched row.
    this.uname = entity.uname;
    this.tag_pattern = entity.tag_pattern;
    this.tag_target = entity.tag_target;
    this.tag_scope = entity.tag_scope;
    this.fire_once = entity.fire_once;
    this.max_fires_per_minute = entity.max_fires_per_minute;
    this.confirm = entity.confirm;
    this.gate = entity.gate ?? null;
    this.then = entity.then ?? null;
    this.report_to = entity.report_to ?? null;
    this.expr = entity.expr;
    this.sched_trigger_type = entity.sched_trigger_type;
    this.timezone = entity.timezone ?? null;
    this.ended_reason = entity.ended_reason ?? null;
    this.runs_on = entity.runs_on ?? null;
    this.deliver_to = entity.deliver_to ?? null;
    this.next_run = entity.next_run;
    this.last_run = entity.last_run;
    this.instruction = entity.instruction;
    this.workdir = entity.workdir;
    this.project_id = entity.project_id ?? null;
    this.watch_path = entity.watch_path;
    this.recursive = entity.recursive;
    this.watch_glob = entity.watch_glob;
    this.last_seen_mtime = entity.last_seen_mtime;
    this.last_seen_size = entity.last_seen_size;
  }

  /** The `run_agent` action, when this trigger runs an agent. */
  get runAgentAction(): TriggerActionRow | undefined {
    return this.actions.find((a) => a.action_type === 'run_agent');
  }

  /** The agent this trigger runs — the `then` sugar's, else the action's explicit target, else its parent. */
  get runAgentTypeId(): string | null {
    const explicit = this.then?.run_agent ? this.then.run_agent.agent : this.runAgentAction?.target_type_id;
    if (explicit === undefined) return null;
    const target = explicit || this.parent_type_id || '';
    return target.startsWith('agent-') ? target : null;
  }

  /** The seeded rule that stands for the message classifier (`MESSAGE_CLASSIFIER` in `trigger_types.py`). */
  get isMessageClassifier(): boolean {
    return this.uname === 'builtin_message_classifier';
  }

  /** A rule on messages arriving (docs/snippets/stream-inbox-automations.md §2). */
  get isMessageRule(): boolean {
    return this.trigger_type === 'tag' && isMessagePattern(this.tag_pattern);
  }

  // ── Automations (docs/automations.md) ──────────────────────────────────────
  // The Automations screen reaches the backend only through these. Each wraps one
  // `Trigger` action in `flow_sdk/builtin/trigger.py`; answers are the
  // `automation.*` shapes in `./automation-types`.

  /** Every automation as a sentence with its health — the whole list in one call — and what the answer
   *  warned of: a `CLOUD_UNAVAILABLE` / `CLOUD_SIGNED_OUT` warning means the rows are this machine's
   *  only — the cloud's could not be read. */
  static async overview(options: { includeInactive?: boolean } = {}): Promise<AutomationOverview> {
    const action = new ActionInfo('overview', Trigger.type, null, 'GET' as HttpMethod);
    if (options.includeInactive) action.queryParameters = { include_inactive: 'true' };
    const { data, warnings } = await dataManager.callActionWithWarnings<AutomationSummary[]>(action);
    return { rows: data ?? [], warnings };
  }

  /** One automation's full row, by id — wherever it is stored: this machine's, or the hub's for a
   *  Flowpad-cloud row (see {@link byId}). Null when neither has it. */
  static async load(triggerId: string): Promise<Trigger | null> {
    const action = byId(new ActionInfo('', Trigger.type, triggerId, 'GET' as HttpMethod));
    try {
      const row = (await dataManager.callAction<undefined, ITrigger | null>(action)) as ITrigger | null;
      return row ? new Trigger(row) : null;
    } catch (error) {
      if (isAxiosError(error) && error.response?.status === 404) return null;
      throw error;
    }
  }

  /** When a schedule (saved or still being edited) fires next, and how it reads. */
  static async nextRuns(
    schedule: { expr: string; sched_trigger_type?: string | null; timezone?: string | null },
    n = 5,
  ): Promise<NextRuns> {
    const action = new ActionInfo('next_runs', Trigger.type, null, 'GET' as HttpMethod);
    action.queryParameters = {
      expr: schedule.expr,
      sched_trigger_type: schedule.sched_trigger_type || 'cron',
      timezone: schedule.timezone || '',
      n: String(n),
    };
    return (await dataManager.callAction<undefined, NextRuns>(action)) as NextRuns;
  }

  /** The person's schedules as calendar rows between two moments: what ran, and what will. */
  static async occurrences(from: Date, to: Date): Promise<AutomationOccurrence[]> {
    const action = new ActionInfo('occurrences', Trigger.type, null, 'GET' as HttpMethod);
    action.queryParameters = { from: from.toISOString(), to: to.toISOString() };
    return ((await dataManager.callAction<undefined, AutomationOccurrence[]>(action)) as AutomationOccurrence[]) ?? [];
  }

  // ── Stream stream inbox automations (docs/snippets/stream-inbox-automations.md) ───────────────

  /**
   * A rule on messages arriving: when one lands on `sources` (every channel when none), if
   * `catch` is true of it, have `agent` do `prompt` with the message as its input. The backend
   * words the sentence into the gate's question (`Trigger.on_message`); this sends the same
   * fields `create` takes, so the screen's Save and the Python builder make the same row.
   */
  static async onMessage(rule: MessageRule): Promise<Trigger> {
    return Trigger.createAutomation(messageRuleFields({ project_id: null, ...rule }));
  }

  /** How many of the person's own rules fired in the last hour — the top-bar counter, one light call. */
  static async startedLastHour(): Promise<number> {
    const action = new ActionInfo('started_last_hour', Trigger.type, null, 'GET' as HttpMethod);
    return Number((await dataManager.callAction<undefined, number>(action)) ?? 0);
  }

  /** The fast test: ask the rule's gate about `text` or one `messageId`. Records nothing, runs nothing. */
  static async decideOn(triggerId: string, about: { text?: string; messageId?: string }): Promise<DecisionVerdict> {
    const action = new ActionInfo('decide_on', Trigger.type, triggerId, 'POST' as HttpMethod);
    action.bodyParameters = about.messageId ? { message_id: about.messageId } : { text: about.text ?? '' };
    return (await dataManager.callAction<undefined, DecisionVerdict>(action)) as DecisionVerdict;
  }

  /** The fast test for a rule not saved yet, or edited: the builder's fields and the text (or a message id). */
  static async decideSpec(spec: Partial<ITrigger>, about: { text?: string; messageId?: string }): Promise<DecisionVerdict> {
    const action = new ActionInfo('decide_spec', Trigger.type, null, 'POST' as HttpMethod);
    action.bodyParameters = {
      spec: { ...spec },
      ...(about.messageId ? { message_id: about.messageId } : { text: about.text ?? '' }),
    } as Record<string, unknown>;
    return (await dataManager.callAction<undefined, DecisionVerdict>(action)) as DecisionVerdict;
  }

  /** The try list: recent messages on the rule's sources, each with what the gate says of it. */
  static async decideOnRecent(triggerId: string, options: { limit?: number } = {}): Promise<TryRow[]> {
    const action = new ActionInfo('decide_on_recent', Trigger.type, triggerId, 'GET' as HttpMethod);
    action.queryParameters = { limit: String(options.limit ?? 20) };
    return ((await dataManager.callAction<undefined, TryRow[]>(action)) as TryRow[]) ?? [];
  }

  /** Runs newest first — one automation's, or every automation's. */
  static async runs(query: RunsQuery = {}): Promise<AutomationRun[]> {
    const action = new ActionInfo('runs', Trigger.type, null, 'GET' as HttpMethod);
    const params: Record<string, string> = {};
    if (query.triggerId) params.trigger_id = query.triggerId;
    if (query.status) params.status = query.status;
    if (query.includeTests === false) params.include_tests = 'false';
    if (query.includeDeclined) params.include_declined = 'true';
    if (query.includeBuiltin === false) params.include_builtin = 'false';
    if (query.limit) params.limit = String(query.limit);
    action.queryParameters = params;
    return ((await dataManager.callAction<undefined, AutomationRun[]>(action)) as AutomationRun[]) ?? [];
  }

  /** One run by its history row id, with its agent run's outcome. */
  static async run(runId: string): Promise<AutomationRun> {
    const action = new ActionInfo('run', Trigger.type, null, 'GET' as HttpMethod);
    action.queryParameters = { id: runId };
    return (await dataManager.callAction<undefined, AutomationRun>(action)) as AutomationRun;
  }

  /** Puts fields in the form of `automation` (null: a new one) beside the chat `processId`: unsaved, only the ones
   *  named change. */
  static async propose(processId: string, automation: string | null, form: AutomationForm): Promise<void> {
    const action = new ActionInfo('propose', Trigger.type, null, 'POST' as HttpMethod);
    action.bodyParameters = { process_id: processId, automation, form };
    await dataManager.callAction(action);
  }

  /** This automation, just saved, is the one the chat `processId` works on: the chat links it, and the page beside
   *  the chat becomes the saved automation. */
  static async linkChat(triggerId: string, processId: string): Promise<void> {
    const action = byId(new ActionInfo('link-chat', Trigger.type, triggerId, 'POST' as HttpMethod));
    action.bodyParameters = { process_id: processId };
    await dataManager.callAction(action);
  }

  /** How many messages already carry this message rule's tag and never ran it ("Run on existing"): the unread
   *  ones, or for a rule that only archives the ones still in the Stream Inbox. */
  static async existingCount(triggerId: string): Promise<number> {
    const action = new ActionInfo('run-existing', Trigger.type, triggerId, 'GET' as HttpMethod);
    return ((await dataManager.callAction<undefined, { count: number }>(action)) as { count: number }).count;
  }

  /** Runs this message rule once on each of those messages; how many it queued. */
  static async runOnExisting(triggerId: string): Promise<number> {
    const action = new ActionInfo('run-existing', Trigger.type, triggerId, 'POST' as HttpMethod);
    return ((await dataManager.callAction<undefined, { queued: number }>(action)) as { queued: number }).queued;
  }

  /**
   * *Run once now*: runs even when the automation is off and spends nothing a
   * real fire spends. `event` picks what an event automation runs with. Answers
   * at once; the run shows up in {@link Trigger.runs}.
   */
  static async runOnce(
    triggerId: string,
    event?: AutomationTestEvent | null,
    options: { messageId?: string } = {},
  ): Promise<RunOnceStarted> {
    const action = byId(new ActionInfo('test', Trigger.type, triggerId, 'POST' as HttpMethod));
    action.bodyParameters = {
      ...(event ? { event: { ...event } } : {}),
      ...(options.messageId ? { message_id: options.messageId } : {}),
    };
    return (await dataManager.callAction<undefined, RunOnceStarted>(action)) as RunOnceStarted;
  }

  /** *Check* a saved automation — would it run, and what would it do. No side effects. */
  static async check(triggerId: string, event?: AutomationTestEvent | null): Promise<AutomationCheck> {
    const action = new ActionInfo('check', Trigger.type, triggerId, 'POST' as HttpMethod);
    action.bodyParameters = event ? { event: { ...event } } : {};
    return (await dataManager.callAction<undefined, AutomationCheck>(action)) as AutomationCheck;
  }

  /** *Check* an automation that is not saved yet, from the builder's fields. */
  static async checkSpec(spec: Partial<ITrigger>, event?: AutomationTestEvent | null): Promise<AutomationCheck> {
    const action = new ActionInfo('check_spec', Trigger.type, null, 'POST' as HttpMethod);
    action.bodyParameters = { spec: { ...spec }, ...(event ? { event: { ...event } } : {}) } as Record<string, unknown>;
    return (await dataManager.callAction<undefined, AutomationCheck>(action)) as AutomationCheck;
  }

  /** Recent real events to test a saved event automation with, newest first. */
  static async samples(triggerId: string): Promise<AutomationSample[]> {
    const action = new ActionInfo('samples', Trigger.type, triggerId, 'GET' as HttpMethod);
    return ((await dataManager.callAction<undefined, AutomationSample[]>(action)) as AutomationSample[]) ?? [];
  }

  /** Recent forwarded events a pattern would receive — for an automation not saved yet. */
  static async recentEvents(pattern: string, target?: string | null): Promise<AutomationSample[]> {
    const action = new ActionInfo('recent_events', Trigger.type, null, 'GET' as HttpMethod);
    action.queryParameters = { pattern, ...(target ? { target } : {}) };
    return ((await dataManager.callAction<undefined, AutomationSample[]>(action)) as AutomationSample[]) ?? [];
  }

  /** The event bus as a map: every event type, its count since start, who listens, what they do. */
  static async busMap(): Promise<BusMap> {
    const action = new ActionInfo('bus_map', Trigger.type, null, 'GET' as HttpMethod);
    return (await dataManager.callAction<undefined, BusMap>(action)) as BusMap;
  }

  /** The pattern sandbox: would `pattern` (and a target filter) receive this event. Saves nothing. */
  static async matchPattern(
    pattern: string,
    event: { tag: string; target: string; scope?: string[] },
    targetFilter?: string | null,
  ): Promise<PatternMatch> {
    const action = new ActionInfo('match_pattern', Trigger.type, null, 'POST' as HttpMethod);
    action.bodyParameters = { pattern, event: { ...event }, ...(targetFilter ? { target_filter: targetFilter } : {}) };
    return (await dataManager.callAction<undefined, PatternMatch>(action)) as PatternMatch;
  }

  /** Fire a hub trigger now (`POST trigger/<id>/fire` on the hub) — *Run now* for a row whose source is
   *  `hub`. The hub records the fire in the row's recent fires. */
  static async fire(triggerId: string): Promise<unknown> {
    const action = byId(new ActionInfo('fire', Trigger.type, triggerId, 'POST' as HttpMethod));
    action.bodyParameters = {};
    return await dataManager.callAction<undefined, unknown>(action);
  }

  /** *Run now* for an overview row — the ONE place a row's source picks the call: the hub's fire for a
   *  hub row (it answers no run id; the lists pick the fire up on refresh), else a local run once. */
  static async runNow(
    row: { id: string; source?: string | null },
    event?: AutomationTestEvent | null,
    options: { messageId?: string } = {},
  ): Promise<RunOnceStarted> {
    if (row.source !== 'hub') return Trigger.runOnce(row.id, event, options);
    await Trigger.fire(row.id);
    return { trigger_id: row.id, background: true, detail: {} };
  }

  /** Create a schedule that runs an agent on Flowpad cloud: a hub Trigger, made through `hubReflect`. */
  static async createOnCloud(schedule: CloudSchedule): Promise<Trigger> {
    const action = new ActionInfo('create', Trigger.type, null, 'POST' as HttpMethod);
    action.hubReflect = true; // no id to route by: asking for the hub is what makes this a cloud row
    action.bodyParameters = { ...Trigger.cloudScheduleFields(schedule) } as Record<string, unknown>;
    return new Trigger((await dataManager.callAction<undefined, ITrigger>(action)) as ITrigger);
  }

  /** The fields a Flowpad cloud schedule is saved with — the hub's create and update take the same. */
  static cloudScheduleFields(schedule: CloudSchedule): Partial<ITrigger> & { name: string } {
    const agent = schedule.agent.startsWith('agent-') ? schedule.agent : `agent-${schedule.agent}`;
    return {
      name: schedule.name,
      ...(schedule.description ? { description: schedule.description } : {}),
      trigger_type: 'schedule',
      expr: schedule.expr,
      sched_trigger_type: schedule.sched_trigger_type ?? 'cron',
      timezone: schedule.timezone,
      actions: [
        {
          action_type: 'run_agent',
          target_type_id: agent,
          prompt: schedule.prompt,
          ...(schedule.deliver_to ? { deliver_to: schedule.deliver_to } : {}),
        },
      ],
      ...(schedule.runs_on ? { runs_on: schedule.runs_on } : {}),
      enabled: schedule.enabled ?? true,
      project_id: schedule.project_id ?? null,
    };
  }

  /** Create an automation from its fields (`trigger_type`, `name`, the kind's fields, `actions`). */
  static async createAutomation(fields: Partial<ITrigger> & { name: string }): Promise<Trigger> {
    const action = new ActionInfo('create', Trigger.type, null, 'POST' as HttpMethod);
    action.bodyParameters = { ...fields } as Record<string, unknown>;
    return new Trigger((await dataManager.callAction<undefined, ITrigger>(action)) as ITrigger);
  }

  /** Change an automation's fields; the backend re-arms it. */
  static async updateAutomation(triggerId: string, patch: Partial<ITrigger>): Promise<Trigger> {
    const action = byId(new ActionInfo('update', Trigger.type, triggerId, 'PATCH' as HttpMethod));
    action.bodyParameters = { ...patch } as Record<string, unknown>;
    return new Trigger((await dataManager.callAction<undefined, ITrigger>(action)) as ITrigger);
  }

  /** Switch an automation on or off. */
  static async setEnabled(triggerId: string, enabled: boolean): Promise<Trigger> {
    return Trigger.updateAutomation(triggerId, { enabled });
  }

  /** A package (the agent or wizard whose folder holds the rules) is one switch: every rule of it on or off on
   *  this machine (`POST trigger/set-package-on`). Answers how many changed. */
  static async setPackageEnabled(parentTypeId: string, on: boolean): Promise<number> {
    const action = new ActionInfo('set-package-on', Trigger.type, null, 'POST' as HttpMethod);
    action.bodyParameters = { parent_type_id: parentTypeId, on };
    const data = await dataManager.callAction<{ parent_type_id: string; on: boolean }, { changed: number }>(action);
    return data?.changed ?? 0;
  }

  /** End an automation now (status `cancelled`): it never runs again; the row and its runs stay. */
  static async cancel(triggerId: string): Promise<void> {
    await dataManager.callAction(byId(new ActionInfo('cancel', Trigger.type, triggerId, 'POST' as HttpMethod)));
  }

  /** Delete an automation; the backend disarms it first. */
  static async remove(triggerId: string): Promise<void> {
    const action = byId(new ActionInfo('delete', Trigger.type, triggerId, 'DELETE' as HttpMethod));
    await dataManager.callAction(action);
  }

  /** An agent rule's `trigger.py`. Rejects (404) for any other kind. */
  static async getCode(triggerId: string): Promise<string> {
    const action = new ActionInfo('trigger-content', Trigger.type, triggerId, 'GET' as HttpMethod);
    const data = (await dataManager.callAction<undefined, { content?: string }>(action)) as { content?: string } | null;
    return data?.content ?? '';
  }

  static async setCode(triggerId: string, content: string): Promise<void> {
    const action = new ActionInfo('trigger-content', Trigger.type, triggerId, 'PUT' as HttpMethod);
    action.bodyParameters = { content };
    await dataManager.callAction(action);
  }

  /** Raw history rows for one rule (by its name), newest first. Prefer {@link Trigger.runs}. */
  static async log(triggerId: string, options: { limit?: number; triggeredOnly?: boolean } = {}): Promise<TriggerLogRow[]> {
    const action = new ActionInfo('log', Trigger.type, triggerId, 'GET' as HttpMethod);
    action.queryParameters = {
      limit: String(options.limit ?? 500),
      triggered_only: options.triggeredOnly ? 'true' : 'false',
    };
    return ((await dataManager.callAction<undefined, TriggerLogRow[]>(action)) as TriggerLogRow[]) ?? [];
  }

  /**
   * Discover all activation rules from the filesystem and sync them as Trigger entities.
   * Calls GET /api/v1/graph/trigger/discover
   */
  static async discover(): Promise<Trigger[]> {
    const action = new ActionInfo('discover', Trigger.type, null, 'GET' as HttpMethod);
    const response = await dataManager.callAction<undefined, ITrigger[]>(action);
    return (response as ITrigger[] || []).map((d) => new Trigger(d));
  }

  /**
   * List all triggers
   */
  static async list(): Promise<Trigger[]> {
    const request = new QueryRequest({
      type: Trigger.type,
      query: null,
      scope: [],
    });
    return await Trigger.query(request, true); // invalidate cache to get fresh data
  }

  /**
   * Check if the hook data matches this trigger's mask
   *
   * Uses simple key-value matching. All key-value pairs in the mask must
   * exactly match the corresponding fields in the hook data.
   */
  match(hookData: HookEventData): boolean {
    if (!this.enabled) {
      return false;
    }

    for (const [key, expectedValue] of Object.entries(this.mask)) {
      const actualValue = (hookData as any)[key];

      if (actualValue === undefined) {
        return false;
      }

      if (actualValue !== expectedValue) {
        return false;
      }
    }

    return true;
  }

  /**
   * Get all agent hooks connected to this trigger
   */
  async getAgentHooks(): Promise<AgentHook[]> {
    if (!this.id) {
      throw new Error('Cannot get agent hooks for unsaved Trigger');
    }

    const action = new ActionInfo('agent_hook', Trigger.type, this.id, 'GET' as HttpMethod);
    const response = await dataManager.callAction<undefined, AgentHook[]>(action);

    if (response && Array.isArray(response)) {
      return response.map((data: any) => new AgentHook(data));
    }
    return [];
  }

  /**
   * Connect this trigger to an agent hook
   */
  async connectToAgentHook(agentHook: AgentHook | TypeId): Promise<void> {
    if (!this.id) {
      throw new Error('Cannot connect unsaved Trigger');
    }

    const hookId = agentHook instanceof AgentHook ? agentHook.id : agentHook.id;
    if (!hookId) {
      throw new Error('Cannot connect to AgentHook without ID');
    }

    const action = new ActionInfo('agent_hook', Trigger.type, this.id, 'POST' as HttpMethod);
    action.subpath = RelationshipSubAction.ADD;
    action.bodyParameters = {
      agent_hook_id: { type: AgentHook.type, id: hookId },
    };
    await dataManager.callAction(action);
  }

  /**
   * Disconnect this trigger from an agent hook
   */
  async disconnectFromAgentHook(agentHook: AgentHook | TypeId): Promise<void> {
    if (!this.id) {
      throw new Error('Cannot disconnect unsaved Trigger');
    }

    const hookId = agentHook instanceof AgentHook ? agentHook.id : agentHook.id;
    if (!hookId) {
      throw new Error('Cannot disconnect from AgentHook without ID');
    }

    const action = new ActionInfo('agent_hook', Trigger.type, this.id, 'POST' as HttpMethod);
    action.subpath = RelationshipSubAction.REMOVE;
    action.bodyParameters = {
      agent_hook_id: { type: AgentHook.type, id: hookId },
    };
    await dataManager.callAction(action);
  }
}

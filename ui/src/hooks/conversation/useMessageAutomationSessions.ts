/**
 * The sessions automations started on this conversation's messages, by message id — the chip on a
 * message rides the `AgenticProcess` (an entity, live over the socket), never the automation's run row
 * (`trigger.*` is not forwarded to the app). One live query per conversation, grouped client-side by the
 * `flow_message-<id>` chip the launch stamped, the same shape as `useMessageTasks`.
 */
import { useMemo, useRef } from 'react';
import {
  AgenticProcess,
  Conversation,
  ExpressionNode,
  FlowMessage,
  QueryFilter,
  QueryRequest,
  SessionStatus,
  Trigger,
  TypeId,
  WorkerStatus,
  isSessionError,
  isTurnError,
  isWorking,
  statusFamily,
  type AutomationMark,
} from '@sdk';
import { useEntitiesQuery, useEntity } from '@sdk/react/hooks';
import { AUTOMATE_ROLE, SENT_ROLE, SESSION_ROLE } from '@src/components/conversation/conversation-session-role';

const NONE: AgenticProcess[] = [];
const NO_ANSWERS: FlowMessage[] = [];

/** What a session says about the rule that started it (`context_data["automation"]`, Python side). */
export interface AutomationLineage {
  trigger_id?: string;
  run_id?: string | null;
  name?: string;
  reason?: string;
  confidence?: number;
  subject_id?: string;
}

export function automationLineage(process: AgenticProcess | null | undefined): AutomationLineage | null {
  const raw = (process?.context_data as { automation?: AutomationLineage } | undefined)?.automation;
  return raw && typeof raw === 'object' ? raw : null;
}

/** Where an automation's session stands: its turn in flight (`busy`), done, or failed — the run's own state,
 *  never inferred from what it returned. */
export type AutomationState = 'working' | 'done' | 'failed';

export function automationState(process: AgenticProcess): AutomationState {
  const status = String(process.status ?? '');
  if (isSessionError(status)) return 'failed';
  return isWorking(status) ? 'working' : 'done';
}

/** What the session handed back — its declared output, kept as `<output>/<kind>.value.json` (`output_value`,
 *  Python `process_io.keep_value`) — as a chip label (the file's kind) and its path. None until there is one. */
export function returnedValue(process: AgenticProcess): { label: string; path: string } | null {
  const path = (process.context_data as { output_value?: unknown } | undefined)?.output_value;
  if (typeof path !== 'string' || !path) return null;
  return { label: (path.split('/').pop() ?? path).replace(/\.value\.json$/, ''), path };
}

const LATEST = ['latest'];
const latestKey = () => LATEST;

/** The newest session of a set (by `created_date`, as `newestBy` orders), or none. */
export function latestSession(sessions: ReadonlyMap<string, AgenticProcess>): AgenticProcess | null {
  return newestBy([...sessions.values()], latestKey, byRule).get('latest') ?? null;
}

const messageIdsWhere = (process: AgenticProcess, keep: (role: unknown) => boolean): string[] =>
  (process.sharedContextEntities ?? [])
    .filter((tid) => tid.type === FlowMessage.type && keep(process.getContextEntryData(tid)?.role))
    .map((tid) => String(tid.id));

/** The messages a session was started on — its `flow_message-` context chips, minus the messages it sent and
 *  the one it was asked to automate. */
export function sessionMessageIds(process: AgenticProcess): string[] {
  return messageIdsWhere(process, (role) => role !== SENT_ROLE.role && role !== AUTOMATE_ROLE.role);
}

/** The message a session was asked to automate ("Automate messages like this"). */
export function automateMessageIds(process: AgenticProcess): string[] {
  return messageIdsWhere(process, (role) => role === AUTOMATE_ROLE.role);
}

/** Where an "Automate messages like this" session stands. `ready` only once it linked the automation it made
 *  (the auto-stream-inbox skill does, on create): a turn that ended without one stopped to ask — `needs_you`. */
type AutomateState = 'working' | 'ready' | 'needs_you' | 'failed';

/** The session built an automation: one is linked in its context. */
const madeAutomation = (process: AgenticProcess): boolean =>
  (process.sharedContextEntities ?? []).some((tid) => tid.type === Trigger.type);

/** Opened, and nobody has written in it yet: `ready` with a worker that has said nothing. */
const notBegun = (process: AgenticProcess): boolean =>
  String(process.status ?? '') === SessionStatus.READY &&
  (!process.worker_status || process.worker_status === WorkerStatus.INITIALIZING);

export function automateState(process: AgenticProcess): AutomateState {
  const status = String(process.status ?? '');
  if (isWorking(status) || statusFamily(status) === 'starting') return 'working';
  if (madeAutomation(process)) return 'ready';
  return isSessionError(status) || isTurnError(status) ? 'failed' : 'needs_you';
}

/** The conversation a session is keyed to (`target_typeid_str`) — zero or one key. */
function sessionConversationIds(process: AgenticProcess): string[] {
  const target = String(process.target_typeid_str ?? '');
  return target.startsWith('conversation-') ? [target.slice('conversation-'.length)] : [];
}

const byRule = (p: AgenticProcess) => !!automationLineage(p);
const byHand = (p: AgenticProcess) => !automationLineage(p);
/** A chat automating a message like one of its own. One nobody wrote in yet says nothing on the message. */
export const asksToAutomate = (p: AgenticProcess) => byHand(p) && automateMessageIds(p).length > 0 && !notBegun(p);

/** The newest row per key (a session, a message) among those `keep` admits (newest wins: a rule run twice on one
 *  message shows its latest). */
export function newestBy<T extends Pick<AgenticProcess, 'created_date'>>(
  rows: readonly T[],
  keysOf: (row: T) => string[],
  keep: (row: T) => boolean,
): Map<string, T> {
  const out = new Map<string, T>();
  const kept = rows.filter(keep);
  kept.sort((a, b) => String(a.created_date ?? '').localeCompare(String(b.created_date ?? '')));
  for (const row of kept) for (const key of keysOf(row)) out.set(key, row);
  return out;
}

/** What a chip and the lifecycle line read of a session — the map is the same while this is. */
const signature = (sessions: ReadonlyMap<string, AgenticProcess>): string =>
  [...sessions]
    .map(([key, p]) => `${key}=${p.id}:${madeAutomation(p) ? 1 : 0}:${String(p.status ?? '')}:${p.name ?? ''}:${p.busy ? 1 : 0}:${String(p.context_data?.output_value ?? '')}`)
    .join('|');

/** The newest sessions per key, as ONE map for as long as nothing a reader shows has changed: the live query
 *  hands a new list on every change to any session of the conversation, and a new map would re-walk the feed. */
function useNewestBy(
  processes: readonly AgenticProcess[],
  keysOf: (p: AgenticProcess) => string[],
  keep: (p: AgenticProcess) => boolean = byRule,
): ReadonlyMap<string, AgenticProcess> {
  const held = useRef<{ map: ReadonlyMap<string, AgenticProcess>; signature: string } | null>(null);
  return useMemo(() => {
    const map = newestBy(processes, keysOf, keep);
    const sig = signature(map);
    if (held.current?.signature !== sig) held.current = { map, signature: sig };
    return held.current.map;
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `keysOf` and `keep` are module constants at every call site
  }, [processes]);
}

/** Every session keyed to this conversation (`target_typeid_str`) — live. */
function useConversationProcesses(conversationId: string | null | undefined): readonly AgenticProcess[] {
  const request = useMemo(
    () =>
      new QueryRequest({
        type: AgenticProcess.type,
        scope: [],
        name: `automationSessions:${conversationId ?? 'none'}`,
        query: new QueryFilter({ match: { target_typeid_str: `conversation-${conversationId || '__none__'}` } }),
      }),
    [conversationId],
  );
  const { data: processes = NONE } = useEntitiesQuery<AgenticProcess>(request, { enabled: !!conversationId });
  return processes;
}

/** The sessions the conversation links with this role in its context (`SESSION_ROLE`: its own sessions; `PLAN_ROLE`:
 *  its plan-implementation sessions) — live, fetched by id. A session that wrote into the conversation from
 *  elsewhere (a chat running `flow conversation send`) is keyed to its own target, so a target query misses it;
 *  the conversation's link is what finds it. */
export function useLinkedSessions(
  conversationId: string | null | undefined,
  role: string = SESSION_ROLE.role,
): readonly AgenticProcess[] {
  const convTypeId = useMemo(() => (conversationId ? new TypeId(Conversation.type, conversationId) : null), [conversationId]);
  const { data: conversation } = useEntity<Conversation>(convTypeId);
  const key = (conversation?.contextOfType(AgenticProcess.type, 'shared') ?? [])
    .filter((tid) => conversation?.getContextEntryData(tid)?.role === role)
    .map((tid) => String(tid.id))
    .sort()
    .join(',');
  const request = useMemo(
    () =>
      new QueryRequest({
        type: AgenticProcess.type,
        scope: [],
        name: `${role}Sessions:${conversationId ?? 'none'}:${key}`,
        query: { match: { op: '$IN', operands: ['id', key ? key.split(',') : []] } },
      }),
    [conversationId, key, role],
  );
  const { data: processes = NONE } = useEntitiesQuery<AgenticProcess>(request, { enabled: !!key });
  return key ? processes : NONE;
}

/** The newest session per message: started by a rule (`automation`) and started by hand from the message's
 *  ⋮ menu (`manual`). The conversation's own session (`SESSION_ROLE`) is its header worker, never a message's:
 *  messages it was once reused from or wrote carry no chip for it. */
export function useMessageSessions(conversationId: string | null | undefined): {
  automation: ReadonlyMap<string, AgenticProcess>;
  manual: ReadonlyMap<string, AgenticProcess>;
  /** Asked to automate messages like it ("Automate messages like this"). */
  automate: ReadonlyMap<string, AgenticProcess>;
} {
  const targeted = useConversationProcesses(conversationId);
  // Only the ids of the conversation's own sessions are needed — read from its context, no query.
  const convTypeId = useMemo(() => (conversationId ? new TypeId(Conversation.type, conversationId) : null), [conversationId]);
  const { data: conversation } = useEntity<Conversation>(convTypeId);
  const ownKey = (conversation?.contextOfType(AgenticProcess.type, 'shared') ?? [])
    .filter((tid) => conversation?.getContextEntryData(tid)?.role === SESSION_ROLE.role)
    .map((tid) => String(tid.id))
    .join(',');
  const processes = useMemo(() => {
    const own = new Set(ownKey.split(','));
    return targeted.filter((p) => !own.has(p.id));
  }, [targeted, ownKey]);
  const automation = useNewestBy(processes, sessionMessageIds);
  const manual = useNewestBy(processes, sessionMessageIds, byHand);
  const automate = useNewestBy(processes, automateMessageIds, asksToAutomate);
  return { automation, manual, automate };
}

export function useMessageAutomationSessions(
  conversationId: string | null | undefined,
): ReadonlyMap<string, AgenticProcess> {
  return useNewestBy(useConversationProcesses(conversationId), sessionMessageIds);
}

const runIds = (p: AgenticProcess): string[] => {
  const run = automationLineage(p)?.run_id;
  return run ? [run] : [];
};

/** The session of each automation run in this conversation, by the run's id (its newest, when a run started
 *  several): the tag menu shows a run by its session. No conversation id → no query. */
export function useRunSessions(conversationId: string | null | undefined): ReadonlyMap<string, AgenticProcess> {
  const processes = useConversationProcesses(conversationId);
  return useMemo(() => newestBy(processes, runIds, byRule), [processes]);
}

const NO_IDS: readonly string[] = [];

/** What the rows of a list of conversations say about automations, per conversation: the newest session a rule
 *  started (`runs`) and the newest one asked to automate a message (`automate`) — ONE `$IN` query over
 *  `target_typeid_str`, the way the rows' messages are batched. */
export function useConversationAutomationMarks(conversationIds: readonly string[]): {
  runs: ReadonlyMap<string, AgenticProcess>;
  automate: ReadonlyMap<string, AgenticProcess>;
} {
  const key = [...new Set(conversationIds)].sort().join(',');
  const request = useMemo(() => {
    const ids = key ? key.split(',').map((id) => `conversation-${id}`) : NO_IDS;
    return new QueryRequest({
      type: AgenticProcess.type,
      scope: [],
      name: `automationMarks:${ids.length}:${key.slice(0, 64)}`,
      // The same plain `$IN` form the row hydrator sends (`EntityBatchHydrator`).
      query: { match: { op: '$IN', operands: ['target_typeid_str', [...ids]] } },
    });
  }, [key]);
  const { data: processes = NONE } = useEntitiesQuery<AgenticProcess>(request, { enabled: !!key });
  const runs = useNewestBy(processes, sessionConversationIds);
  const automate = useNewestBy(processes, sessionConversationIds, asksToAutomate);
  return { runs, automate };
}

/** What an automation answered privately in these conversations and still waits for the person to share or dismiss: the
 *  newest answer's mark, per conversation — ONE query, as above. */
export function usePrivateAnswers(conversationIds: readonly string[]): ReadonlyMap<string, AutomationMark> {
  const key = [...new Set(conversationIds)].sort().join(',');
  const request = useMemo(
    () =>
      new QueryRequest({
        type: FlowMessage.type,
        scope: [],
        name: `privateAnswers:${key.slice(0, 64)}`,
        query: new QueryFilter({
          match: new ExpressionNode({
            op: '$AND',
            operands: [
              new ExpressionNode({ op: '$EQ', operands: ['draft_options.private', true] }),
              new ExpressionNode({ op: '$IN', operands: ['conversation_id', key.split(',')] }),
            ],
          }),
        }),
      }),
    [key],
  );
  const { data: answers = NO_ANSWERS } = useEntitiesQuery<FlowMessage>(request, { enabled: !!key });
  return useMemo(() => {
    const newest = newestBy(answers, (a) => (a.conversation_id ? [a.conversation_id] : []), (a) => !!a.writtenByAutomation);
    return new Map([...newest].map(([id, answer]) => [id, answer.writtenByAutomation!]));
  }, [answers]);
}

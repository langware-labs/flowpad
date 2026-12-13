/**
 * Which agent a live frame belongs to (FLOWPAD-2352).
 *
 * A subagent's frames carry `parent-tool-use-id`, the `tool-use-id` of the call that started
 * it; main-agent frames do not.
 */
import { FlowData, FlowElementTypes } from '@sdk';

import { transcriptEntry } from './transcriptEntry';

export const PARENT_CALL_ATTRIBUTE = 'parent-tool-use-id';

/** The call that started the agent this frame came from; `undefined` for the main agent. */
export function parentCallOf(fd: FlowData): string | undefined {
  return fd.attributes[PARENT_CALL_ATTRIBUTE] || undefined;
}

export function isSpawnCall(fd: FlowData): boolean {
  const kind = transcriptEntry(fd)?.kind || fd.attributes['subtype'];
  return fd.elementType === FlowElementTypes.TOOL_CALL && kind === 'agent_spawn';
}

/** The subagent's description as the caller worded it, else its type. */
export function subagentName(call: FlowData | undefined): string {
  const entry = call ? transcriptEntry(call) : null;
  const data = call?.data as { input?: { description?: unknown } } | undefined;
  const name = entry?.description || data?.input?.description || entry?.agent_type;
  return typeof name === 'string' && name ? name : 'Subagent';
}

export interface Subagent {
  /** The `tool-use-id` of the call that first started it; its frames carry this, resumed runs included. */
  id: string;
  name: string;
  /** The subagent's own frames, in arrival order. */
  events: FlowData[];
  /** How its latest run stands. `null`: nothing says yet, so it runs for as long as the turn does. */
  state: 'running' | 'done' | 'stopped' | null;
  /** How many times it has been started: a resumed subagent is a new run. */
  runs: number;
  startedAt: number | null;
  /** What its call answered with: the only output of a subagent whose CLI does not stream it. */
  result: string;
}

function isTurnStart(fd: FlowData): boolean {
  return fd.elementType === FlowElementTypes.USER_MESSAGE && !parentCallOf(fd) && fd.attributes['is-meta'] !== 'true';
}

/** A result's text, without the envelope OpenCode wraps a task's answer in. */
function resultText(fd: FlowData): string {
  const text = String(fd.content ?? '');
  return (/<task_result>([\s\S]*?)<\/task_result>/.exec(text)?.[1] ?? text).trim();
}

/**
 * This turn's subagents, and any still running from an earlier one, nested ones included, as one
 * flat list in start order.
 *
 * The CLI's `task_started` / `task_notification` events say when a run starts and ends: a
 * background subagent outlives both its call's result and the turn. Without them (other CLIs),
 * the call's result means done.
 */
export function listSubagents(items: readonly FlowData[]): Subagent[] {
  const agents = new Map<string, Subagent>();
  /** Task id to subagent id: a resumed run is announced under the call that resumed it. */
  const tasks = new Map<string, string>();
  let thisTurn = new Set<string>();
  const agent = (id: string): Subagent => {
    let found = agents.get(id);
    if (!found) {
      found = { id, name: subagentName(undefined), events: [], state: null, runs: 0, startedAt: null, result: '' };
      agents.set(id, found);
    }
    thisTurn.add(id);
    return found;
  };
  const startedAt = (fd: FlowData) => Date.parse(fd.timestamp ?? '') || null;

  for (const fd of items) {
    if (isTurnStart(fd)) thisTurn = new Set();
    const parent = parentCallOf(fd);
    if (parent) agent(parent).events.push(fd);

    const taskId = fd.attributes['task-id'];
    if (taskId) {
      const subtype = fd.attributes['subtype'];
      if (subtype === 'task_started' && fd.attributes['task-type'] === 'local_agent') {
        const description = fd.attributes['task-description'];
        const callId = fd.attributes['task-call-id'];
        // A resume whose first run this stream no longer holds is matched by its description.
        const id =
          tasks.get(taskId) ??
          (agents.has(callId) ? callId : [...agents.values()].find((a) => a.name === description)?.id) ??
          callId;
        tasks.set(taskId, id);
        const run = agent(id);
        if (description && run.name === subagentName(undefined)) run.name = description;
        run.state = 'running';
        run.runs += 1;
        run.startedAt = startedAt(fd);
      } else if (subtype === 'task_notification') {
        const id = tasks.get(taskId);
        if (id) agent(id).state = fd.attributes['task-status'] === 'completed' ? 'done' : 'stopped';
      }
      continue;
    }

    const callId = fd.attributes['tool-use-id'];
    if (!callId) continue;
    if (isSpawnCall(fd)) {
      const spawned = agent(callId);
      spawned.name = subagentName(fd);
      spawned.startedAt ??= startedAt(fd);
    } else if (fd.elementType === FlowElementTypes.TOOL_RESULT) {
      const spawned = agents.get(callId);
      if (!spawned) continue;
      spawned.result = resultText(fd);
      // A background launch answers at once; only an untracked subagent is done by its result.
      if (!spawned.runs) spawned.state = 'done';
    }
  }
  return [...agents.values()].filter((a) => thisTurn.has(a.id) || a.state === 'running');
}

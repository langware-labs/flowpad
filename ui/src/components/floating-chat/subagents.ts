/**
 * Which agent a live frame belongs to (FLOWPAD-2352).
 *
 * A subagent's frames carry `owned_by_agent`, the `tool-use-id` of the call that started it;
 * main-agent frames do not.
 */
import { FlowData, FlowElementTypes } from '@sdk';

import { transcriptEntry } from './transcriptEntry';

const OWNER_ATTRIBUTE = 'owned_by_agent';

const DEFAULT_NAME = 'Subagent';

/** The call that started the subagent this frame came from; `undefined` for the main agent. */
export function ownerOf(fd: FlowData): string | undefined {
  return fd.attributes[OWNER_ATTRIBUTE] || undefined;
}

export function isSpawnCall(fd: FlowData): boolean {
  const kind = transcriptEntry(fd)?.kind || fd.attributes['subtype'];
  return fd.elementType === FlowElementTypes.TOOL_CALL && kind === 'agent_spawn';
}

/** The subagent's description as the caller worded it, else its type: on the call's opening tag. */
export function subagentName(call: FlowData): string {
  return call.attributes['agent-description'] || DEFAULT_NAME;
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
  result: FlowData | null;
}

const REPLY_TYPES = new Set<string>([FlowElementTypes.CHAT, FlowElementTypes.TEXT]);

/** Its last reply, else what its call answered (without the envelope OpenCode wraps a task's answer in). */
export function lastWords(agent: Subagent): string {
  for (let i = agent.events.length - 1; i >= 0; i--) {
    const fd = agent.events[i];
    if (REPLY_TYPES.has(fd.elementType)) return String(fd.content ?? '').trim();
  }
  const text = String(agent.result?.content ?? '');
  return (/<task_result>([\s\S]*?)<\/task_result>/.exec(text)?.[1] ?? text).trim();
}

function isTurnStart(fd: FlowData): boolean {
  return fd.elementType === FlowElementTypes.USER_MESSAGE && fd.attributes['is-meta'] !== 'true';
}

/**
 * This turn's subagents, and any still running from an earlier one, nested ones included, as one
 * flat list in start order.
 *
 * A subagent ends with its call's result. A CLI whose subagent can outlive that result (a
 * background one, or one resumed later) also sends run frames: `agent-run` ties a run's start to
 * its end, and `agent-run-state` says how it stands.
 *
 * Like the turn grouper, it reads only the frames appended since the last call, and returns the
 * same list while none of them is about a subagent. Any other change starts over.
 */
export interface SubagentTracker {
  next(items: readonly FlowData[]): Subagent[];
}

export function createSubagentTracker(): SubagentTracker {
  let prevItems: readonly FlowData[] = [];
  let list: Subagent[] = [];
  let agents = new Map<string, Subagent>();
  /** Run id to subagent id: a resumed run is announced under the call that resumed it. */
  let runOwners = new Map<string, string>();
  let thisTurn = new Set<string>();

  const agent = (id: string): Subagent => {
    let found = agents.get(id);
    if (!found) {
      found = { id, name: DEFAULT_NAME, events: [], state: null, runs: 0, startedAt: null, result: null };
      agents.set(id, found);
    }
    thisTurn.add(id);
    return found;
  };
  const startedAt = (fd: FlowData) => Date.parse(fd.timestamp ?? '') || null;

  /** Reads one frame; true when it is about a subagent or starts a turn. */
  const consume = (fd: FlowData): boolean => {
    const owner = ownerOf(fd);
    if (owner) agent(owner).events.push(fd);

    const runId = fd.attributes['agent-run'];
    if (runId) {
      const state = fd.attributes['agent-run-state'];
      if (state === 'running') {
        const description = fd.attributes['agent-description'];
        const callId = fd.attributes['agent-run-call'];
        // A resume whose first run this stream no longer holds is matched by its description.
        const id =
          runOwners.get(runId) ??
          (agents.has(callId) ? callId : [...agents.values()].find((a) => a.name === description)?.id) ??
          callId;
        runOwners.set(runId, id);
        const run = agent(id);
        if (description && run.name === DEFAULT_NAME) run.name = description;
        run.state = 'running';
        run.runs += 1;
        run.startedAt = startedAt(fd);
      } else {
        const id = runOwners.get(runId);
        if (id) agent(id).state = state === 'done' ? 'done' : 'stopped';
      }
      return true;
    }

    const callId = fd.attributes['tool-use-id'];
    if (callId && isSpawnCall(fd)) {
      const spawned = agent(callId);
      spawned.name = subagentName(fd);
      spawned.startedAt ??= startedAt(fd);
      return true;
    }
    const spawned = callId ? agents.get(callId) : undefined;
    if (spawned && fd.elementType === FlowElementTypes.TOOL_RESULT) {
      spawned.result = fd;
      // A background launch answers at once; only a subagent without run frames ends with its result.
      if (!spawned.runs) spawned.state = fd.attributes['is_error'] === 'true' ? 'stopped' : 'done';
      return true;
    }
    if (!owner && isTurnStart(fd)) {
      thisTurn = new Set();
      return true;
    }
    return !!owner;
  };

  return {
    next(items) {
      const appended = items.length >= prevItems.length && prevItems.every((fd, i) => items[i] === fd);
      if (!appended) {
        agents = new Map();
        runOwners = new Map();
        thisTurn = new Set();
      }
      let changed = !appended;
      for (let i = appended ? prevItems.length : 0; i < items.length; i++) changed = consume(items[i]) || changed;
      prevItems = items;
      if (changed) list = [...agents.values()].filter((a) => thisTurn.has(a.id) || a.state === 'running');
      return list;
    },
  };
}

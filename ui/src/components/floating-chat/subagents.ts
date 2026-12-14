/**
 * Which agent a live frame belongs to (FLOWPAD-2352).
 *
 * A subagent's frames carry `owned_by_agent`, the `tool-use-id` of the call that started it;
 * main-agent frames do not. Its turn ends like the main one: with a RESULT and an END, owned by it.
 */
import { FlowData, FlowDataAttribute, FlowDataSource, FlowElementTypes } from '@sdk';

import { transcriptEntry } from './transcriptEntry';

const DEFAULT_NAME = 'Subagent';

/** The call that started the subagent this frame came from; `undefined` for the main agent. */
export function ownerOf(fd: FlowData): string | undefined {
  return fd.attributes[FlowDataAttribute.OWNED_BY_AGENT] || undefined;
}

export function isSpawnCall(fd: FlowData): boolean {
  const kind = transcriptEntry(fd)?.kind || fd.attributes['subtype'];
  return fd.elementType === FlowElementTypes.TOOL_CALL && kind === 'agent_spawn';
}

/** The subagent's description as the caller worded it, else its type: on the call's opening tag. */
export function subagentName(call: FlowData): string {
  return call.attributes['agent-description'] || DEFAULT_NAME;
}

/** One subagent of a live session and its own substream of frames, as the composer's list shows it. */
export interface SubagentSubstream {
  /** The `tool-use-id` of the call that first started it; its frames carry this, resumed runs included. */
  id: string;
  name: string;
  /** The subagent's own frames, in arrival order. */
  events: FlowData[];
  /** How its latest run stands. `null`: its turn has not ended, so it runs for as long as the main one does. */
  state: 'running' | 'done' | 'stopped' | null;
  /** Whether its latest RESULT reported a failure: its END then means stopped, not done. */
  failed: boolean;
  /** How many times it has started again after its turn ended: a resumed subagent is a new run. */
  runs: number;
  /** When its latest run started, on the BROWSER's clock (its elapsed is measured against the browser's now). */
  startedAt: number | null;
  /** What its call answered with: the only output of a subagent whose CLI does not stream it. */
  result: FlowData | null;
}

const REPLY_TYPES = new Set<string>([FlowElementTypes.CHAT, FlowElementTypes.TEXT]);

/** Its last reply, else what its call answered (without the envelope OpenCode wraps a task's answer in). */
export function lastWords(agent: SubagentSubstream): string {
  for (let i = agent.events.length - 1; i >= 0; i--) {
    const fd = agent.events[i];
    if (REPLY_TYPES.has(fd.elementType)) return String(fd.content ?? '').trim();
  }
  const text = String(agent.result?.content ?? '');
  return (/<task_result>([\s\S]*?)<\/task_result>/.exec(text)?.[1] ?? text).trim();
}

/** Whether its own stream has anything to show beyond its turn's RESULT and END: a CLI that streams
 * none of a subagent's output (Codex, OpenCode) leaves it only those. */
export function hasOutput(agent: SubagentSubstream): boolean {
  return agent.events.some((fd) => fd.elementType !== FlowElementTypes.RESULT && fd.elementType !== FlowElementTypes.END);
}

function isTurnStart(fd: FlowData): boolean {
  return fd.elementType === FlowElementTypes.USER_MESSAGE && fd.attributes['is-meta'] !== 'true';
}

/**
 * This turn's subagents, and any still running from an earlier one, nested ones included, as one
 * flat list in start order.
 *
 * A subagent runs until its own END; its RESULT says whether it failed. A prompt it gets after that
 * (a resumed subagent) starts a new run.
 *
 * Like the turn grouper, it reads only the frames appended since the last call, and returns the
 * same list while none of them is about a subagent. Any other change starts over.
 */
export interface SubagentTracker {
  next(items: readonly FlowData[]): SubagentSubstream[];
}

export function createSubagentTracker(): SubagentTracker {
  let prevItems: readonly FlowData[] = [];
  let list: SubagentSubstream[] = [];
  let agents = new Map<string, SubagentSubstream>();
  let thisTurn = new Set<string>();
  /** The browser's now minus the host's `t`, from the freshest live frame: a frame's `t` is the host's
   * clock, which may differ from the browser's. `null` until a live frame arrives (history only). */
  let hostLag: number | null = null;

  const agent = (id: string): SubagentSubstream => {
    let found = agents.get(id);
    if (!found) {
      found = { id, name: DEFAULT_NAME, events: [], state: null, failed: false, runs: 0, startedAt: null, result: null };
      agents.set(id, found);
    }
    thisTurn.add(id);
    return found;
  };
  /** A frame's host `t`, or NaN when it has none. */
  const hostTime = (fd: FlowData) => Date.parse(fd.timestamp ?? '');
  /** A live frame says how far the host's clock is from the browser's. Not a history row, which
   * arrived long after its `t`, nor an optimistic echo, whose `t` is only an ordering key. */
  const noteHostLag = (fd: FlowData | undefined) => {
    const live = fd && fd.source !== FlowDataSource.History && !fd.isOptimisticEcho ? hostTime(fd) : NaN;
    if (!Number.isNaN(live)) hostLag = Math.min(hostLag ?? Infinity, Date.now() - live);
  };
  /** When the frame was made, on the browser's clock; the host's own when no live frame says how far apart they are. */
  const startedAt = (fd: FlowData) => {
    const host = hostTime(fd);
    return Number.isNaN(host) ? null : host + (hostLag ?? 0);
  };

  /** Reads one frame; true when it is about a subagent or starts a turn. */
  const consume = (fd: FlowData): boolean => {
    const owner = ownerOf(fd);
    if (owner) {
      const sub = agent(owner);
      sub.events.push(fd);
      if (fd.elementType === FlowElementTypes.RESULT) sub.failed = fd.attributes['outcome'] === 'error';
      else if (fd.elementType === FlowElementTypes.END) sub.state = sub.failed ? 'stopped' : 'done';
      else if (sub.state && sub.state !== 'running' && isTurnStart(fd)) {
        sub.state = 'running';
        sub.runs += 1;
        sub.startedAt = startedAt(fd);
      }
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
        thisTurn = new Set();
      }
      let changed = !appended;
      noteHostLag(items[items.length - 1]);
      for (let i = appended ? prevItems.length : 0; i < items.length; i++) changed = consume(items[i]) || changed;
      prevItems = items;
      if (changed) list = [...agents.values()].filter((a) => thisTurn.has(a.id) || a.state === 'running');
      return list;
    },
  };
}

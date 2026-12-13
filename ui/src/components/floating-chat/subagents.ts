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
  /** The spawning call's `tool-use-id`. */
  id: string;
  name: string;
  /** The subagent's own frames, in arrival order. */
  events: FlowData[];
  /** Its spawning call has a result. */
  done: boolean;
  startedAt: number | null;
}

function isTurnStart(fd: FlowData): boolean {
  return fd.elementType === FlowElementTypes.USER_MESSAGE && !parentCallOf(fd) && fd.attributes['is-meta'] !== 'true';
}

/** Every subagent of the current turn, nested ones included, as one flat list in start order. */
export function listSubagents(items: readonly FlowData[]): Subagent[] {
  let turnStart = 0;
  items.forEach((fd, i) => {
    if (isTurnStart(fd)) turnStart = i;
  });
  const agents = new Map<string, Subagent>();
  const agent = (id: string): Subagent => {
    let found = agents.get(id);
    if (!found) {
      found = { id, name: subagentName(undefined), events: [], done: false, startedAt: null };
      agents.set(id, found);
    }
    return found;
  };
  for (const fd of items.slice(turnStart)) {
    const parent = parentCallOf(fd);
    if (parent) agent(parent).events.push(fd);
    const callId = fd.attributes['tool-use-id'];
    if (!callId) continue;
    if (isSpawnCall(fd)) {
      const spawned = agent(callId);
      spawned.name = subagentName(fd);
      spawned.startedAt = Date.parse(fd.timestamp ?? '') || null;
    } else if (fd.elementType === FlowElementTypes.TOOL_RESULT) {
      const spawned = agents.get(callId);
      if (spawned) spawned.done = true;
    }
  }
  return [...agents.values()];
}

/**
 * Which agent a live frame belongs to (FLOWPAD-2352).
 *
 * A subagent's frames carry `owned_by_agent`, the `tool-use-id` of the call that started it;
 * main-agent frames do not. Which subagents a session has, and how each stands, its process says
 * (`subagents`): the backend reads that from the same frames.
 */
import { FlowData, FlowDataAttribute, FlowDataSource, FlowElementTypes, type SpawnedSubagentState } from '@sdk';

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

/** A subagent as the composer shows it: what its process lists, its own frames, and when its latest
 * run started on the BROWSER's clock (its elapsed is measured against the browser's now). */
export interface ShownSubagent extends Omit<SpawnedSubagentState, 'started_at'> {
  /** Its own frames, in arrival order. */
  events: FlowData[];
  startedAt: number | null;
}

/**
 * Each subagent's own frames, keyed by the call that started it, and how far the host's clock is from
 * the browser's.
 *
 * Like the turn grouper, it reads only the frames appended since the last call; any other change
 * starts over.
 */
export interface SubagentFrames {
  next(items: readonly FlowData[]): ReadonlyMap<string, FlowData[]>;
  /** A host time (ISO) on the browser's clock; `null` when there is none. */
  browserTime(hostIso: string): number | null;
}

export function createSubagentFrames(): SubagentFrames {
  let prevItems: readonly FlowData[] = [];
  let byOwner = new Map<string, FlowData[]>();
  /** The browser's now minus the host's `t`, from the freshest live frame: a frame's `t` is the host's
   * clock, which may differ from the browser's. `null` until a live frame arrives (history only). */
  let hostLag: number | null = null;

  /** A live frame says how far the host's clock is from the browser's. Not a history row, which
   * arrived long after its `t`, nor an optimistic echo, whose `t` is only an ordering key. */
  const noteHostLag = (fd: FlowData | undefined) => {
    const live = fd && fd.source !== FlowDataSource.History && !fd.isOptimisticEcho ? Date.parse(fd.timestamp ?? '') : NaN;
    if (!Number.isNaN(live)) hostLag = Math.min(hostLag ?? Infinity, Date.now() - live);
  };

  return {
    next(items) {
      if (items !== prevItems) {
        const appended = items.length >= prevItems.length && prevItems.every((fd, i) => items[i] === fd);
        if (!appended) byOwner = new Map();
        noteHostLag(items[items.length - 1]);
        for (let i = appended ? prevItems.length : 0; i < items.length; i++) {
          const owner = ownerOf(items[i]);
          if (!owner) continue;
          const events = byOwner.get(owner) ?? [];
          events.push(items[i]);
          byOwner.set(owner, events);
        }
        prevItems = items;
      }
      return byOwner;
    },
    browserTime(hostIso) {
      const host = Date.parse(hostIso);
      return Number.isNaN(host) ? null : host + (hostLag ?? 0);
    },
  };
}

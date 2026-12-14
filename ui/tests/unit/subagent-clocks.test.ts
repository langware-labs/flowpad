/**
 * Subagents in the composer (FLOWPAD-2352): the list is the process's own (`subagents`), each with its
 * own frames; a subagent's elapsed clock is on the browser's clock, like the main one, and a
 * subagent's prompt does not restart the main one.
 */
import { renderHook } from '@testing-library/react';
import { FlowData, FlowDataAttribute, FlowElementTypes, type SpawnedSubagentState } from '@sdk';
import { afterEach, describe, expect, it, vi } from 'vitest';

// `useTurnActivity` reflects the entity over the websocket; null makes it read the fake process.
vi.mock('@src/hooks/entity-hooks', () => ({
  useEntity: () => ({ data: null }),
  useWatch: () => {},
}));

import { useSubagents } from '@src/components/entity-execution-panel/SubagentStreams';
import { useTurnActivity } from '@src/components/entity-execution-panel/hooks/useTurnActivity';
import { fakeProcess } from '../utils/fake-process';

const HOST_T0 = Date.parse('2026-08-19T12:00:00.000Z');
/** The browser's clock runs five minutes ahead of the host's. */
const SKEW = 5 * 60_000;
const at = (offsetMs: number) => new Date(HOST_T0 + offsetMs).toISOString();

const mainPrompt = () => new FlowData(FlowElementTypes.USER_MESSAGE, 'go', { t: at(0), role: 'user' });
const spawnCall = (t: string) =>
  new FlowData(FlowElementTypes.TOOL_CALL, '{}', { t, subtype: 'agent_spawn', 'tool-use-id': 'call-1', 'agent-description': 'Spell word' });
const subagentPrompt = () =>
  new FlowData(FlowElementTypes.USER_MESSAGE, 'spell it', { t: at(60_000), role: 'user', [FlowDataAttribute.OWNED_BY_AGENT]: 'call-1' });

afterEach(() => {
  vi.useRealTimers();
});

describe('subagent list', () => {
  it('shows what the process lists, each with its own frames', () => {
    const listed: SpawnedSubagentState = {
      id: 'call-1',
      name: 'Spell the word',
      state: 'running',
      runs: 1,
      started_at: at(60_000),
      last_words: '',
      has_output: true,
    };
    vi.useFakeTimers();
    vi.setSystemTime(HOST_T0 + SKEW + 60_000);
    const items = [mainPrompt(), spawnCall(at(30_000)), subagentPrompt()];
    const process = { ...fakeProcess({ frames: items }), subagents: [listed] };

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const { result } = renderHook(() => useSubagents(items, process as any));

    const [sub] = result.current.subagents;
    expect([sub.name, sub.startedAt, sub.events]).toEqual(['Spell the word', HOST_T0 + SKEW + 60_000, [items[2]]]);
  });
});

describe('main turn clock', () => {
  it("anchors at the main agent's prompt, not a later subagent's", () => {
    const process = fakeProcess({ busy: true, frames: [mainPrompt(), spawnCall(at(30_000)), subagentPrompt()] });

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const { result } = renderHook(() => useTurnActivity(process as any));

    expect(result.current.startedAt).toBe(HOST_T0);
  });
});

/**
 * Elapsed clocks with subagents (FLOWPAD-2352): a subagent's is on the browser's clock, like the
 * main one, and a subagent's prompt does not restart the main one.
 */
import { renderHook } from '@testing-library/react';
import { FlowData, FlowDataAttribute, FlowDataSource, FlowElementTypes } from '@sdk';
import { afterEach, describe, expect, it, vi } from 'vitest';

// `useTurnActivity` reflects the entity over the websocket; null makes it read the fake process.
vi.mock('@src/hooks/entity-hooks', () => ({
  useEntity: () => ({ data: null }),
  useWatch: () => {},
}));

import { createSubagentTracker } from '@src/components/floating-chat/subagents';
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

describe('subagent elapsed clock', () => {
  it('starts a live subagent at the browser time it arrived, whatever the host clock says', () => {
    vi.useFakeTimers();
    vi.setSystemTime(HOST_T0 + SKEW + 30_000);

    const [sub] = createSubagentTracker().next([mainPrompt(), spawnCall(at(30_000))]);

    expect(Date.now() - sub.startedAt!).toBe(0);
  });

  it("keeps a history-only subagent's host time: no live frame says how far the clocks are apart", () => {
    vi.useFakeTimers();
    vi.setSystemTime(HOST_T0 + SKEW + 30_000);
    const spawn = spawnCall(at(30_000));
    spawn.source = FlowDataSource.History;

    const [sub] = createSubagentTracker().next([spawn]);

    expect(sub.startedAt).toBe(HOST_T0 + 30_000);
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

/**
 * FLOWPAD-2180 — `prepareAgentSession` is the "session is set up, start" step
 * for every session opened as an agent: it embeds the vibe layer and only then
 * kicks the prompt queue, so the auto prompt `Agent.use` queued runs as turn 1
 * with the layer in place. Sending it must never make an opened session look
 * like a failed one.
 */
import { renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import {
  prepareAgentSession,
  startDeploymentSession,
  useAgentLauncher,
} from '@src/components/agents/use-agent-launcher';
import { hasLaunchWatch, releaseLaunchWatch } from '@src/components/agents/launch-watch';

const mocks = vi.hoisted(() => ({
  getById: vi.fn(),
  watch: vi.fn(),
  releaseWatch: vi.fn(),
  drainQueue: vi.fn(),
  drainById: vi.fn(),
  embed: vi.fn(),
  openShellProcess: vi.fn(),
  openDock: vi.fn(),
  query: vi.fn(),
  notifyError: vi.fn(),
}));

vi.mock('@sdk', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@sdk')>();
  class FakeAgenticProcess {
    static type = 'agentic_process';
    static getById = mocks.getById;
    static query = mocks.query;
    id: string;
    constructor(init: { id: string }) {
      this.id = init.id;
    }
    drainQueue() {
      return mocks.drainById(this.id);
    }
  }
  return { ...actual, AgenticProcess: FakeAgenticProcess };
});
vi.mock('@src/pages/flow-page/use-start-vibe-session', () => ({ embedVibeSubagent: mocks.embed }));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openShellProcess: mocks.openShellProcess, openDock: mocks.openDock } }),
}));
vi.mock('@src/notifications', () => ({ notify: { error: mocks.notifyError } }));

const PROCESS_ID = '00000000-0000-4000-8000-000000000002';

beforeEach(async () => {
  // A lease left by the previous test releases on a microtask: let it land before the reset.
  releaseLaunchWatch(PROCESS_ID);
  await new Promise((r) => setTimeout(r, 0));
  for (const fn of Object.values(mocks)) fn.mockReset();
  mocks.embed.mockResolvedValue(undefined);
  mocks.releaseWatch.mockResolvedValue(undefined);
  mocks.watch.mockResolvedValue(mocks.releaseWatch);
  mocks.drainQueue.mockResolvedValue(undefined);
  mocks.drainById.mockResolvedValue(undefined);
  mocks.openShellProcess.mockResolvedValue(undefined);
  mocks.query.mockResolvedValue([]);
  mocks.getById.mockResolvedValue({
    id: PROCESS_ID,
    deployment_id: 'dep-1',
    status: 'ready',
    watch: mocks.watch,
    drainQueue: mocks.drainQueue,
    on: () => () => undefined,
  });
});

describe('prepareAgentSession', () => {
  it('embeds the vibe layer, then kicks the queue once', async () => {
    const proc = await prepareAgentSession(PROCESS_ID);

    expect(proc).not.toBeNull();
    expect(mocks.embed).toHaveBeenCalledWith(proc, { asPersona: false });
    expect(mocks.drainQueue).toHaveBeenCalledTimes(1);
    expect(mocks.embed.mock.invocationCallOrder[0]).toBeLessThan(mocks.drainQueue.mock.invocationCallOrder[0]);
  });

  it('makes vibe the persona of a chat that is no agent', async () => {
    mocks.getById.mockResolvedValue({ ...(await mocks.getById()), deployment_id: null });
    const proc = await prepareAgentSession(PROCESS_ID);
    expect(mocks.embed).toHaveBeenCalledWith(proc, { asPersona: true });
  });

  it('swallows a refused drain: the session is still returned', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    mocks.drainQueue.mockRejectedValue(new Error('409 remote refusal'));

    const proc = await prepareAgentSession(PROCESS_ID);

    expect(proc).not.toBeNull();
    expect(warn).toHaveBeenCalled();
  });

  it('holds the launch watch as a lease: one count for two prepares, given back on release', async () => {
    await prepareAgentSession(PROCESS_ID);
    await prepareAgentSession(PROCESS_ID);

    expect(mocks.watch).toHaveBeenCalledTimes(1);
    expect(hasLaunchWatch(PROCESS_ID)).toBe(true);
    expect(mocks.releaseWatch).not.toHaveBeenCalled();

    releaseLaunchWatch(PROCESS_ID);
    await Promise.resolve();
    expect(mocks.releaseWatch).toHaveBeenCalledTimes(1);
    expect(hasLaunchWatch(PROCESS_ID)).toBe(false);
  });

  it('a prepare that fails before any view opens gives the lease back itself', async () => {
    mocks.embed.mockRejectedValue(new Error('embed failed'));

    await expect(prepareAgentSession(PROCESS_ID)).rejects.toThrow('embed failed');

    expect(hasLaunchWatch(PROCESS_ID)).toBe(false);
    await Promise.resolve();
    expect(mocks.releaseWatch).toHaveBeenCalledTimes(1);
  });

  it('still sends the queued prompt by id when the process is not readable yet', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    mocks.getById.mockResolvedValue(null);

    const proc = await prepareAgentSession(PROCESS_ID);

    expect(proc).toBeNull();
    expect(mocks.drainById).toHaveBeenCalledWith(PROCESS_ID);
  });
});

describe('startDeploymentSession', () => {
  it("starts on that deployment's machine with the auto prompt, and answers it once prepared", async () => {
    const useDeployment = vi.fn().mockResolvedValue({ process_id: PROCESS_ID });

    expect(await startDeploymentSession({ useDeployment } as never, 'dep-1')).toBe(PROCESS_ID);

    expect(useDeployment).toHaveBeenCalledWith('dep-1', true);
    expect(mocks.drainQueue).toHaveBeenCalledTimes(1);
  });
});

describe('useAgentLauncher', () => {
  it('with no chat yet: opens a new session with the auto prompt, starts it, then opens it in Vibe', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    mocks.drainQueue.mockRejectedValue(new Error('409 remote refusal'));
    const use = vi.fn().mockResolvedValue({ process_id: PROCESS_ID });
    const agent = { id: 'agent-a', typeId: 'agent-a', displayName: 'Greeter', use } as never;
    const { result } = renderHook(() => useAgentLauncher());

    await result.current.launch(agent, 'proj-1');

    expect(use).toHaveBeenCalledWith('proj-1', true, undefined);
    expect(mocks.drainQueue).toHaveBeenCalledTimes(1);
    expect(mocks.openDock.mock.calls[0][0].pointer).toBe(`agentic_process-${PROCESS_ID}`);
    expect(mocks.openDock.mock.calls[0][0].viewMode).toBe('vibe');
    expect(mocks.notifyError).not.toHaveBeenCalled();
  });

  it('with a chat already: resumes it (re-applying auto_open) instead of starting another', async () => {
    mocks.query.mockResolvedValue([{ id: PROCESS_ID, last_active_at: 1 }]);
    const use = vi.fn();
    const resume = vi.fn().mockResolvedValue(undefined);
    const agent = { id: 'agent-a', typeId: 'agent-a', displayName: 'Greeter', use, resume } as never;
    const { result } = renderHook(() => useAgentLauncher());

    await result.current.launch(agent, 'proj-1');

    expect(use).not.toHaveBeenCalled();
    expect(resume).toHaveBeenCalledWith(PROCESS_ID);
    expect(mocks.openDock.mock.calls[0][0].pointer).toBe(`agentic_process-${PROCESS_ID}`);
  });
});

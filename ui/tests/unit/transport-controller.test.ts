import { afterEach, describe, expect, it, vi } from 'vitest';
import { WorkerMode } from '@sdk/process/agentic-types';
import {
  askTransport,
  BACKGROUND_TASKS_RUNNING,
  forgetTransportAsk,
  observeTransport,
  releaseTransport,
  resetTransportState,
  subscribeTransportWaits,
  transportAsked,
  transportSwitching,
  transportWait,
  type TransportHost,
} from '@sdk/process/transport/transport-controller';

const PTY = WorkerMode.Interactive;
const CHAT = WorkerMode.CLI;
const ID = 'p-1';

/** A session whose `switch-mode` answers when the test says so. */
function session() {
  let settle: { resolve: () => void; reject: (error: Error) => void } | null = null;
  const onFailure = vi.fn();
  const switched: WorkerMode[] = [];
  const host: TransportHost = {
    switchMode: (mode) => {
      switched.push(mode);
      return new Promise<void>((resolve, reject) => (settle = { resolve, reject }));
    },
    loadHistory: () => Promise.resolve(),
    onFailure,
  };
  const see = (mode: WorkerMode | null, key: string, actual: WorkerMode, working = false) =>
    observeTransport(ID, { mode, key, actual, working, held: false }, host);
  const answer = async (outcome: 'lands' | Error) => {
    if (outcome === 'lands') settle?.resolve();
    else settle?.reject(outcome);
    await Promise.resolve();
    await Promise.resolve();
  };
  return { onFailure, switched, see, answer };
}
const BACKGROUND = new Error(`409: ${BACKGROUND_TASKS_RUNNING}`);

afterEach(() => resetTransportState());

describe('transport controller — the switch in flight', () => {
  it('is known from the ask until the server answers, in both directions', async () => {
    for (const [from, to] of [
      [PTY, CHAT],
      [CHAT, PTY],
    ]) {
      resetTransportState();
      const { see, answer } = session();
      const told = vi.fn();
      const stop = subscribeTransportWaits(told);
      see(from, 'first', from);
      expect(transportSwitching(ID)).toBeNull();

      see(to, 'second', from);
      expect(transportSwitching(ID)).toBe(to);
      expect(told).toHaveBeenCalled();

      told.mockClear();
      await answer('lands');
      expect(transportSwitching(ID)).toBeNull();
      expect(told).toHaveBeenCalled();
      stop();
    }
  });

  it('ends when the server refuses, whether it will be retried or not', async () => {
    for (const refusal of [BACKGROUND, new Error('409: a turn is in flight')]) {
      resetTransportState();
      const { onFailure, see, answer } = session();
      see(CHAT, 'first', CHAT);
      see(PTY, 'second', CHAT);
      await answer(refusal);

      expect(transportSwitching(ID)).toBeNull();
      const background = refusal.message.includes(BACKGROUND_TASKS_RUNNING);
      expect(transportWait(ID)).toBe(background ? 'background' : null);
      expect(onFailure).toHaveBeenCalledTimes(background ? 0 : 1);
    }
  });

  it('is null for a session nobody reported', () => {
    expect(transportSwitching(null)).toBeNull();
    expect(transportSwitching('unknown')).toBeNull();
  });
});

describe('transport controller — a pick where the screen states no transport', () => {
  /** A session on a PTY, shown by a workspace. */
  const inWorkspace = () => {
    const life = session();
    life.see(null, 'workspace', PTY);
    return life;
  };

  it('is answered once, and so is the next one in the same visit', async () => {
    const { switched, see, answer } = inWorkspace();
    askTransport(ID, CHAT);
    expect(transportAsked(ID)).toBe(CHAT);
    await answer('lands');
    expect(transportAsked(ID)).toBeNull();

    // The screen reports again, and something else moves the transport: not repeated.
    see(null, 'workspace', CHAT);
    see(null, 'workspace', PTY);
    expect(switched).toEqual([CHAT]);

    askTransport(ID, CHAT);
    await answer('lands');
    see(null, 'workspace', CHAT);
    askTransport(ID, PTY);
    expect(switched).toEqual([CHAT, CHAT, PTY]);
  });

  it('waits out a turn and background work like any request', async () => {
    const { switched, see, answer } = inWorkspace();
    see(null, 'workspace', PTY, true);
    askTransport(ID, CHAT);
    expect(switched).toEqual([]);
    expect(transportWait(ID)).toBe('busy');
    expect(transportAsked(ID)).toBe(CHAT);

    see(null, 'workspace', PTY);
    expect(switched).toEqual([CHAT]);
    await answer(BACKGROUND);
    expect(transportWait(ID)).toBe('background');
    expect(transportAsked(ID), 'a background refusal keeps the pick').toBe(CHAT);

    see(null, 'workspace', PTY);
    expect(switched).toEqual([CHAT, CHAT]);
  });

  it('picking the transport the session is on takes a waiting pick back', async () => {
    const { switched, see, answer } = inWorkspace();
    askTransport(ID, CHAT);
    await answer(BACKGROUND);

    askTransport(ID, PTY);
    expect(transportAsked(ID)).toBeNull();
    expect(transportWait(ID)).toBeNull();
    see(null, 'workspace', PTY);
    expect(switched).toEqual([CHAT]);
  });

  it('ends when its switch fails, when a screen states a transport, and when the session leaves', async () => {
    const failed = inWorkspace();
    askTransport(ID, CHAT);
    await failed.answer(new Error('500'));
    expect(transportAsked(ID)).toBeNull();
    failed.see(null, 'workspace', PTY);
    expect(failed.switched, 'a failed pick is not retried by itself').toEqual([CHAT]);

    resetTransportState();
    const stated = inWorkspace();
    askTransport(ID, CHAT);
    await stated.answer(BACKGROUND);
    stated.see(PTY, 'terminal', PTY);
    expect(transportAsked(ID)).toBeNull();
    stated.see(null, 'workspace', PTY);
    expect(stated.switched).toEqual([CHAT]);

    resetTransportState();
    const left = inWorkspace();
    askTransport(ID, CHAT);
    await left.answer(BACKGROUND);
    releaseTransport(ID);
    forgetTransportAsk(ID);
    left.see(null, 'workspace', PTY);
    expect(left.switched).toEqual([CHAT]);
    expect(transportWait(ID), 'the wait of a pick that is gone').toBeNull();
  });

  it('is ignored where the screen states a transport, or shows nothing', () => {
    askTransport(ID, CHAT);
    const { switched, see } = session();
    see(PTY, 'terminal', PTY);
    askTransport(ID, CHAT);
    expect(switched).toEqual([]);
    expect(transportAsked(ID)).toBeNull();
  });
});

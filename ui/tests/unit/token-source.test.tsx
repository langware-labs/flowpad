/**
 * An assistant whose token source stopped paying asks, and nothing is switched before the answer: which ways
 * on it offers, that the message held back runs once, and how the chat reads afterwards.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { EventBus, FlowData, FlowElementTypes, type SourceNotice } from '@sdk';

const h = vi.hoisted(() => ({
  status: null as unknown,
  left: {} as object,
  choose: vi.fn(),
  test: vi.fn(),
  store: vi.fn(),
}));
vi.mock('@src/components/llm-sources/use-llm-sources', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useLlmSources: () => ({ status: h.status, isLoading: false }),
  useSelectSource: () => ({ mutateAsync: h.choose }),
  invalidateLlmFunding: vi.fn(),
}));
vi.mock('@src/components/llm-sources/use-hub-remaining', () => ({
  useHubRemaining: () => h.left,
  invalidateHubRemaining: vi.fn(),
}));
vi.mock('@sdk', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  lmKeysService: { testLmApi: h.test, setLmApi: h.store },
}));

import { noticeIndex, sentAgainAfterPause } from '@src/components/entity-execution-panel/TurnGroupsList';
import { WorkerUnavailableNotice } from '@src/components/entity-execution-panel/WorkerUnavailableNotice';
import { groupTurnEvents } from '@src/components/floating-chat/groupTurnEvents';
import { resetTime } from '@src/components/token-source/pause-words';
import { TokenSourceRoot } from '@src/components/token-source/SignedOutDialog';
import {
  askForSource,
  closeAsk,
  closeWizard,
  openTokenSourceWizard,
  usePausedChats,
  useWizardStore,
} from '@src/components/token-source/token-source-store';

const KIND = 'harness.claude.cli';
const hub = (n: number) => `llm_endpoint-0000000${n}-2222-4333-8444-555555555555`;
const source = (endpoint_typeid: string, name: string, over = {}) => ({
  endpoint_typeid,
  name,
  eligible: true,
  reason_code: '',
  ...over,
});
/** A signed-out Claude with `n` budgets of $12.40. */
function signedOut(n: number, over = {}) {
  const budgets = [1, 2, 3].slice(0, n).map((i) => source(hub(i), i === 1 ? 'Team budget' : `Budget ${i}`));
  h.left = Object.fromEntries(
    budgets.map((b) => [
      b.endpoint_typeid,
      { key: 'cost_usd_total', remaining: { limit: 20, used: 7.6, remaining: 12.4 } },
    ]),
  );
  h.status = {
    available: [],
    sources: {
      [KIND]: [
        source('login', 'claude login', { eligible: false, reason_code: 'signed_out' }),
        source('key', 'anthropic key', { eligible: false, reason_code: 'no_key' }),
        ...budgets,
      ],
    },
    resolved: { [KIND]: null },
    chosen: {},
    endpoints: {
      login: { kind: 'device' },
      key: { kind: 'api_key', provider: 'anthropic' },
      ...Object.fromEntries(budgets.map((b) => [b.endpoint_typeid, { kind: 'hub', is_mine: true }])),
    },
    ...over,
  };
}
const announce = (process: string) =>
  act(
    () =>
      void EventBus.emit('agent.no_token_source', `agentic_process:${process}`, {
        worker_type: 'claude',
        code: 'signed_out',
        project_id: 'proj',
      }),
  );
const labels = () => screen.getAllByRole('button').map((b) => b.textContent);

beforeEach(() => {
  EventBus.clear();
  vi.clearAllMocks();
  h.choose.mockResolvedValue({});
  usePausedChats.setState({ open: { p1: 1 }, waiting: {} });
});
afterEach(() => {
  cleanup();
  closeAsk();
  closeWizard();
});

describe('the question', () => {
  it.each([
    [0, 'Add another source', 'pick'],
    [1, 'Use Team budget · $12.40 left', null],
    [3, 'Select budget', 'budget'],
  ])('with %i budgets the second way on is "%s"', async (n, second, step) => {
    signedOut(n);
    render(<TokenSourceRoot />);
    announce('p1');
    expect(labels().slice(0, 2)).toEqual(['Sign in to Claude', second]);
    expect(h.choose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText(second));
    if (step) expect(useWizardStore.getState().payload).toMatchObject({ step, processId: 'p1', projectId: 'proj' });
    else
      await waitFor(() =>
        expect(h.choose).toHaveBeenCalledWith({ harness: KIND, endpointTypeId: hub(1), projectId: 'proj' }),
      );
  });

  it('is asked only for a session on screen, and again for a second refusal', () => {
    signedOut(1);
    render(<TokenSourceRoot />);
    announce('an-automation');
    expect(screen.queryByTestId('token-source-dialog')).toBeNull();
    announce('p1');
    act(closeAsk);
    expect(screen.queryByTestId('token-source-dialog')).toBeNull();
    announce('p1');
    expect(screen.getByTestId('token-source-dialog')).toBeTruthy();
  });

  it('a new chat that was refused starts once a source is picked', async () => {
    signedOut(1);
    const retry = vi.fn().mockResolvedValue(0);
    render(<TokenSourceRoot />);
    act(() => askForSource({ kind: KIND, code: 'signed_out', retry }));
    expect(screen.getByTestId('token-source-dialog').textContent).toContain('what you wrote is kept');
    fireEvent.click(screen.getByTestId('token-source-use-budget'));
    await waitFor(() => expect(retry).toHaveBeenCalledTimes(1));
  });
});

describe('the paused chat', () => {
  const process = {
    id: 'p1',
    worker_type: 'claude_code',
    project_id: 'proj',
    resolved_llm_endpoint_typeid: 'login',
    prompt: vi.fn(),
  };
  const refusal = (reason: string, message: string) =>
    new FlowData(FlowElementTypes.WORKER_UNAVAILABLE, JSON.stringify({ message }), {
      'data-type': 'object',
      reason,
      t: '2026-01-01T00:00:00.000Z',
    });
  const card = (reason = 'signed_out', message = 'Login expired · Please run /login') => (
    <WorkerUnavailableNotice
      flowData={refusal(reason, message)}
      worker="claude_code"
      process={process as never}
      waitingPrompt="do it"
    />
  );

  it('offers the same ways on, and sends its message once', async () => {
    signedOut(1);
    process.prompt.mockResolvedValue(0);
    const { rerender } = render(card());
    expect(labels()).toEqual(['Sign in to Claude', 'Use Team budget · $12.40 left']);
    fireEvent.click(screen.getByTestId('token-source-use-budget'));
    await waitFor(() => expect(process.prompt).toHaveBeenCalledTimes(1));
    expect(process.prompt).toHaveBeenCalledWith('do it');
    rerender(card());
    expect(usePausedChats.getState().waiting).toEqual({});
  });

  it('offers only Retry once another chat of the project picked a source', () => {
    signedOut(1, { resolved: { [KIND]: source(hub(1), 'Team budget') } });
    render(card());
    expect(labels()).toEqual(['Retry']);
  });

  it('a used-up plan says until when', () => {
    signedOut(1);
    render(card('quota_exhausted', "You've hit your session limit · resets 3pm (Asia/Jerusalem)"));
    expect(screen.getByRole('alert').textContent).toContain('It resets at 3:00 PM.');
    expect(labels()).toEqual(['Use Team budget · $12.40 left', 'Wait until 3:00 PM']);
  });

  it.each([
    ['resets 3pm (Asia/Jerusalem)', '3:00 PM'],
    ['weekly limit reached ∙ resets 10:30am', '10:30 AM'],
    ['limit reached · resets Jan 5, 9am (UTC)', 'Jan 5, 9am'],
    ['Usage limit reached.', ''],
  ])('%s → %s', (said, time) => expect(resetTime(said)).toBe(time));
});

describe('the wizard', () => {
  it('a refused key is neither stored nor used', async () => {
    signedOut(1);
    h.test.mockResolvedValue({ valid: false, status: 401, message: 'invalid x-api-key' });
    render(<TokenSourceRoot />);
    act(() => openTokenSourceWizard({ kind: KIND, step: 'key' }));
    fireEvent.change(screen.getByTestId('token-source-key'), { target: { value: 'typed' } });
    fireEvent.click(screen.getByTestId('token-source-use-key'));
    await waitFor(() =>
      expect(screen.getByTestId('token-source-problem').textContent).toBe(
        'Anthropic refused this key. Check it and try again.',
      ),
    );
    expect(h.store).not.toHaveBeenCalled();
    expect(h.choose).not.toHaveBeenCalled();
  });
});

describe('how the chat reads afterwards', () => {
  const at = (s: number) => new Date(Date.UTC(2026, 0, 1, 0, 0, s)).toISOString();
  const user = (text: string, s: number) =>
    new FlowData(FlowElementTypes.USER_MESSAGE, text, { role: 'user', i: `${s}`, t: at(s) });
  const refused = (s: number) =>
    new FlowData(FlowElementTypes.WORKER_UNAVAILABLE, '{}', { reason: 'signed_out', i: `${s}`, t: at(s) });
  const answer = (s: number) => new FlowData(FlowElementTypes.CHAT, 'done', { role: 'assistant', i: `${s}`, t: at(s) });

  it('a message sent again shows once; another message keeps the refusal', () => {
    expect([...sentAgainAfterPause(groupTurnEvents([user('a', 1), refused(2), user('a', 3), answer(4)]))]).toEqual([
      1, 2,
    ]);
    expect(sentAgainAfterPause(groupTurnEvents([user('a', 1), refused(2), user('b', 3)])).size).toBe(0);
  });

  it('says what it uses now above the first answer of the new source', () => {
    const groups = groupTurnEvents([user('a', 1), answer(2), user('b', 5), answer(6)]);
    const notice = { at: at(4), kind: 'hub', previous: 'login', until_restart: true } as SourceNotice;
    expect(noticeIndex(groups, notice)).toBe(3);
    expect(noticeIndex(groups, { ...notice, previous: '', kind: 'device' })).toBe(-1);
    expect(noticeIndex(groups.slice(0, 3), notice)).toBe(3);
  });
});

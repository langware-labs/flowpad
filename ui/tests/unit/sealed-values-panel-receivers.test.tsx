import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, render, screen } from '@testing-library/react';
import { cloudManager, ConnectionManager, credentialsService, dataContext, EventBus, type SealedCard } from '@sdk';
import { SealedValuesPanel } from '@src/components/conversation/SealedValuesPanel';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const MEMBERS = [
  { user_id: 'u-ami', name: 'Ami Levy' },
  { user_id: 'u-gadi', name: 'Gadi' },
  { user_id: 'u-dana', name: 'Dana' },
  { user_id: 'u-noa', name: 'Noa' },
];

describe('SealedValuesPanel — the sender sees Sent → Delivered → Validated per receiver', () => {
  it('one line per receiver, with the state their Flowpad reported', async () => {
    vi.spyOn(dataContext, 'caps', 'get').mockReturnValue({ localFiles: true } as never);
    vi.spyOn(credentialsService, 'sealedState').mockResolvedValue({
      incoming: [],
      sent: [
        {
          message_id: 'm-1',
          transfer_id: 'vault:abc',
          expires_at: null,
          route: 'vault',
          expired: false,
          recipients: { 'u-ami': 'filled', 'u-gadi': 'filled', 'u-dana': 'pending', 'u-noa': 'filled' },
          tests: {
            'u-ami': { state: 'ok', at: '2026-11-01T10:00:00+00:00' },
            'u-gadi': { state: 'invalid', at: '2026-11-01T10:00:00+00:00' },
          },
        },
      ],
    });
    render(<SealedValuesPanel conversationId="c-1" members={MEMBERS} />);
    const lines = await screen.findAllByTestId('sealed-receiver');
    const byName = Object.fromEntries(lines.map((l) => [l.textContent?.split('·')[0].trim(), l]));
    expect(screen.getByText('Shared values · secret manager')).toBeTruthy();
    expect(byName['Ami Levy'].textContent).toContain('Validated');
    expect(byName['Gadi'].textContent).toContain('Key refused by the provider');
    expect(byName['Dana'].dataset.stage).toBe('pending');
    expect(byName['Dana'].textContent).toContain('Not fetched yet');
    expect(byName['Noa'].textContent).toContain('Not reported'); // an older Flowpad: delivered, no test state
  });

  it('reads again when a sealed value arrives, not on an ordinary conversation update, and aborts stale reads', async () => {
    vi.spyOn(dataContext, 'caps', 'get').mockReturnValue({ localFiles: true } as never);
    let resolveFirst!: (v: { incoming: SealedCard[]; sent: [] }) => void;
    const signals: Array<AbortSignal | undefined> = [];
    const spy = vi.spyOn(credentialsService, 'sealedState').mockImplementation((_convId, opts) => {
      signals.push(opts?.signal);
      if (signals.length === 1) {
        return new Promise((r) => {
          resolveFirst = r;
        });
      }
      return Promise.resolve({
        incoming: [
          {
            message_id: 'm-sealed',
            transfer_id: 't-1',
            sender_id: 'u-alice',
            sender_name: 'Alice',
            credential_name: 'acme',
            variables: ['ACME_KEY'],
            state: 'pending',
          },
        ],
        sent: [],
      });
    });

    const convId = '11111111-1111-4111-8111-111111111111';
    const otherId = '22222222-2222-4222-8222-222222222222';
    render(<SealedValuesPanel conversationId={convId} members={MEMBERS} />);
    expect(spy).toHaveBeenCalledTimes(1);
    expect(signals[0]?.aborted).toBe(false);

    // An ordinary message updates the conversation, and another conversation's values change: neither is read for.
    act(() => {
      ConnectionManager.getInstance().emit('on_data_op', `conversation-${convId}`, 'update', undefined);
      EventBus.emit('sealed_values.changed', `conversation:${otherId}`);
    });
    expect(spy).toHaveBeenCalledTimes(1);

    // This conversation's values changed: the stale in-flight read is aborted and the state read afresh.
    act(() => {
      EventBus.emit('sealed_values.changed', `conversation:${convId}`);
    });
    expect(spy).toHaveBeenCalledTimes(2);
    expect(signals[0]?.aborted).toBe(true);
    expect(signals[1]?.aborted).toBe(false);

    const card = await screen.findByTestId('sealed-card');
    expect(card.dataset.state).toBe('pending');

    // Late resolution of the aborted first read must NOT clobber the newer card.
    await act(async () => {
      resolveFirst({ incoming: [], sent: [] });
      await Promise.resolve();
    });
    expect(screen.getByTestId('sealed-card').dataset.state).toBe('pending');
  });

  it('reads again when the hub is back: a value sent while it was away is announced to nobody', () => {
    vi.spyOn(dataContext, 'caps', 'get').mockReturnValue({ localFiles: true } as never);
    const read = vi.spyOn(credentialsService, 'sealedState').mockResolvedValue({ incoming: [], sent: [] });
    render(<SealedValuesPanel conversationId="c-1" members={MEMBERS} />);
    const reads = (status: string) => {
      act(() => void cloudManager.emit('connection_status_changed', { status, error: null }));
      return read.mock.calls.length;
    };
    expect(['connected', 'verified', 'connecting', 'verified'].map(reads)).toEqual([2, 2, 2, 3]);
  });
});

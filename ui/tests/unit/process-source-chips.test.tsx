/**
 * A session's toolbar: one chip per source, but several messages fold into ONE chip with a count
 * that opens their list (newest first). And a message's icon says which way it went.
 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { TypeId, dataManager, type AgenticProcess } from '@sdk';

vi.mock('@src/components/conversation/EntityChip', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  ContextEntityChip: ({ typeId }: { typeId: TypeId }) => <span data-testid={`chip-${String(typeId)}`} />,
}));

const nav = vi.hoisted(() => ({ openDock: vi.fn() }));
vi.mock('@src/navigation/useDockNavigation', () => ({ useDockNavigation: () => ({ navigation: nav }) }));
const state = vi.hoisted(() => ({
  entity: {} as { data?: object; notFound?: boolean },
  automation: {} as Record<string, unknown>,
  setEnabled: vi.fn(),
  runOnce: vi.fn(),
}));
vi.mock('@src/hooks/entity-hooks', () => ({ useEntity: () => state.entity }));
vi.mock('@src/hooks/automations/useAutomations', () => ({
  useAutomation: () => ({ automation: state.automation, isLoading: false, error: null }),
  useSetAutomationEnabled: () => ({ mutate: state.setEnabled, isPending: false }),
  useRunOnce: () => ({ mutate: state.runOnce, isPending: false }),
}));

import { ProcessSourceChips } from '@src/components/terminal/interactive-terminal/ProcessSourceChips';
import { messageDirection, messageIconTag } from '@src/components/conversation/message-direction';

const conv = new TypeId('conversation', '11111111-1111-4111-8111-111111111111');
const msg = (n: number) => new TypeId('flow_message', `2222222${n}-2222-4222-8222-222222222222`);

const trig = (n: number) => new TypeId('trigger', `4444444${n}-4444-4444-8444-444444444444`);

function proc(context: TypeId[]): AgenticProcess {
  vi.spyOn(dataManager, 'subscribe').mockReturnValue(() => {});
  return {
    typeId: new TypeId('agentic_process', '33333333-3333-4333-8333-333333333333'),
    sharedContextEntities: context,
  } as unknown as AgenticProcess;
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('ProcessSourceChips', () => {
  it('shows one message as its own chip', () => {
    render(<ProcessSourceChips process={proc([conv, msg(1)])} />);
    expect(screen.getByTestId(`chip-${String(conv)}`)).toBeTruthy();
    expect(screen.getByTestId(`chip-${String(msg(1))}`)).toBeTruthy();
    expect(screen.queryByTestId('process-source-messages')).toBeNull();
  });

  it('folds several messages into one chip with a count that lists them newest first', () => {
    render(<ProcessSourceChips process={proc([conv, msg(1), msg(2), msg(3)])} />);
    expect(screen.getByTestId(`chip-${String(conv)}`)).toBeTruthy();
    expect(screen.queryByTestId(`chip-${String(msg(1))}`)).toBeNull();
    expect(screen.getByTestId('process-source-messages-count').textContent).toBe('3');

    const trigger = screen.getByTestId('process-source-messages');
    fireEvent.keyDown(trigger, { key: 'Enter' });
    const listed = screen.getAllByTestId(/^chip-flow_message-/).map((el) => el.dataset.testid);
    expect(listed).toEqual([3, 2, 1].map((n) => `chip-${String(msg(n))}`));
  });

  it('folds several callbacks into one counted chip', () => {
    render(<ProcessSourceChips process={proc([trig(1), trig(2)])} />);
    expect(screen.getByTestId('process-source-triggers-count').textContent).toBe('2');
    expect(screen.queryByTestId('process-source-trigger')).toBeNull();
  });
});

describe('the quick card of a session with one automation', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    state.entity = { data: { name: 'Check the build', counter: 15, max_runs: 48 } };
    state.automation = {
      id: trig(1).id,
      name: 'Check the build',
      enabled: true,
      when: { kind: 'schedule', text: '', schedule: { preset: 'every', expr: '10m', interval_seconds: 600 } },
      then: [{ kind: 'run_process', text: '', prompt: 'Is the build ready? Post the link.' }],
      fires: 15,
      max_runs: 48,
      last_run: { ts: new Date().toISOString(), status: 'succeeded' },
      next_run: new Date(Date.now() + 600_000).toISOString(),
      until: new Date(Date.now() + 6_000_000).toISOString(),
    };
  });
  const open = () => {
    const view = render(<ProcessSourceChips process={proc([trig(1)])} />);
    fireEvent.click(screen.getByTestId('process-source-trigger'));
    return view;
  };

  it('opens over the session from the one button, and only "Open automation" leaves it', () => {
    open();
    expect(screen.getByTestId('process-source-trigger-runs').textContent).toBe('15/48');
    const card = screen.getByTestId('automation-card').textContent;
    for (const said of ['Every 10 minutes', 'Is the build ready?', '15 of 48', 'Succeeded', 'Next run', 'Ends'])
      expect(card).toContain(said);
    expect(nav.openDock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId('automation-card-open'));
    expect(nav.openDock.mock.calls[0][0].options).toMatchObject({ trigger: trig(1).id });
    expect(screen.queryByTestId('automation-card')).toBeNull();
  });

  it('turns it off and stays open: Off, and no next run', () => {
    const view = open();
    fireEvent.click(screen.getByTestId('automation-card-toggle'));
    expect(state.setEnabled.mock.calls[0][0]).toEqual({ triggerId: trig(1).id, enabled: false });
    state.automation = { ...state.automation, enabled: false };
    view.rerender(<ProcessSourceChips process={proc([trig(1)])} />);
    expect(screen.getByTestId('automation-card-when').textContent).toBe('Every 10 minutes · Off');
    expect(screen.getByTestId('automation-card').textContent).not.toContain('Next run');
  });

  it('runs it now', () => {
    open();
    fireEvent.click(screen.getByTestId('automation-card-run'));
    expect(state.runOnce.mock.calls[0][0]).toMatchObject({ triggerId: trig(1).id });
  });

  it('keeps the unavailable chip for an automation that is not on this machine', () => {
    state.entity = { notFound: true };
    render(<ProcessSourceChips process={proc([trig(1)])} />);
    expect(screen.getByTestId(`chip-${String(trig(1))}`)).toBeTruthy();
  });
});

describe('message direction', () => {
  it('is sent when this user wrote it, received otherwise, unknown without both ids', () => {
    expect(messageDirection({ sender_id: 'me' }, 'me')).toBe('sent');
    expect(messageDirection({ sender_id: 'ami' }, 'me')).toBe('received');
    expect(messageDirection({ sender_id: 'me' }, null)).toBeNull();
    vi.spyOn(dataManager, 'iconForType').mockReturnValue('flowpad.message');
    expect(messageIconTag('sent')).toBe('flowpad.message.sent');
    expect(messageIconTag('received')).toBe('flowpad.message.received');
    expect(messageIconTag(null)).toBe('flowpad.message');
  });
});

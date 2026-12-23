/**
 * "Needs you" menu — each item shows its session's recap (when the backend wrote one) and its
 * suggestions as one-click prompts, beside the actions the status allows.
 */
import { describe, expect, it, vi } from 'vitest';
import '@testing-library/jest-dom/vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const recentRows = vi.hoisted(() => ({ value: [] as unknown[] }));
vi.mock('@sdk/react/hooks', () => ({ useEntity: () => ({ data: null }), useEntitiesQuery: () => ({ data: recentRows.value }) }));
vi.mock('@src/navigation/useDockNavigation', () => ({ useDockNavigation: () => ({ navigation: {} }) }));

import { AgenticProcess, SessionStatus } from '@sdk';
import { NeedsYouMenu } from '@src/components/collapsed-sidebar/NeedsYouMenu';

const RECAP = {
  summary: 'Tests pass; nothing is committed yet.',
  suggestions: [{ label: 'Commit the fix', description: 'Commit the change on the current branch.' }],
};

function session(over: Record<string, unknown>): AgenticProcess {
  return new AgenticProcess({ id: crypto.randomUUID(), name: 'Fix upload test', status: SessionStatus.READY_DONE, ...over });
}

describe('NeedsYouMenu — recap', () => {
  it('shows the recap and sends a suggestion as a prompt, dismissing the item', async () => {
    const done = session({ recap: RECAP });
    const calls: string[] = [];
    done.dismiss = vi.fn(() => Promise.resolve(void calls.push('dismiss')));
    done.promptOrEnqueue = vi.fn((text: string) => Promise.resolve(void calls.push(text))) as never;

    render(<NeedsYouMenu sessions={[done]} onDone={() => {}} />);
    const item = screen.getByTestId('needs-you-item');
    expect(within(item).getByTestId('recap-summary')).toHaveTextContent(RECAP.summary);
    expect(within(item).queryByPlaceholderText('Reply…')).toBeNull();

    await userEvent.click(within(item).getByRole('button', { name: 'Commit the fix' }));
    expect(calls).toEqual(['dismiss', 'Commit the change on the current branch.']);
  });

  it('keeps the status action and the detail line while no recap exists', async () => {
    const failed = session({ status: 'error.turn.limit', worker_status_detail: 'Usage limit reached.' });
    const dismiss = vi.fn(() => Promise.resolve());
    failed.dismiss = dismiss;

    render(<NeedsYouMenu sessions={[failed]} onDone={() => {}} />);
    const item = screen.getByTestId('needs-you-item');
    expect(item).toHaveTextContent('Usage limit reached.');
    expect(within(item).getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(within(item).queryByTestId('recap-summary')).toBeNull();

    await userEvent.click(within(item).getByTestId('needs-you-dismiss'));
    expect(dismiss).toHaveBeenCalled();
  });

  it('offers Restart session only when the recap judged a timed-out turn stuck', async () => {
    const stuck = session({ status: 'error.turn.timeout', recap: { summary: 'Nothing runs.', verdict: 'stuck' } });
    const restart = vi.fn(() => Promise.resolve());
    stuck.restart = restart as never;
    const unsure = session({ status: 'error.turn.timeout' });

    render(<NeedsYouMenu sessions={[stuck, unsure]} onDone={() => {}} />);
    const [first, second] = screen.getAllByTestId('needs-you-item');
    expect(within(second).queryByRole('button', { name: 'Restart session' })).toBeNull();
    await userEvent.click(within(first).getByRole('button', { name: 'Restart session' }));
    expect(restart).toHaveBeenCalled();
  });

  it('a refused turn is rephrased in the reply box, never sent again as it is', async () => {
    render(<NeedsYouMenu sessions={[session({ status: 'error.turn.refused' })]} onDone={() => {}} />);
    const item = screen.getByTestId('needs-you-item');
    expect(item).toHaveTextContent('Refused');
    expect(within(item).queryByRole('button', { name: 'Retry' })).toBeNull();

    await userEvent.click(within(item).getByRole('button', { name: 'Rephrase' }));
    expect(within(item).getByTestId('needs-you-reply-input')).toBeInTheDocument();
  });
});

describe('NeedsYouMenu — Recent', () => {
  it('a Chats click opens Recent and moves keyboard focus even when hover opened the menu first', () => {
    recentRows.value = [session({ name: 'my project chat' })];
    const view = render(<NeedsYouMenu sessions={[]} onDone={() => {}} />);
    view.rerender(<NeedsYouMenu sessions={[]} onDone={() => {}} browse />);
    expect(screen.getByTestId('needs-you-recent-toggle')).toHaveFocus();
    expect(screen.getByTestId('needs-you-recent-item')).toHaveTextContent('my project chat');
  });


  it('toggles the recent sessions on top of the list, in the order the query returns them', async () => {
    recentRows.value = [session({ name: 'newest' }), session({ name: 'older' })];
    render(<NeedsYouMenu sessions={[session({ name: 'waiting' })]} onDone={() => {}} />);
    const toggle = screen.getByTestId('needs-you-recent-toggle');
    expect(screen.queryByTestId('needs-you-recent')).toBeNull();

    await userEvent.click(toggle);
    expect(screen.getAllByTestId('needs-you-recent-item').map((el) => el.textContent)).toEqual([
      expect.stringContaining('newest'),
      expect.stringContaining('older'),
    ]);
    expect(screen.getByTestId('needs-you-item')).toHaveTextContent('waiting');

    await userEvent.click(toggle);
    expect(screen.queryByTestId('needs-you-recent')).toBeNull();

    await userEvent.click(toggle);
    await userEvent.click(screen.getByTestId('needs-you-recent-close'));
    expect(screen.queryByTestId('needs-you-recent')).toBeNull();
  });
});

describe('NeedsYouMenu — inline reply', () => {
  it('the pencil swaps the actions line for a reply box that sends the text and dismisses the item', async () => {
    const interrupted = session({ status: 'ready.interrupted.process_closed', recap: RECAP });
    const calls: string[] = [];
    interrupted.dismiss = vi.fn(() => Promise.resolve(void calls.push('dismiss')));
    interrupted.promptOrEnqueue = vi.fn((text: string) => Promise.resolve(void calls.push(text))) as never;

    render(<NeedsYouMenu sessions={[interrupted]} onDone={() => {}} />);
    const item = screen.getByTestId('needs-you-item');
    expect(within(item).queryByPlaceholderText('Reply…')).toBeNull();

    await userEvent.click(within(item).getByRole('button', { name: 'Write a reply' }));
    const input = within(item).getByPlaceholderText('Reply…');
    expect(input).toHaveFocus();
    expect(within(item).queryByRole('button', { name: 'Continue' })).toBeNull();
    expect(within(item).queryByRole('button', { name: 'Commit the fix' })).toBeNull();
    expect(within(item).queryByRole('button', { name: 'Write a reply' })).toBeNull();
    expect(within(item).getByRole('button', { name: 'Send' })).toBeDisabled();

    await userEvent.type(input, 'Use the staging hub');
    await userEvent.click(within(item).getByRole('button', { name: 'Send' }));
    expect(calls).toEqual(['dismiss', 'Use the staging hub']);
  });

  it('Back returns to the actions line', async () => {
    render(<NeedsYouMenu sessions={[session({ status: SessionStatus.READY_INTERRUPTED })]} onDone={() => {}} />);
    const item = screen.getByTestId('needs-you-item');

    await userEvent.click(within(item).getByRole('button', { name: 'Write a reply' }));
    await userEvent.click(within(item).getByRole('button', { name: 'Back' }));
    expect(within(item).queryByPlaceholderText('Reply…')).toBeNull();
    expect(within(item).getByRole('button', { name: 'Continue' })).toBeInTheDocument();
  });
});

describe('NeedsYouMenu — Remind me', () => {
  it('Dismiss sits beside a clock that turns the summary and actions into the reminder form', async () => {
    const done = session({ recap: RECAP });
    const remind = vi.fn(() => Promise.resolve({ trigger_id: 't', at: '', prompt: '' }));
    done.remind = remind as never;

    render(<NeedsYouMenu sessions={[done]} onDone={() => {}} />);
    const item = screen.getByTestId('needs-you-item');
    expect(within(item).getByTestId('needs-you-dismiss')).toHaveTextContent('Dismiss');

    await userEvent.click(within(item).getByTestId('needs-you-remind'));
    expect(within(item).queryByTestId('recap-summary')).toBeNull();
    expect(within(item).queryByRole('button', { name: 'Commit the fix' })).toBeNull();

    await userEvent.click(within(item).getByTestId('remind-choice-3h'));
    await userEvent.type(within(item).getByTestId('remind-prompt'), 'Is CI green?');
    await userEvent.click(within(item).getByTestId('remind-set'));
    const [at, prompt] = remind.mock.calls[0] as unknown as [string, string];
    expect(new Date(at).getTime() - Date.now()).toBeGreaterThan(2.9 * 3_600_000);
    expect(prompt).toBe('Is CI green?');
  });

  it('a reminder that just fired comes first', () => {
    const question = session({ name: 'Asks', status: SessionStatus.WAITING_QUESTION });
    const fired = session({ name: 'Reminded', remind_due: true, updated_date: new Date().toISOString() });
    render(<NeedsYouMenu sessions={[question, fired]} onDone={() => {}} />);
    expect(screen.getAllByTestId('needs-you-item')[0]).toHaveTextContent('Reminded');
  });

  it('a waiting reminder shows its time on the clock, which opens it filled in to save or remove', async () => {
    const at = new Date(Date.now() + 86_400_000).toISOString();
    const back = session({ recap: RECAP, reminder_at: at });
    back.reminder = vi.fn(() => Promise.resolve({ trigger_id: 't', at, prompt: 'Is CI green?' })) as never;
    const cancel = vi.fn(() => Promise.resolve());
    back.cancelReminder = cancel;

    render(<NeedsYouMenu sessions={[back]} onDone={() => {}} />);
    const item = screen.getByTestId('needs-you-item');
    expect(within(item).queryByTestId('needs-you-remind')).toBeNull();
    await userEvent.click(within(item).getByTestId('needs-you-remind-set'));
    expect(await within(item).findByDisplayValue('Is CI green?')).toBeInTheDocument();
    expect(within(item).getByTestId('remind-save')).toHaveTextContent('Save');

    await userEvent.click(within(item).getByTestId('remind-remove'));
    expect(cancel).toHaveBeenCalled();
  });
});

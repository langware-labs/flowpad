/**
 * "Needs you" menu — each item shows its session's recap (when the backend wrote one) and its
 * suggestions as one-click prompts, beside the actions the status allows.
 */
import { describe, expect, it, vi } from 'vitest';
import '@testing-library/jest-dom/vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

vi.mock('@sdk/react/hooks', () => ({ useEntity: () => ({ data: null }) }));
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
});

describe('NeedsYouMenu — inline reply', () => {
  it('the pencil swaps the actions line for a reply box that sends the text and dismisses the item', async () => {
    const interrupted = session({ status: SessionStatus.READY_INTERRUPTED, recap: RECAP });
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

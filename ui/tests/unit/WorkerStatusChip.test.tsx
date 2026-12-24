/**
 * Footer worker-status chip — the running sessions (working or starting, from their saved
 * status), the Chat / Background filter, and how a row opens.
 *
 * The live query is mocked to a list the test owns, and navigation is mocked so the chip
 * renders without a router.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import '@testing-library/jest-dom/vitest';
import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

// The chip lists what the live "running sessions" query returns; the test owns that list.
let sessions: AgenticProcess[] = [];
vi.mock('@sdk/react/hooks', () => ({
  useEntitiesQuery: () => ({ data: sessions }),
}));

const openShellProcess = vi.fn(() => Promise.resolve(true));
const openLens = vi.fn();
vi.mock('@src/navigation/useDockNavigation', () => ({
  useCurrentDock: () => null,
  useDockNavigation: () => ({ navigation: { openShellProcess, openLens } }),
  useNavigationActions: () => ({ openShellProcess, openLens }),
}));

// Worker-count assertions own their inputs; live indexing activities are covered
// separately and must not race these synthetic worker fixtures.
vi.mock('@src/store/activity-store', () => ({ useActivities: () => [] }));

import { AgenticProcess, SessionStatus, WorkerStatus } from '@sdk';
import { PendingActionsChip } from '@src/components/footer/PendingActionsChip';

function session(over: Record<string, unknown>): AgenticProcess {
  return new AgenticProcess({ id: crypto.randomUUID(), status: SessionStatus.WORKING, ...over });
}

afterEach(() => {
  sessions = [];
});

beforeEach(() => {
  openShellProcess.mockClear();
  openLens.mockClear();
});

describe('PendingActionsChip — running sessions', () => {
  it('hides entirely when nothing runs', () => {
    const { container } = render(<PendingActionsChip />);
    expect(container.querySelector('[data-testid="pending-actions-chip"]')).toBeNull();
  });

  it('lists every running session, with what its worker is doing', async () => {
    sessions = [
      session({ worker_status: WorkerStatus.THINKING, process_type: 'chat' }),
      session({ status: SessionStatus.STARTING, process_type: 'execution' }),
    ];

    render(<PendingActionsChip />);
    const chip = await screen.findByTestId('pending-actions-chip');
    expect(chip).toHaveTextContent('2');

    await userEvent.click(chip);
    const popover = await screen.findByTestId('pending-actions-popover');
    expect(within(popover).getByTestId('activity-count-running')).toHaveTextContent('2');
    const rows = within(within(popover).getByTestId('activity-overview')).getAllByRole('listitem');
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent('Thinking');
    expect(rows[1]).toHaveTextContent('Starting');
  });

  it('filters Processes by semantic Chat and Background categories', async () => {
    sessions = [session({ process_type: 'chat' }), session({ process_type: 'execution' })];

    render(<PendingActionsChip />);
    await userEvent.click(await screen.findByTestId('pending-actions-chip'));
    const popover = await screen.findByTestId('pending-actions-popover');
    await userEvent.click(within(popover).getByRole('tab', { name: 'processes' }));
    expect(within(popover).getAllByRole('listitem')).toHaveLength(2);
    await userEvent.click(within(popover).getByRole('button', { name: 'chat' }));
    expect(within(popover).getAllByRole('listitem')).toHaveLength(1);
    expect(within(popover).getByRole('listitem')).toHaveTextContent('Chat');
  });

  it('clicking an interactive row attaches its terminal, not the transcript', async () => {
    const proc = session({ pty_mode: true, visible: true, process_type: 'chat' });
    sessions = [proc];

    render(<PendingActionsChip />);
    await userEvent.click(await screen.findByTestId('pending-actions-chip'));
    const popover = await screen.findByTestId('pending-actions-popover');
    const row = within(popover).getByRole('listitem');
    await userEvent.click(within(row).getByRole('button', { name: new RegExp(proc.id.slice(0, 8), 'i') }));

    expect(openShellProcess).toHaveBeenCalledWith(proc.id);
    expect(openLens).not.toHaveBeenCalled();
  });

  it('clicking a background (headless) row does not start a terminal', async () => {
    const proc = session({ pty_mode: false, process_type: 'execution' });
    sessions = [proc];

    render(<PendingActionsChip />);
    await userEvent.click(await screen.findByTestId('pending-actions-chip'));
    const popover = await screen.findByTestId('pending-actions-popover');
    const row = within(popover).getByRole('listitem');
    await userEvent.click(within(row).getByRole('button', { name: new RegExp(proc.id.slice(0, 8), 'i') }));

    // Background → transcript branch (openLens), never the terminal-attach path.
    expect(openShellProcess).not.toHaveBeenCalled();
  });
});

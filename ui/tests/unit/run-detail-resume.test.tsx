/** A run that has a session can be continued from the Runs page, in one click. */
import '@testing-library/jest-dom/vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const dock = vi.hoisted(() => ({ current: '/dock/graph-workflows' }));
const openShellProcess = vi.hoisted(() => vi.fn());
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openShellProcess }, currentDock: dock.current }),
}));

import apiClient from '@sdk/client';
import { RunDetail } from '@src/components/runs/RunDetail';
import { RunPreviewRoot } from '@src/components/runs/RunPreviewRoot';
import { openRunPreview, useRunPreviewStore } from '@src/components/runs/run-preview';

const ID = '33333333-3333-4333-8333-333333333333';
const answer = (session_id: string | null) =>
  vi.spyOn(apiClient, 'get').mockResolvedValue({
    id: ID,
    name: 'Recap a task',
    badge: 'done',
    started_at: '',
    session_id,
    worker_type: 'claude_code',
    executions: [],
  });

afterEach(() => vi.restoreAllMocks());

describe('Resume on a run', () => {
  it("opens the run's session, and the preview it was clicked in closes", async () => {
    answer('44444444-4444-4444-8444-444444444444');
    openShellProcess.mockImplementation((id: string) => {
      dock.current = `/dock/shell/agentic_process-${id}`;
      return Promise.resolve({});
    });
    openRunPreview({ scope: {}, runId: ID, title: 'runs' });
    const { rerender } = render(<RunPreviewRoot />);
    fireEvent.click(await screen.findByTestId('run-resume'));
    await waitFor(() => expect(openShellProcess).toHaveBeenCalledWith(ID));
    rerender(<RunPreviewRoot />);
    expect(useRunPreviewStore.getState().open).toBe(false);
  });

  it('is not offered on a run that never had a session', async () => {
    answer(null);
    render(<RunDetail runId={ID} />);
    expect(await screen.findByText('Recap a task')).toBeInTheDocument();
    expect(screen.queryByTestId('run-resume')).toBeNull();
  });
});

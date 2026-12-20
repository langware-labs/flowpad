/** The runs of a cloud deployment are on its machine: only the newest read is shown, and a run opens from its row. */
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: vi.fn() }, currentDock: null }),
}));

import { Deployment } from '@sdk';
import apiClient from '@sdk/client';
import { RunsView } from '@src/components/runs/RunsView';

const ID = '22222222-2222-4222-8222-222222222222';
const run = (id: string, name: string) => ({ id, name, prompt: `asked ${name}`, badge: 'done', started_at: '' });
const cloud = (runs: () => Promise<unknown>) => ({ isLocal: false, runs }) as never;

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('runs of a cloud deployment', () => {
  it('a late answer of the machine never lands in the list opened after it', async () => {
    let answer: (runs: unknown[]) => void = () => undefined;
    const read = vi
      .spyOn(Deployment, 'getById')
      .mockResolvedValue(cloud(() => new Promise((resolve) => (answer = resolve))));
    vi.spyOn(apiClient, 'get').mockResolvedValue({ runs: [run('l', 'local run')] });
    const asked = vi.spyOn(Deployment, 'fromHub');
    const { rerender } = render(<RunsView scope={{ deployment_id: ID }} />);
    await waitFor(() => expect(read).toHaveBeenCalled());
    rerender(<RunsView scope={{}} />);
    expect(await screen.findByText('local run')).toBeInTheDocument();
    answer([run('c', 'cloud run')]);
    await Promise.resolve();
    expect(screen.queryByText('cloud run')).toBeNull();
    expect(asked).not.toHaveBeenCalled();
  });

  it('a machine that cannot be reached says so, without the rows shown before', async () => {
    vi.spyOn(apiClient, 'get').mockResolvedValue({ runs: [run('l', 'local run')] });
    vi.spyOn(Deployment, 'getById').mockResolvedValue(cloud(() => Promise.reject(new Error('paused'))));
    const { rerender } = render(<RunsView scope={{}} />);
    await screen.findByText('local run');
    rerender(<RunsView scope={{ deployment_id: ID }} />);
    expect(await screen.findByText(/Could not reach this cloud machine/)).toBeInTheDocument();
    expect(screen.queryByText('local run')).toBeNull();
  });

  it('a run opens from its row, also for a deployment only the hub holds', async () => {
    vi.spyOn(Deployment, 'getById').mockRejectedValue(new Error('not here'));
    vi.spyOn(Deployment, 'fromHub').mockResolvedValue(cloud(() => Promise.resolve([run('c', 'cloud run')])));
    const local = vi.spyOn(apiClient, 'get');
    render(<RunsView scope={{ deployment_id: ID }} selectedId="c" />);
    expect(await screen.findByTestId('cloud-run-detail')).toHaveTextContent('asked cloud run');
    expect(local).not.toHaveBeenCalled();
  });
});

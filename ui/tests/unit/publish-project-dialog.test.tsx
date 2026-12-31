/**
 * `PublishProjectDialog` hands over to the invite only once the share has settled: the
 * project's row turns `remote` while its files may still be on their way to the hub.
 */
import '@testing-library/jest-dom/vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import type { Project } from '@sdk';

const h = vi.hoisted(() => ({ project: {} as Record<string, unknown>, share: vi.fn(), error: vi.fn() }));

vi.mock('@src/hooks/entity-hooks', () => ({ useEntity: () => ({ data: h.project }) }));
vi.mock('@src/hooks/use-cloud-login-gate', () => {
  const login = () => Promise.resolve({ ok: true });
  return { useCloudLoginGate: () => login };
});
vi.mock('@src/navigation/hub-runtime', () => ({ isHubOnly: () => false }));
vi.mock('@src/notifications', () => ({ notify: { success: vi.fn(), error: h.error } }));
vi.mock('@src/components/assets/ProjectPickerModal', () => ({
  ProjectPickerModal: ({ open, onConfirm }: { open: boolean; onConfirm: (ids: string[], items: object[]) => void }) =>
    open ? (
      <button type="button" onClick={() => onConfirm([PROJECT_ID], [{ id: PROJECT_ID, name: 'Course' }])}>
        pick-course
      </button>
    ) : null,
}));

import { ShareProjectButton } from '@src/components/organization/budgets/ShareProjectPanel';
import { PublishProjectDialog } from '@src/components/project-home/PublishProjectDialog';

const PROJECT_ID = '550e8400-e29b-41d4-a716-446655440002';
const TEAM_ID = '550e8400-e29b-41d4-a716-446655440001';

const row = (remote: boolean) => ({ id: 'p1', typeId: 'project-p1', name: 'Course', remote, share: h.share });

beforeEach(() => {
  vi.clearAllMocks();
  h.project = row(false);
});

/** Press "Link to cloud", then let the hub's announcement of the row arrive while the share still runs. */
async function linkAndAnnounce() {
  const settle = { resolve: (() => {}) as (value: unknown) => void, reject: (() => {}) as (value: Error) => void };
  h.share.mockReturnValue(new Promise((resolve, reject) => Object.assign(settle, { resolve, reject })));
  const onPublished = vi.fn();
  const dialog = () => (
    <PublishProjectDialog
      project={h.project as unknown as Project}
      open
      onOpenChange={vi.fn()}
      onPublished={onPublished}
    />
  );
  const { rerender } = render(dialog());
  await userEvent.click(screen.getByTestId('project-publish'));
  await waitFor(() => expect(h.share).toHaveBeenCalledTimes(1));
  h.project = row(true);
  rerender(dialog());
  expect(onPublished).not.toHaveBeenCalled();
  expect(screen.getByTestId('project-publish')).toHaveAttribute('data-state', 'local');
  return { settle, onPublished };
}

it('hands over once the share has succeeded', async () => {
  const { settle, onPublished } = await linkAndAnnounce();

  await act(() => Promise.resolve(settle.resolve(h.project)));

  await waitFor(() => expect(onPublished).toHaveBeenCalledTimes(1));
});

it('stays open when the share failed', async () => {
  const { settle, onPublished } = await linkAndAnnounce();

  await act(() => Promise.resolve(settle.reject(new Error('Could not push the files'))));

  await waitFor(() =>
    expect(h.error).toHaveBeenCalledWith(expect.objectContaining({ message: 'Could not push the files' })),
  );
  expect(onPublished).not.toHaveBeenCalled();
  expect(screen.getByTestId('publish-project-dialog')).toBeInTheDocument();
});

it('sharing with a team keeps the popup until its share has succeeded', async () => {
  let succeed = (() => {}) as (value: unknown) => void;
  h.share.mockReturnValue(new Promise((resolve) => (succeed = resolve)));
  const panel = () => <ShareProjectButton teamId={TEAM_ID} teamName="Physics" />;
  const { rerender } = render(panel());
  await userEvent.click(screen.getByTestId(`team-share-project-${TEAM_ID}`));
  await userEvent.click(await screen.findByText('pick-course'));
  await userEvent.click(await screen.findByTestId('project-publish'));
  await waitFor(() => expect(h.share).toHaveBeenCalledTimes(1));

  h.project = row(true);
  rerender(panel());
  expect(screen.getByTestId('publish-project-dialog')).toBeInTheDocument();
  expect(screen.queryByTestId('team-share-project-dialog')).not.toBeInTheDocument();

  await act(() => Promise.resolve(succeed(h.project)));

  expect(await screen.findByTestId('team-share-project-dialog')).toBeInTheDocument();
});

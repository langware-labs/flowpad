/** A Credential file written the older way is listed with one Rewrite, which names it and its project. */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({ rewrite: vi.fn(), refresh: vi.fn() }));

vi.mock('@sdk', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  credentialsService: { rewrite: h.rewrite },
}));
vi.mock('@src/components/credentials/use-credentials', () => ({ useRefreshCredentials: () => h.refresh }));

import { RefusedFiles } from '@src/components/credentials-view/RefusedFiles';

const FILE = { name: 'mailbox', path: '/p/agentic-assets/credential/mailbox/credential.json', scope: 'project', reason: 'older' };

describe('RefusedFiles', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('draws nothing when every file is read', () => {
    render(<RefusedFiles refused={[]} projectId="proj-a" />);
    expect(screen.queryByTestId('credential-files-refused')).toBeNull();
  });

  it('rewrites the file in its project, then reads the status again', async () => {
    h.rewrite.mockResolvedValue({ ...FILE, reason: '' });
    render(<RefusedFiles refused={[FILE]} projectId="proj-a" />);

    fireEvent.click(screen.getByRole('button', { name: 'Rewrite' }));

    await waitFor(() => expect(h.refresh).toHaveBeenCalled());
    expect(h.rewrite).toHaveBeenCalledWith('mailbox', 'proj-a');
  });

  it('says why a rewrite failed, on the row', async () => {
    h.rewrite.mockRejectedValue(new Error('a method names X'));
    render(<RefusedFiles refused={[FILE]} projectId="proj-a" />);

    fireEvent.click(screen.getByRole('button', { name: 'Rewrite' }));

    expect(await screen.findByText('a method names X')).toBeTruthy();
    expect(h.refresh).not.toHaveBeenCalled();
  });
});

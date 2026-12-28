/** A Credential file Flowpad could not rewrite by itself is listed with why, and one Try again. */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({ rewrite: vi.fn(), refresh: vi.fn() }));

vi.mock('@sdk', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  credentialsService: { rewrite: h.rewrite },
}));
vi.mock('@src/components/credentials/use-credentials', () => ({ useRefreshCredentials: () => h.refresh }));

import { RefusedFiles } from '@src/components/credentials-view/RefusedFiles';

const FILE = { name: 'mailbox', path: '/p/agentic-assets/credential/mailbox/credential.json', scope: 'project', reason: 'no method lists PASSWORD' };

describe('RefusedFiles', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('draws nothing when every file is read', () => {
    render(<RefusedFiles refused={[]} projectId="proj-a" />);
    expect(screen.queryByTestId('credential-files-refused')).toBeNull();
  });

  it('says why the file was not rewritten, and tries again in its project', async () => {
    h.rewrite.mockResolvedValue({ ...FILE, reason: '' });
    render(<RefusedFiles refused={[FILE]} projectId="proj-a" />);

    expect(screen.getByTestId('credential-file-refused-mailbox').textContent).toContain('no method lists PASSWORD');
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));

    await waitFor(() => expect(h.refresh).toHaveBeenCalled());
    expect(h.rewrite).toHaveBeenCalledWith('mailbox', 'proj-a');
  });

});

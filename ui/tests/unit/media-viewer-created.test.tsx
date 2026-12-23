import { cleanup, render, screen } from '@testing-library/react';
import { AssetEditor, FSEntry, fsManager, fsStore } from '@sdk';
import { MemoryRouter, Route, Routes } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MediaViewer } from '@src/components/media-viewer/MediaViewer';

const FOLDER = 'compute_node-@local/pics';

async function show(created?: number) {
  const items = [new FSEntry({ vfs_abs_path: `${FOLDER}/a.png`, is_dir: false, created })];
  const list = vi
    .spyOn(fsManager, 'listDirectory')
    .mockResolvedValue({ items, path: '/pics', totalSize: 0, itemCount: 1 });
  render(
    <MemoryRouter initialEntries={['/dock/home']}>
      <Routes>
        <Route path="/dock/*" element={<MediaViewer path={`${FOLDER}/a.png`} kind={AssetEditor.IMAGE} />} />
      </Routes>
    </MemoryRouter>,
  );
  await vi.waitFor(() => expect(list).toHaveBeenCalledTimes(1));
}

afterEach(() => {
  cleanup();
  fsStore.getState().clearCache();
  vi.restoreAllMocks();
});

describe('the media viewer says when the file was created', () => {
  it('shows the day and how long ago, beside the name', async () => {
    const threeDaysAgo = Date.now() / 1000 - 3 * 86_400;
    await show(threeDaysAgo);
    const year = new Date(threeDaysAgo * 1000).getFullYear();
    expect((await screen.findByTestId('media-viewer-created')).textContent).toMatch(
      new RegExp(`^Created .*${year} · 3d ago$`),
    );
  });

  it('shows the name alone where the OS keeps no creation time', async () => {
    await show(undefined);
    expect(screen.getByTestId('media-viewer-name').textContent).toBe('a.png');
    expect(screen.queryByTestId('media-viewer-created')).toBeNull();
  });
});

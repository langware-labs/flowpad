import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { AssetEditor, FSEntry, fsManager, fsStore } from '@sdk';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MediaViewer } from '@src/components/media-viewer/MediaViewer';

const FOLDER = 'compute_node-@local/pics';

async function show(created?: number) {
  const items = [new FSEntry({ vfs_abs_path: `${FOLDER}/a.png`, is_dir: false, created })];
  const list = vi
    .spyOn(fsManager, 'listDirectory')
    .mockResolvedValue({ items, path: '/pics', totalSize: 0, itemCount: 1 });
  render(
    <MemoryRouter>
      <MediaViewer path={`${FOLDER}/a.png`} kind={AssetEditor.IMAGE} />
    </MemoryRouter>,
  );
  await vi.waitFor(() => expect(list).toHaveBeenCalledTimes(1));
}

afterEach(() => {
  cleanup();
  fsStore.getState().clearCache();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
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

describe('the media viewer hands the image over', () => {
  it('downloads the file under its own name', async () => {
    await show(undefined);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, blob: () => Promise.resolve(new Blob(['x'])) }));
    URL.createObjectURL = vi.fn(() => 'blob:a');
    URL.revokeObjectURL = vi.fn();
    const saved: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      saved.push(this.download);
    });
    fireEvent.click(screen.getByTestId('media-viewer-download'));
    await vi.waitFor(() => expect(saved).toEqual(['a.png']));
  });

  it('offers to copy the image', async () => {
    await show(undefined);
    expect(screen.getByTestId('media-viewer-copy').textContent).toBe('Copy image');
  });

  it('offers to copy the full path, beside the name', async () => {
    await show(undefined);
    expect(screen.getByTestId('media-viewer-copy-path').getAttribute('title')).toBe('Copy path: /pics/a.png');
  });
});

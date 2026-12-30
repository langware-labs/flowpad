/**
 * The display strip says when the shown document was updated and when it was last viewed:
 * the view BEFORE this one, since "viewed just now" would be true of anything on screen.
 */
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, renderHook, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { StrictMode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { listDirectory, watchFile } = vi.hoisted(() => ({ listDirectory: vi.fn(), watchFile: vi.fn() }));
vi.mock('@sdk/services/fsService', async (importOriginal) => {
  const original = await importOriginal<typeof import('@sdk/services/fsService')>();
  Object.assign(original.fsManager, { listDirectory, watchFile });
  return original;
});

import { DocTimes } from '@src/pages/flow-page/doc-times';
import { useLastViewed } from '@src/hooks/use-last-viewed';

const PATH = '/work/acme/index.html';
const NOW = new Date('2026-12-30T12:00:00Z').getTime();
const MIN = 60_000;
const HOUR = 60 * MIN;

beforeEach(() => {
  localStorage.clear();
  vi.spyOn(Date, 'now').mockReturnValue(NOW);
  watchFile.mockReturnValue(() => {});
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const folder = (modified: number) => ({
  items: [{ name: 'index.html', created: (NOW - 50 * HOUR) / 1000, last_modified: modified / 1000 }],
});

describe('DocTimes', () => {
  it('shows both times, the exact ones on hover, and follows a change on disk', async () => {
    listDirectory.mockResolvedValue(folder(NOW - 2 * HOUR));
    render(<DocTimes path={PATH} viewed={NOW - 26 * HOUR} />);
    await waitFor(() => expect(screen.getByTestId('doc-times')).toHaveTextContent('Updated 2h ago · Viewed 1d ago'));

    await userEvent.hover(screen.getByTestId('doc-times'));
    const details = await screen.findByTestId('doc-times-details');
    for (const text of ['Created', 'Dec 28, 2026', '2d ago', 'Updated', 'Viewed', 'Dec 29, 2026'])
      expect(details).toHaveTextContent(text);

    listDirectory.mockResolvedValue(folder(NOW));
    act(() => void watchFile.mock.calls[0][2]());
    await waitFor(() => expect(screen.getByTestId('doc-times')).toHaveTextContent('Updated just now'));
  });

  it('keeps the view time when the file cannot be read', async () => {
    listDirectory.mockRejectedValue(new Error('gone'));
    render(<DocTimes path={PATH} viewed={NOW - 5 * MIN} />);
    await waitFor(() => expect(listDirectory).toHaveBeenCalled());
    expect(screen.getByTestId('doc-times')).toHaveTextContent(/^Viewed 5m ago$/);
  });
});

describe('useLastViewed', () => {
  const view = (path = PATH) => renderHook(() => useLastViewed(path), { wrapper: StrictMode });
  const at = (ms: number) => vi.mocked(Date.now).mockReturnValue(ms);

  it('answers the end of the view before this one; a quick return is still the same view', () => {
    const first = view();
    expect(first.result.current).toBe(NOW);
    at(NOW + 10 * MIN);
    first.unmount();

    at(NOW + 3 * HOUR);
    const second = view();
    expect(second.result.current).toBe(NOW + 10 * MIN);
    second.unmount();

    at(NOW + 3 * HOUR + MIN / 2);
    expect(view().result.current).toBe(NOW + 10 * MIN);
    expect(view('/work/acme/other.html').result.current).toBe(NOW + 3 * HOUR + MIN / 2);
  });
});

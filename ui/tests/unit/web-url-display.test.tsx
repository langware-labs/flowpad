/**
 * How an external page is shown: a refused frame goes straight to the browser,
 * an unreachable one gets a warning with Open in browser / Try again.
 *
 * `PersistentIframe` is stubbed because jsdom cannot load a cross-origin frame,
 * and the frame's events are not a signal anyway (a refused frame fires `onload`).
 * `apiClient` is stubbed at the transport edge; the header rules themselves are
 * pinned against a real server in `tests/unit/test_webpage_status.py`.
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { WebpageStatus } from '@src/components/web-url-display/classify';

const mocks = vi.hoisted(() => ({
  post: vi.fn(),
  openExternal: vi.fn(),
}));

vi.mock('@sdk/client', () => ({ __esModule: true, default: { post: mocks.post } }));
vi.mock('@src/lib/open-external', () => ({ openExternal: mocks.openExternal }));
vi.mock('@src/components/persistent-iframe', async () => {
  const { forwardRef } = await import('react');
  return {
    __esModule: true,
    default: forwardRef((props: Record<string, unknown>, _ref) => <div data-testid="stub-iframe" data-src={props.src as string} />),
  };
});

const { WebUrlDisplay } = await import('@src/components/web-url-display/WebUrlDisplay');
const { classifyWebpageStatus } = await import('@src/components/web-url-display/classify');
const { clearWebpageStatusCache } = await import('@src/components/web-url-display/useWebpageStatus');
const { dataManager, pointerForWebUrl, TypeId } = await import('@sdk');

const URL_ = 'https://github.com/acme/hub/pull/1138';

function status(patch: Partial<WebpageStatus>): WebpageStatus {
  return {
    url: URL_,
    reachable: true,
    http_status: 200,
    nav_error: null,
    frame_blocked: false,
    frame_block_reason: null,
    ...patch,
  };
}

describe('classifyWebpageStatus', () => {
  it('warns on a refused frame even when the backend got a 404', () => {
    expect(classifyWebpageStatus(status({ http_status: 404, frame_blocked: true }))).toBe('frame_blocked');
  });

  it('never warns on an HTTP status alone — the backend has no cookies', () => {
    expect(classifyWebpageStatus(status({ http_status: 404 }))).toBeNull();
    expect(classifyWebpageStatus(status({ http_status: 403 }))).toBeNull();
  });

  it('warns when nothing answers', () => {
    expect(classifyWebpageStatus(status({ reachable: false, nav_error: 'dns_failure' }))).toBe('unreachable');
    expect(classifyWebpageStatus(status({ reachable: false, nav_error: 'connection_refused' }))).toBe('unreachable');
  });

  it('does not blame the page for a check that broke', () => {
    expect(classifyWebpageStatus(status({ reachable: false, nav_error: 'probe_error' }))).toBeNull();
    expect(classifyWebpageStatus(null)).toBeNull();
  });
});

describe('WebUrlDisplay', () => {
  beforeEach(() => {
    mocks.post.mockReset();
    mocks.openExternal.mockReset();
    clearWebpageStatusCache();
  });

  afterEach(() => {
    cleanup();
  });

  it('hands the page the key an agent showed it with, and checks its address without it', async () => {
    const page = 'http://localhost:5099/x?a=1#top';
    mocks.post.mockResolvedValue(status({ url: page }));
    const { rerender } = render(<WebUrlDisplay url={page} stateKey="agents-key" />);
    const src = () => screen.getByTestId('stub-iframe').getAttribute('data-src');
    await waitFor(() => expect(src()).toBe('http://localhost:5099/x?a=1&state=agents-key#top'));
    expect(JSON.stringify(mocks.post.mock.calls)).not.toContain('agents-key');
    rerender(<WebUrlDisplay url={page} />);
    expect(src()).toBe(page);
  });

  it('checks the page with this app as the embedder', async () => {
    mocks.post.mockResolvedValue(status({}));
    render(<WebUrlDisplay url={URL_} />);
    await waitFor(() => expect(mocks.post).toHaveBeenCalledTimes(1));
    expect(mocks.post).toHaveBeenCalledWith('/api/v1/web/status', {
      url: URL_,
      embedder_origin: window.location.origin,
    });
  });

  it('shows the page with no warning when it can be framed', async () => {
    mocks.post.mockResolvedValue(status({}));
    render(<WebUrlDisplay url={URL_} />);
    await waitFor(() => expect(mocks.post).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.getByTestId('stub-iframe')).toBeTruthy();
    expect(screen.queryByTestId('web-url-warning')).toBeNull();
  });

  it('a refused frame opens in the browser by itself and dismisses the pane, with no card to click', async () => {
    mocks.post.mockResolvedValue(status({ frame_blocked: true }));
    const onOpenedInBrowser = vi.fn();
    render(<WebUrlDisplay url={URL_} onOpenedInBrowser={onOpenedInBrowser} />);
    await waitFor(() => expect(mocks.openExternal).toHaveBeenCalledWith(URL_));
    expect(mocks.openExternal).toHaveBeenCalledTimes(1);
    expect(onOpenedInBrowser).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId('web-url-warning')).toBeNull();
    // Nothing here will ever show it: the frame is not even loaded.
    expect(screen.queryByTestId('stub-iframe')).toBeNull();
  });

  it('does not fetch the site again when the display remounts', async () => {
    // A tab switch remounts the viewer; the parked frame does not reload, and
    // neither should the check.
    mocks.post.mockResolvedValue(status({ reachable: false, http_status: null, nav_error: 'dns_failure' }));
    const first = render(<WebUrlDisplay url={URL_} />);
    await screen.findByTestId('web-url-warning');
    first.unmount();

    render(<WebUrlDisplay url={URL_} />);
    await screen.findByTestId('web-url-warning');
    expect(mocks.post).toHaveBeenCalledTimes(1);
  });

  it('offers a retry for an unreachable page, which checks again', async () => {
    mocks.post.mockResolvedValueOnce(status({ reachable: false, http_status: null, nav_error: 'dns_failure' }));
    render(<WebUrlDisplay url={URL_} />);
    await screen.findByTestId('web-url-warning');

    mocks.post.mockResolvedValueOnce(status({}));
    fireEvent.click(screen.getByTestId('web-url-retry'));
    await waitFor(() => expect(mocks.post).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByTestId('web-url-warning')).toBeNull());
  });

  it('looks again when the backend shows this page again — a repaired server', async () => {
    // An auto_open op whose agent rung brought the server back navigates again:
    // a live `on_show` with the same web-app pointer. No click.
    mocks.post.mockResolvedValueOnce(status({ reachable: false, http_status: null, nav_error: 'connection_refused' }));
    render(<WebUrlDisplay url={URL_} />);
    await screen.findByTestId('web-url-warning');

    const session = new TypeId('agentic_process', '0b9a3f0e-1c2d-4e5f-8a6b-7c8d9e0f1a2b');
    dataManager.emit('on_entity_event', session, 'on_show', {
      kind: 'dock',
      view_type: 'web-app',
      pointer: pointerForWebUrl('https://example.com/other'),
    });
    await new Promise((r) => setTimeout(r, 0));
    expect(mocks.post).toHaveBeenCalledTimes(1);

    mocks.post.mockResolvedValueOnce(status({}));
    dataManager.emit('on_entity_event', session, 'on_show', {
      kind: 'dock',
      view_type: 'web-app',
      pointer: pointerForWebUrl(URL_),
    });
    await waitFor(() => expect(mocks.post).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByTestId('web-url-warning')).toBeNull());
  });

  it('a show of this page makes even a REMOUNTED display look again — not the cached verdict', async () => {
    // The same show that reports the repair also re-pins the session display, which
    // remounts it; the re-check queued in the old instance never runs.
    mocks.post.mockResolvedValueOnce(status({ reachable: false, http_status: null, nav_error: 'connection_refused' }));
    const first = render(<WebUrlDisplay url={URL_} />);
    await screen.findByTestId('web-url-warning');

    mocks.post.mockResolvedValue(status({}));
    dataManager.emit('on_entity_event', new TypeId('agentic_process', '0b9a3f0e-1c2d-4e5f-8a6b-7c8d9e0f1a2b'), 'on_show', {
      kind: 'dock',
      view_type: 'web-app',
      pointer: pointerForWebUrl(URL_),
    });
    first.unmount();

    render(<WebUrlDisplay url={URL_} />);
    await waitFor(() => expect(mocks.post.mock.calls.length).toBeGreaterThanOrEqual(2));
    await waitFor(() => expect(screen.queryByTestId('web-url-warning')).toBeNull());
  });

  it('shows the page untouched when the check itself fails, and tries again next mount', async () => {
    mocks.post.mockRejectedValue(new Error('backend down'));
    const first = render(<WebUrlDisplay url={URL_} />);
    await waitFor(() => expect(mocks.post).toHaveBeenCalledTimes(1));
    await new Promise((r) => setTimeout(r, 0));
    expect(screen.queryByTestId('web-url-warning')).toBeNull();
    first.unmount();

    render(<WebUrlDisplay url={URL_} />);
    await waitFor(() => expect(mocks.post).toHaveBeenCalledTimes(2));
  });
});

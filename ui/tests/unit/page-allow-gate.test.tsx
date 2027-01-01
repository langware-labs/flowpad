/**
 * `PageAllowGate` — a page runs only on a dock carrying a key the server knows. A page its opener minted
 * a key for opens at once; one a link points at asks the user first, in its own place, before anything
 * of it mounts. Allow writes the key the server gives this page into the address.
 */
import { apiClient } from '@sdk';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useEffect } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { DockPointer, STATE_KEY_PARAM } from '@src/navigation/DockPointer';
import { ViewType } from '@src/types/ViewType';

const h = vi.hoisted(() => ({
  dock: null as unknown,
  replaced: [] as unknown[],
  ready: true,
}));

vi.mock('@src/navigation/useDockNavigation', async () => {
  const { useState } = await import('react');
  return {
    // Reactive like the real hook: replacing the dock re-renders whoever reads it.
    useDockNavigation: () => {
      const [, redraw] = useState(0);
      return {
        currentDock: h.dock,
        navigation: {
          replaceDock: (dock: unknown) => {
            h.replaced.push(dock);
            h.dock = dock;
            redraw((n) => n + 1);
          },
        },
      };
    },
  };
});
vi.mock('@src/lib/focused-for', () => ({ useReadLongEnough: () => h.ready }));

const { PageAllowGate } = await import('@src/components/page-allow/PageAllowGate');

const PATH = '/Users/me/page.html';
const PAGE = `editor/html/vfs/compute_node-@local${PATH}`;
const KEY = 'k'.repeat(32);
/** The key of its own the server gives a page that is let in. */
const LET_IN = 'p'.repeat(32);
const answer = (enforced: boolean, probed: { context: Record<string, string> } | null) => ({
  enforced,
  state: null,
  probed,
});

let posted: unknown[];
/** The local server: what it asks for, which keys it knows, and whether this page was let in for good before. */
function server(opts: { enforced: boolean; known?: Record<string, Record<string, string>>; remembered?: boolean; app?: string }) {
  vi.spyOn(apiClient, 'get').mockImplementation(async (_url: string, config?: { params?: { probe?: string } }) => {
    const probe = config?.params?.probe;
    const context = probe ? opts.known?.[probe] : undefined;
    return answer(opts.enforced, context ? { context } : null);
  });
  vi.spyOn(apiClient, 'post').mockImplementation(async (_url: string, body: unknown) => {
    posted.push(body);
    return { key: opts.remembered || (body as { allow?: string }).allow ? LET_IN : null, app: opts.app ?? '', lasts: opts.app ? 'removed' : 'change' };
  });
}

/** Every key a page ran under, however briefly. */
let ran: string[];
function Page({ stateKey = '', process = '' }: { stateKey?: string; process?: string }) {
  useEffect(() => void ran.push(stateKey), [stateKey]);
  return <div data-testid="page" data-key={stateKey} data-process={process} />;
}
const ui = () => (
  <PageAllowGate title="page.html" path={PATH}>
    {({ stateKey, context }) => <Page stateKey={stateKey} process={context.process} />}
  </PageAllowGate>
);

beforeEach(() => {
  h.dock = new DockPointer(ViewType.ASSETS, PAGE).withHost('proc-1');
  h.replaced = [];
  h.ready = true;
  posted = [];
  ran = [];
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('PageAllowGate', () => {
  it('runs a page at once on a server that asks for no key', async () => {
    server({ enforced: false });

    render(ui());

    expect(await screen.findByTestId('page')).toBeTruthy();
    expect(screen.queryByTestId('page-allow-card')).toBeNull();
  });

  it('runs a page its opener minted a key for, and hands it what the key names', async () => {
    server({ enforced: true, known: { [KEY]: { process: 'agentic_process-1' } } });
    h.dock = (h.dock as DockPointer).withOption(STATE_KEY_PARAM, KEY);

    render(ui());

    const page = await screen.findByTestId('page');
    expect(page.getAttribute('data-key')).toBe(KEY);
    expect(page.getAttribute('data-process')).toBe('agentic_process-1');
  });

  it('asks first when a link names the page, and mounts nothing of it', async () => {
    server({ enforced: true });

    render(ui());

    expect(await screen.findByTestId('page-allow-card')).toBeTruthy();
    expect(screen.getByTestId('page-allow-always').textContent).toBe('Always allow this page');
    expect(screen.getByTestId('page-allow-title').textContent).toContain('page.html');
    expect(screen.getByTestId('page-allow-card').textContent).toContain('Always lasts until its file changes.');
    expect(screen.queryByTestId('page')).toBeNull();
  });

  it('asks again for a key the server never minted', async () => {
    server({ enforced: true, known: {} });
    h.dock = (h.dock as DockPointer).withOption(STATE_KEY_PARAM, 'z'.repeat(32));

    render(ui());

    expect(await screen.findByTestId('page-allow-card')).toBeTruthy();
  });

  it('runs nothing of a page a link names when it takes the place of an allowed one', async () => {
    server({ enforced: true, known: { [KEY]: {} } });
    h.dock = (h.dock as DockPointer).withOption(STATE_KEY_PARAM, KEY);
    const view = render(ui());
    await screen.findByTestId('page');

    h.dock = new DockPointer(ViewType.ASSETS, PAGE);
    view.rerender(ui());

    expect(await screen.findByTestId('page-allow-card')).toBeTruthy();
    expect(ran).toEqual([KEY]);
  });

  it('runs an allowed page with a key of its own, which its address keeps', async () => {
    server({ enforced: true, known: { [LET_IN]: {} } });
    render(ui());

    fireEvent.click(await screen.findByTestId('page-allow-accept'));

    const page = await screen.findByTestId('page');
    expect(posted).toEqual([{ path: PATH, allow: undefined }, { path: PATH, allow: 'once' }]);
    expect((h.replaced[0] as DockPointer).options?.[STATE_KEY_PARAM]).toBe(LET_IN);
    expect(page.getAttribute('data-key')).toBe(LET_IN);
  });

  it('says which app an Always is to, when the page is in an app’s folder', async () => {
    server({ enforced: true, app: 'Sales Desk' });
    render(ui());

    const always = await screen.findByTestId('page-allow-always');
    expect(always.textContent).toBe('Always allow “Sales Desk”');
    expect(screen.getByTestId('page-allow-card').textContent).toContain('until you remove it in App access');
    fireEvent.click(always);
    await screen.findByTestId('page');
    expect(posted.at(-1)).toEqual({ path: PATH, allow: 'always' });
  });

  it('takes no yes until the card was read, and says when the server did not take it', async () => {
    server({ enforced: true });
    h.ready = false;
    const view = render(ui());
    expect((await screen.findByTestId('page-allow-accept')).hasAttribute('disabled')).toBe(true);
    expect(screen.getByTestId('page-allow-deny').hasAttribute('disabled')).toBe(false);

    h.ready = true;
    view.rerender(ui());
    vi.spyOn(apiClient, 'post').mockRejectedValue(new Error('refused'));
    fireEvent.click(screen.getByTestId('page-allow-accept'));
    expect((await screen.findByRole('alert')).textContent).toContain('Try again');
    expect(screen.queryByTestId('page')).toBeNull();
  });

  it('loads the page without a context when the server is not running', async () => {
    vi.spyOn(apiClient, 'get').mockRejectedValue(Object.assign(new Error('Network Error'), { isServiceUnavailable: true }));

    render(ui());

    expect(await screen.findByTestId('page')).toBeTruthy();
    expect(screen.queryByTestId('page-allow-card')).toBeNull();
  });

  it('does not run a page the user refuses', async () => {
    server({ enforced: true });
    render(ui());

    fireEvent.click(await screen.findByTestId('page-allow-deny'));

    expect(screen.getByText(/has not run/)).toBeTruthy();
    expect(screen.queryByTestId('page')).toBeNull();
    expect(posted).toEqual([{ path: PATH, allow: undefined }]);
  });

  it('remembers a page the user always allows, and runs it without asking next time', async () => {
    server({ enforced: true, known: { [LET_IN]: {} } });
    render(ui());
    fireEvent.click(await screen.findByTestId('page-allow-always'));
    await screen.findByTestId('page');
    expect(posted).toContainEqual({ path: PATH, allow: 'always' });
    cleanup();

    h.dock = new DockPointer(ViewType.ASSETS, PAGE);
    server({ enforced: true, known: { [LET_IN]: {} }, remembered: true });
    render(ui());

    expect((await screen.findByTestId('page')).getAttribute('data-key')).toBe(LET_IN);
    expect(screen.queryByTestId('page-allow-card')).toBeNull();
  });
});

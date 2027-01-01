/**
 * Going back to a warm app (`S2 dev-ok`, webapp-lifecycle/tier1_stubs) shows its frame in the same commit as the
 * chrome around it, so chrome that a navigation does not change must not be drawn by it:
 *  - the project chip, whose list follows the address only when one of its actions runs;
 *  - an app view parked in the pool;
 *  - the address, once per navigation: new widths alone do not draw it again.
 */
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { forwardRef, type ReactElement } from 'react';
import { createMemoryRouter, MemoryRouter, Outlet, RouterProvider } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({
  chipDraws: 0,
  viewDraws: 0,
  crumbDraws: 0,
  crumbWidth: 0,
  fieldWidth: 0,
  resize: () => {},
  buckets: { buckets: [], globalTabCount: 0, closeGlobal: async () => {} },
  openTabs: new Set(['tab-a']),
  context: { project: null, computeNode: null, desktopInfo: null, workdir: null },
  display: {
    loading: false,
    theme: 'light',
    view: 'desk',
    src: 'http://localhost:49650/tasks-app/',
    runtime: 'dev',
    available: ['dev'],
    idleDev: null,
    endpoint: { id: 'ep', project_id: null, webapp_id: null, backend: { type: 'proxy', port: 49650 } },
  },
}));

vi.mock('@src/hooks/useContext', () => ({ useContext: () => h.context }));
vi.mock('@src/tabs/use-tab-manager', () => ({
  useTabProjectBuckets: () => h.buckets,
  useOpenTabHashes: () => h.openTabs,
}));
vi.mock('@src/tabs/project-entry', () => ({}));
vi.mock('@src/components/open-project-component/open-project-component', () => ({ OpenProjectComponent: () => null }));
// The runtime's glyph is part of the pill: it is drawn each time the pill is.
vi.mock('@src/components/graph-view/icons/IconWithBadge', () => ({
  IconWithBadge: () => {
    h.chipDraws += 1;
    return null;
  },
}));
vi.mock('@src/hooks/flow-hooks', async (orig) => ({
  ...(await orig<typeof import('@src/hooks/flow-hooks')>()),
  useAppDisplay: () => h.display,
}));
vi.mock('@sdk/react/hooks', async (orig) => ({
  ...(await orig<typeof import('@sdk/react/hooks')>()),
  useEntity: () => ({ data: undefined, isLoading: false, notFound: false }),
}));
vi.mock('@src/components/webapp-display/WebappDisplay', () => ({
  WebappDisplay: forwardRef(function WebappDisplay() {
    h.viewDraws += 1;
    return null;
  }),
}));

import { RuntimeKind, tabManager } from '@sdk';
import { AppPool } from '@src/components/app-pool/AppPool';
import { AppSlot } from '@src/components/app-pool/AppSlot';
import { appPool } from '@src/components/terminal/terminal-pool';
import { AddressField } from '@src/components/top-nav-bar/AddressField';
import { RuntimeChip } from '@src/components/top-nav-bar/RuntimeChip';
import type { Crumb } from '@src/components/top-nav-bar/use-entity-breadcrumbs';
import { TooltipProvider } from '@src/components/ui/tooltip';
import { useCurrentDock } from '@src/navigation/useDockNavigation';

const FIRST = '/dock/preferences';
const SECOND = '/dock/tasks/all';
const VIEWER = { artifactId: null, endpointId: '671e7350-2fe3-416f-b497-a1bfc494274a', route: 'tasks-app' };

/** The address on screen: proof that a navigation reached the shell. */
function Address() {
  return <div data-testid="address">{useCurrentDock()?.viewType}</div>;
}

/** `chrome` in a shell route that stays mounted across navigations, as `FlowPage` does. */
function openShell(chrome: ReactElement, at: string) {
  const shell = (
    <>
      {chrome}
      <Address />
      <Outlet />
    </>
  );
  const router = createMemoryRouter(
    [
      {
        element: shell,
        children: [
          { path: '/app', element: <AppSlot viewKey="app::x" tabHash="tab-a" viewer={VIEWER} /> },
          { path: '/dock/:viewType/*', element: null },
        ],
      },
    ],
    { initialEntries: [at] },
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <RouterProvider router={router} />
      </TooltipProvider>
    </QueryClientProvider>,
  );
  return async (to: string) => {
    await act(async () => {
      await router.navigate(to);
    });
  };
}

const CrumbIcon = (() => {
  h.crumbDraws += 1;
  return null;
}) as unknown as Crumb['Icon'];
const trail = (...labels: string[]): Crumb[] =>
  labels.map((label, i) => ({
    key: label,
    label,
    Icon: CrumbIcon,
    pointer: null,
    kind: i === labels.length - 1 ? 'current' : 'ancestor',
  }));

beforeEach(() => {
  Object.assign(h, { chipDraws: 0, viewDraws: 0, crumbDraws: 0, crumbWidth: 100, fieldWidth: 250 });
  vi.spyOn(tabManager, 'isHydrated').mockReturnValue(true);
  vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('offline'))));
  vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockImplementation(() => h.crumbWidth);
  vi.spyOn(Element.prototype, 'clientWidth', 'get').mockImplementation(() => h.fieldWidth);
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(changed: () => void) {
        h.resize = changed;
      }
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
});
afterEach(() => {
  cleanup();
  appPool.resetForTests();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('chrome a navigation does not concern', () => {
  it('the project chip is not drawn again', async () => {
    const go = openShell(<RuntimeChip kind={RuntimeKind.SANDBOX} project={null} />, FIRST);
    await act(async () => {});
    const before = screen.getByTestId('address').textContent;
    const drawn = h.chipDraws;
    expect(drawn).toBeGreaterThan(0);

    await go(SECOND);
    expect(screen.getByTestId('address').textContent).not.toBe(before);
    expect(h.chipDraws).toBe(drawn);
  });

  it('an app view parked in the pool is not drawn again', async () => {
    const go = openShell(<AppPool />, '/app');
    await act(async () => {});
    await go(FIRST);
    const before = screen.getByTestId('address').textContent;
    const drawn = h.viewDraws;
    expect(drawn).toBeGreaterThan(0);

    await go(SECOND);
    expect(screen.getByTestId('address').textContent).not.toBe(before);
    expect(h.viewDraws).toBe(drawn);
  });
});

describe('the address', () => {
  const field = (crumbs: Crumb[]) => (
    <MemoryRouter>
      <AddressField crumbs={crumbs} onSearch={() => {}} />
    </MemoryRouter>
  );

  it('is drawn once for a new trail, whatever the new widths are', () => {
    const view = render(field(trail('Acme', 'Home')));
    h.crumbDraws = 0;

    h.crumbWidth = 60;
    view.rerender(field(trail('Acme', 'dev-ok')));
    h.fieldWidth = 200;
    act(() => h.resize());

    expect(screen.getByText('dev-ok')).toBeInTheDocument();
    expect(h.crumbDraws).toBe(2); // the two crumbs, once each
  });

  it('still folds the middle of a trail that does not fit', () => {
    const view = render(field(trail('Acme', 'Home')));
    view.rerender(field(trail('Acme', 'Session', 'notes.md')));

    expect(screen.getByTestId('top-nav-crumb-overflow')).toBeInTheDocument();
    expect(screen.queryByText('Session')).toBeNull();
    expect(screen.getByText('notes.md')).toBeInTheDocument();
  });
});

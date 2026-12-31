/**
 * A navigation draws again only what shows the address. Everything here reads the address through the product's own
 * hooks (`useViewMode`, `useAppDisplay`, `useDockNavigation`) in a real router:
 *  - an app view parked in the pool, and any `useViewMode()` reader, follow the view mode and nothing else;
 *  - the apps button follows only which app is on screen;
 *  - the title in the bar follows every navigation.
 */
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { forwardRef, memo, type ReactElement } from 'react';
import { createMemoryRouter, Outlet, RouterProvider } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({
  viewDraws: 0,
  probeDraws: 0,
  appButtonDraws: 0,
  apps: [] as unknown[],
  contextRevision: 0,
  contextListeners: new Set<() => void>(),
  openTabs: new Set(['tab-a']),
  buckets: { buckets: [], globalTabCount: 0 },
  context: {
    runtimeKind: 'desktop',
    project: null as unknown,
    computeNode: null,
    desktopInfo: null,
    workdir: null,
    activeEntity: null,
    activeEntityTypeId: null,
  },
  endpoint: {
    servedAt: () => ({
      id: 'ep',
      mount: 'tasks-app',
      remote: false,
      webapp_id: null,
      backend: { type: 'static' },
      serviceUrl: () => 'http://localhost:49650/tasks-app/',
    }),
  },
}));

vi.mock('@src/hooks/useContext', async () => {
  const { useSyncExternalStore } = await import('react');
  const subscribe = (onChange: () => void) => {
    h.contextListeners.add(onChange);
    return () => h.contextListeners.delete(onChange);
  };
  return {
    useContext: () => {
      useSyncExternalStore(subscribe, () => h.contextRevision);
      return h.context;
    },
  };
});
// What serves the app: the rows only. `useAppDisplay` itself is the real one.
vi.mock('@src/hooks/entity-hooks', async (orig) => ({
  ...(await orig<typeof import('@src/hooks/entity-hooks')>()),
  useEntity: () => ({ data: h.endpoint, isLoading: false }),
  useEntitiesQuery: () => ({ data: [], isLoading: false }),
}));
vi.mock('@src/components/webapp-display/WebappDisplay', () => ({
  WebappDisplay: forwardRef(function WebappDisplay() {
    h.viewDraws += 1;
    return null;
  }),
}));
vi.mock('@src/tabs/use-tab-manager', () => ({
  useLastKnownTab: () => null,
  useOpenTabHashes: () => h.openTabs,
  useTabProjectBuckets: () => h.buckets,
}));
vi.mock('@src/hooks/use-project-agents', async (orig) => ({
  ...(await orig<typeof import('@src/hooks/use-project-agents')>()),
  useProjectAgents: () => ({ agents: [] }),
  useListedAgents: () => [],
}));
// Read once per draw of the apps button.
vi.mock('@src/components/top-nav-bar/use-project-apps', async (orig) => ({
  ...(await orig<typeof import('@src/components/top-nav-bar/use-project-apps')>()),
  useProjectApps: () => {
    h.appButtonDraws += 1;
    return h.apps;
  },
}));
// The trail follows the address handed to it; how a trail is resolved has its own tests (top-bar-breadcrumbs).
vi.mock('@src/components/top-nav-bar/use-entity-breadcrumbs', async () => {
  const { useMemo } = await import('react');
  return {
    useEntityBreadcrumbs: (dock: { viewType: string } | null) => {
      const label = dock?.viewType ?? '';
      const crumbs = useMemo(() => [{ key: label, label, Icon: () => null, pointer: null, kind: 'current' }], [label]);
      return { crumbs, resolving: false, targetTypeId: null, targetTitle: label };
    },
  };
});
vi.mock('@src/components/top-nav-bar/TopBarActions', () => ({ TopBarActions: () => null }));
vi.mock('@src/components/help/ScreenAskForHelp', () => ({ ScreenAskForHelp: () => null }));
vi.mock('@src/components/top-nav-bar/RuntimeChip', () => ({ RuntimeChip: () => null }));
vi.mock('@src/components/top-nav-bar/ProjectSetupButton', () => ({ ProjectSetupButton: () => null }));
vi.mock('@src/components/workspace/workspace-switcher', () => ({ NewWorkspaceDialogHost: () => null }));
vi.mock('@src/hooks/use-workspaces', () => ({ useActiveWorkspace: () => ({ contains: () => true }) }));
vi.mock('@src/components/floating-chat/floating-chat-context', () => ({ useOptionalFloatingChat: () => null }));

import { tabManager, TypeId, type Project } from '@sdk';
import { AppPool } from '@src/components/app-pool/AppPool';
import { AppSlot } from '@src/components/app-pool/AppSlot';
import { appPool } from '@src/components/terminal/terminal-pool';
import { AppButton } from '@src/components/top-nav-bar/AppButton';
import { TopNavBar } from '@src/components/top-nav-bar/TopNavBar';
import type { ProjectApp } from '@src/components/top-nav-bar/use-project-apps';
import { TooltipProvider } from '@src/components/ui/tooltip';
import { LiveViewModeProvider, setViewMode, useViewMode, ViewMode } from '@src/contexts/view-mode-context';
import { DockPointer } from '@src/navigation/DockPointer';
import { useCurrentDock } from '@src/navigation/useDockNavigation';

const FIRST = '/dock/preferences';
const SECOND = '/dock/tasks/all';
const ADVANCED_SESSION = '/dock/shell/shell-1?viewMode=advanced';
const VIEWER = { artifactId: null, endpointId: '671e7350-2fe3-416f-b497-a1bfc494274a', route: 'tasks-app' };
const SHOP = '11111111-1111-4111-8111-111111111111';

/** The address on screen: proof that a navigation reached the shell. */
function Address() {
  return <div data-testid="address">{useCurrentDock()?.viewType}</div>;
}

/** `chrome` in a shell route that stays mounted across navigations, under the app's view mode. */
function openShell(chrome: ReactElement, at: string) {
  const shell = (
    <LiveViewModeProvider>
      {chrome}
      <Address />
      <Outlet />
    </LiveViewModeProvider>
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
    const before = screen.getByTestId('address').textContent;
    await act(async () => {
      await router.navigate(to);
    });
    expect(screen.getByTestId('address').textContent).not.toBe(before);
  };
}

beforeEach(() => {
  localStorage.clear();
  setViewMode(ViewMode.Standard);
  Object.assign(h, { viewDraws: 0, probeDraws: 0, appButtonDraws: 0, apps: [] });
  h.context.project = null;
  vi.spyOn(tabManager, 'isHydrated').mockReturnValue(true);
  vi.stubGlobal(
    'fetch',
    vi.fn(() => Promise.reject(new Error('offline'))),
  );
});
afterEach(() => {
  cleanup();
  appPool.resetForTests();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('the view mode', () => {
  const Probe = memo(function Probe() {
    h.probeDraws += 1;
    return <div data-testid="mode">{useViewMode()}</div>;
  });

  it('is drawn again when a navigation changes it, and only then', async () => {
    const go = openShell(<Probe />, FIRST);
    await act(async () => {});
    expect(screen.getByTestId('mode')).toHaveTextContent(ViewMode.Vibe);
    const drawn = h.probeDraws;

    await go(SECOND);
    expect(h.probeDraws).toBe(drawn);

    await go(ADVANCED_SESSION);
    expect(screen.getByTestId('mode')).toHaveTextContent(ViewMode.Advanced);
    expect(document.documentElement).toHaveAttribute('data-view', ViewMode.Advanced);

    await go(FIRST);
    expect(screen.getByTestId('mode')).toHaveTextContent(ViewMode.Vibe);
    expect(document.documentElement).toHaveAttribute('data-view', ViewMode.Vibe);
  });

  it('draws an app view parked in the pool again when it changes, and only then', async () => {
    const go = openShell(<AppPool />, '/app');
    await act(async () => {});
    await go(FIRST);
    const drawn = h.viewDraws;
    expect(drawn).toBeGreaterThan(0);

    await go(SECOND);
    expect(h.viewDraws).toBe(drawn);

    await go(ADVANCED_SESSION);
    expect(h.viewDraws).toBeGreaterThan(drawn);
  });
});

describe('the top bar', () => {
  it('the apps button follows which app is on screen, not the address', async () => {
    const typeId = new TypeId(`micro_app-${SHOP}`);
    h.apps = [
      {
        app: { id: SHOP, name: 'shop', displayName: 'shop', audience: 'app', type: 'micro_app', typeId },
        providerProjectId: 'p1',
      } as unknown as ProjectApp,
    ];
    const go = openShell(<AppButton project={{ id: 'p1', name: 'Trips' } as unknown as Project} />, FIRST);
    await act(async () => {});
    expect(screen.getByTestId('top-nav-app')).toBeEnabled();
    const drawn = h.appButtonDraws;

    await go(SECOND);
    expect(screen.getByTestId('top-nav-app')).toBeEnabled();
    await go(DockPointer.forAppEntity(typeId).toUrl('/'));
    expect(screen.getByTestId('top-nav-app')).toBeDisabled();
    await go(FIRST);
    expect(screen.getByTestId('top-nav-app')).toBeEnabled();
    expect(h.appButtonDraws).toBe(drawn);
  });

  it('the apps button is drawn again when a package is added to the project, which changes in place', async () => {
    const project = { id: 'p1', name: 'Trips', context_roots: ['/trips'], include_dirs: [] as string[] };
    h.context.project = project;
    const contextChanged = () =>
      act(() => {
        h.contextRevision += 1;
        h.contextListeners.forEach((listener) => listener());
      });
    openShell(<TopNavBar />, FIRST);
    await act(async () => {});
    const drawn = h.appButtonDraws;
    contextChanged();
    expect(h.appButtonDraws).toBe(drawn);

    project.include_dirs.push('/desk');
    project.context_roots.push('/desk');
    contextChanged();
    expect(h.appButtonDraws).toBeGreaterThan(drawn);
  });

  it('shows the title of the page a navigation lands on', async () => {
    const go = openShell(<TopNavBar />, FIRST);
    await act(async () => {});
    const title = () => within(screen.getByTestId('top-nav-address'));
    expect(title().getByText('preferences')).toBeInTheDocument();

    await go(SECOND);
    expect(title().getByText('tasks')).toBeInTheDocument();
    expect(title().queryByText('preferences')).toBeNull();
    expect(document.title).toContain('tasks');
  });
});

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, waitFor } from '@testing-library/react';
import { createBrowserRouter, RouterProvider, useLocation } from 'react-router';
import { afterEach, describe, expect, it } from 'vitest';
import {
  AgenticProcess,
  ContextEntitiesEnum,
  dataContext,
  dataManager,
  Project,
  tabManager,
  TypeId,
  type TabRow,
} from '@sdk';
import { TooltipProvider } from '@src/components/ui/tooltip';
import { HarnessCapabilitiesProvider } from '@src/contexts/HarnessCapabilitiesContext';
import { DockPointer } from '@src/navigation/DockPointer';
import { NavigationActions } from '@src/navigation/NavigationActions';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { UnifiedTabStrip } from '@src/pages/flow-page/content-panel/unified-tab-strip';
import { resetTabContentLifecycleForTests } from '@src/tabs/tab-content-lifecycle';
import { ViewMode } from '@src/contexts/view-mode-context';

const PROJECT_ID = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa01';
const DOC_ID = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbb02';
const PROCESS_ID = 'cccccccc-cccc-4ccc-8ccc-cccccccccc03';
const DOC_TAB_ID = 'dddddddd-dddd-4ddd-8ddd-dddddddddd04';
const VIBE_TAB_ID = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeee05';

const STANDALONE_DOC_URL = `/dock/project/${PROJECT_ID}/editor/markdown/typeid/markdown-${DOC_ID}?viewMode=standard`;
const STANDALONE_DOC_DOCK = DockPointer.fromUrl(STANDALONE_DOC_URL);
const HOSTED_DOC_DOCK = STANDALONE_DOC_DOCK.nestedInVibe(new TypeId(AgenticProcess.type, PROCESS_ID).toString());
const VIBE_HOST_DOCK = DockPointer.forVibeSession(PROCESS_ID);

function tabRow(overrides: Partial<TabRow> & Pick<TabRow, 'id' | 'pointer' | 'name'>): TabRow {
  return {
    target_type: 'markdown',
    target_id: DOC_ID,
    project_id: PROJECT_ID,
    icon_key: 'markdown',
    worktree: false,
    tab_order: 0,
    last_active_at: 1000,
    status: 'ready',
    is_disabled: false,
    visible: true,
    ...overrides,
  } as TabRow;
}

const DOC_TAB = tabRow({
  id: DOC_TAB_ID,
  pointer: STANDALONE_DOC_DOCK.tabHash!,
  name: 'vibe-origin-source.md',
  tab_order: 0,
  last_active_at: 1000,
});

const VIBE_TAB = tabRow({
  id: VIBE_TAB_ID,
  pointer: VIBE_HOST_DOCK.tabHash!,
  target_type: AgenticProcess.type,
  target_id: PROCESS_ID,
  icon_key: 'claude',
  name: 'Vibe chat',
  tab_order: 1,
  last_active_at: 2000,
});

function mountRealStrip(loader: (args: { request: Request }) => Promise<null> | null) {
  let navRef: NavigationActions | null = null;
  function Harness() {
    const { navigation } = useDockNavigation();
    const location = useLocation();
    navRef = navigation;
    return (
      <div>
        <div data-testid="loc">{`${location.pathname}${location.search}`}</div>
        <UnifiedTabStrip />
      </div>
    );
  }

  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const router = createBrowserRouter([
    {
      path: '/dock/:viewType/*',
      element: <Harness />,
      loader,
    },
    {
      path: '*',
      element: <Harness />,
      loader,
    },
  ]);

  const rendered = render(
    <QueryClientProvider client={queryClient}>
      <TooltipProvider>
        <HarnessCapabilitiesProvider>
          <RouterProvider router={router} />
        </HarnessCapabilitiesProvider>
      </TooltipProvider>
    </QueryClientProvider>,
  );

  return {
    ...rendered,
    router,
    queryClient,
    getNavigation: () => {
      if (!navRef) throw new Error('Harness did not mount');
      return navRef;
    },
  };
}

async function seedProjectAndTabs(tabs: TabRow[]) {
  window.history.replaceState(null, '', STANDALONE_DOC_URL);
  NavigationActions.resetPendingNavigationForTests();
  dataManager.updateEntityFromJson<Project>(new Project({ id: PROJECT_ID, name: 'Vibe Project' }) as never);
  await dataContext.setContextEntityTypeId(
    ContextEntitiesEnum.CurrentProjectTypeId,
    new TypeId(Project.type, PROJECT_ID),
  );
  tabManager.adoptGlobal(tabs);
}

afterEach(async () => {
  NavigationActions.resetPendingNavigationForTests();
  resetTabContentLifecycleForTests();
  tabManager.adoptGlobal([]);
  await dataContext.setContextEntityTypeId(ContextEntitiesEnum.CurrentProjectTypeId, null);
  window.history.replaceState(null, '', '/');
});

// flowpad:capsule tag
// version: 1
// data:
//   tags:
//     breadcrumb.test.tab_strip_pending_nav.rules: FAILING? read this tag's rules before
//       editing
// flowpad:endcapsule tag
describe('UnifiedTabStrip external-close fallback during in-flight navigation', () => {
  it('does not hijack an in-flight hosted-doc Vibe navigation when the old standalone tab closes', async () => {
    await seedProjectAndTabs([DOC_TAB, VIBE_TAB]);

    let releaseHostedLoader: (() => void) | null = null;
    const hostedPath = HOSTED_DOC_DOCK.toUrl('/').split('?')[0];
    const loader = ({ request }: { request: Request }) => {
      const pathname = new URL(request.url).pathname;
      if (pathname === hostedPath) {
        return new Promise<null>((resolve) => {
          releaseHostedLoader = () => resolve(null);
        });
      }
      return null;
    };

    const { getByTestId, getNavigation, queryByText } = mountRealStrip(loader);

    await waitFor(() => {
      expect(getByTestId('loc').textContent).toBe(STANDALONE_DOC_URL);
      expect(queryByText('vibe-origin-source.md')).not.toBeNull();
    });

    // Mirrors NavigationActions.enterVibeWithDoc:
    // 1. Start async navigation to the hosted document in Vibe.
    // 2. Close the old standalone document tab before loadAgentApp finishes.
    act(() => {
      getNavigation().openDock(HOSTED_DOC_DOCK);
    });

    await waitFor(() => {
      expect(releaseHostedLoader).not.toBeNull();
    });

    act(() => {
      tabManager.adoptGlobal([VIBE_TAB]);
    });

    // Let any unintended navigateAfterClose([]) effect flush before the hosted loader resolves.
    await act(async () => {
      await Promise.resolve();
      releaseHostedLoader?.();
    });

    await waitFor(() => {
      const url = getByTestId('loc').textContent ?? '';
      expect(url).toContain(hostedPath);
      expect(url).toContain(`viewMode=${ViewMode.Vibe}`);
    });
  });

  it('still lands on the surviving tab when the active tab closes externally with no navigation in flight', async () => {
    await seedProjectAndTabs([DOC_TAB, VIBE_TAB]);

    const { getByTestId, queryByText } = mountRealStrip(() => null);

    await waitFor(() => {
      expect(getByTestId('loc').textContent).toBe(STANDALONE_DOC_URL);
      expect(queryByText('vibe-origin-source.md')).not.toBeNull();
    });

    // External close (`flow tab close` / another window) while idle on the doc tab.
    act(() => {
      tabManager.adoptGlobal([VIBE_TAB]);
    });

    await waitFor(() => {
      expect(getByTestId('loc').textContent).toContain(`/dock/shell/agentic_process-${PROCESS_ID}`);
    });
  });
});

describe('UnifiedTabStrip active tab', () => {
  it('moves to the tab a navigation lands on, and back', async () => {
    await seedProjectAndTabs([DOC_TAB, VIBE_TAB]);
    const { router } = mountRealStrip(() => null);
    const active = () =>
      [...document.querySelectorAll('[data-active="true"]')].map((chip) => chip.getAttribute('data-terminal-target'));
    await waitFor(() => expect(active()).toEqual([DOC_TAB.pointer]));

    await act(async () => {
      await router.navigate(VIBE_HOST_DOCK.toUrl('/'));
    });
    await waitFor(() => expect(active()).toEqual([VIBE_TAB.pointer]));

    await act(async () => {
      await router.navigate(-1);
    });
    await waitFor(() => expect(active()).toEqual([DOC_TAB.pointer]));
  });
});

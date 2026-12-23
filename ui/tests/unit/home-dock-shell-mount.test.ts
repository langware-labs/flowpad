/**
 * Home (`/`) and dock views (`/dock/:viewType`, `/dock/:viewType/*`) must share
 * one `AgentLayout` → `FlowPage` ancestor in the real route table.
 *
 * When `/` mounts `<FlowPage />` directly under `RootLayout` while `/dock/*`
 * mounts `<AgentLayout />` → `<FlowPage />`, navigating from a dock tab to
 * `/?homePage=open` (e.g. Close-all tabs) changes the element type at
 * `RootLayout`'s `<Outlet />`. React unmounts the entire `AgentLayout → FlowPage
 * → TopNavBar → RuntimeChip` subtree and remounts a fresh one (`open = false`),
 * detaching any open project-list popover mid-click.
 *
 * OBSERVATION POINT — the real route table (`@src/router`): React Router keeps
 * a route's element mounted across a navigation iff that exact route node stays
 * in the common prefix of `matchRoutes(routes, from)` and `matchRoutes(routes, to)`.
 */
import { isValidElement } from 'react';
import { matchRoutes, type RouteObject } from 'react-router';
import { describe, expect, it } from 'vitest';
import AgentLayout from '@src/components/agent-layout/agent-layout';
import FlowPage from '@src/pages/flow-page/flow-page';

// `@src/router` constructs the browser router at import time; hydration data
// for the root loader keeps import-time startup from issuing network calls.
window.history.replaceState(null, '', '/__shell-mount-test__');
(window as unknown as { __staticRouterHydrationData?: unknown }).__staticRouterHydrationData = {
  loaderData: { '0': null },
  actionData: null,
  errors: null,
};
const routes = (await import('@src/router')).router.routes as RouteObject[];

function matchedRoutes(url: string): RouteObject[] {
  return (matchRoutes(routes, url) ?? []).map((m) => m.route);
}

function findElementDepth(chain: RouteObject[], component: unknown): number {
  return chain.findIndex((r) => isValidElement(r.element) && r.element.type === component);
}

// flowpad:capsule tag
// version: 1
// data:
//   tags:
//     breadcrumb.test.home_dock_shell.rules: FAILING? read this tag's rules before splitting
//       / and /dock/* across different layout routes
// flowpad:endcapsule tag
describe('shared FlowPage shell across Home and Dock routes', () => {
  it('keeps AgentLayout and FlowPage on the same ancestor route when navigating from /dock/shell/* to /?homePage=open', () => {
    const fromShell = matchedRoutes('/dock/shell/shell-123');
    const toHome = matchedRoutes('/?homePage=open');

    const shellAgentIdx = findElementDepth(fromShell, AgentLayout);
    const homeAgentIdx = findElementDepth(toHome, AgentLayout);
    const shellFlowIdx = findElementDepth(fromShell, FlowPage);
    const homeFlowIdx = findElementDepth(toHome, FlowPage);

    expect(homeAgentIdx, 'Home (`/`) must mount inside AgentLayout like `/dock/*`').toBeGreaterThan(-1);
    expect(shellAgentIdx).toBe(homeAgentIdx);
    expect(fromShell[shellAgentIdx], 'Home and `/dock/shell/*` must share the same AgentLayout route').toBe(
      toHome[homeAgentIdx],
    );

    expect(homeFlowIdx, 'Home (`/`) must mount FlowPage').toBeGreaterThan(homeAgentIdx);
    expect(shellFlowIdx, '`/dock/shell/*` and `/` must mount FlowPage at the same depth').toBe(homeFlowIdx);
    expect(
      fromShell[shellFlowIdx],
      'Home and `/dock/shell/*` must share one FlowPage layout route so TopNavBar/RuntimeChip never unmount on Close-all',
    ).toBe(toHome[homeFlowIdx]);
  });

  it('keeps the same FlowPage layout route across /, /dock/home, and /dock/project/:id', () => {
    const home = matchedRoutes('/');
    const dockHome = matchedRoutes('/dock/home');
    const dockProject = matchedRoutes('/dock/project/proj-1');

    const homeFlowIdx = findElementDepth(home, FlowPage);
    expect(homeFlowIdx).toBeGreaterThan(-1);
    expect(dockHome[homeFlowIdx]).toBe(home[homeFlowIdx]);
    expect(dockProject[homeFlowIdx]).toBe(home[homeFlowIdx]);
  });

  it('preserves static /dock redirect routes outside the dynamic :viewType match', () => {
    const dockIndex = matchedRoutes('/dock');
    const dockSkills = matchedRoutes('/dock/skills');
    const dockMarkdown = matchedRoutes('/dock/markdown/abc-123');

    expect(dockIndex[dockIndex.length - 1]?.index).toBe(true);
    expect(dockSkills[dockSkills.length - 1]?.path).toBe('skills');
    expect(dockMarkdown[dockMarkdown.length - 1]?.path).toBe('markdown/:id');
  });
});

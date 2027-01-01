/**
 * The apps and agents button: a lone app opens directly; otherwise a list
 * opens each entry with its registered type icon — an app as its own top-level
 * tab, an agent in Vibe (`useAgentLauncher`).
 */
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { TooltipProvider } from '@src/components/ui/tooltip';

const openDock = vi.hoisted(() => vi.fn());
const launch = vi.hoisted(() => vi.fn());
vi.mock('@src/components/agents/use-agent-launcher', () => ({ useAgentLauncher: () => ({ launch, busyId: null }) }));
const dock = vi.hoisted(() => ({ current: null as unknown }));
const agents = vi.hoisted(() => ({ current: [] as unknown[], listed: [] as unknown[] }));
vi.mock('@src/hooks/use-project-agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@src/hooks/use-project-agents')>()),
  useProjectAgents: () => ({ agents: agents.current }),
  useListedAgents: () => agents.listed,
}));
const apps = vi.hoisted(() => ({ current: [] as unknown[] }));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock }, currentDock: dock.current }),
  useNavigationActions: () => ({ openDock }),
}));
const browserUrl = vi.hoisted(() => ({ current: '' }));
const openExternal = vi.hoisted(() => vi.fn());
vi.mock('@src/lib/open-external', () => ({ openExternal }));
vi.mock('@src/hooks/flow-hooks/useAppDisplay', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@src/hooks/flow-hooks/useAppDisplay')>()),
  appBrowserUrl: async () => browserUrl.current,
}));
vi.mock('@src/components/top-nav-bar/use-project-apps', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@src/components/top-nav-bar/use-project-apps')>()),
  useProjectApps: () => apps.current,
}));

import { Agent, TypeId, type Project } from '@sdk';
import { AppButton } from '@src/components/top-nav-bar/AppButton';
import { projectAppDock, type ProjectApp } from '@src/components/top-nav-bar/use-project-apps';
import { DockPointer } from '@src/navigation/DockPointer';

const SHOP = '11111111-1111-4111-8111-111111111111';
const ADMIN = '22222222-2222-4222-8222-222222222222';
const DEP = '33333333-3333-4333-8333-333333333333';
const project = { id: 'p1', name: 'Trips' } as unknown as Project;
const entry = (id: string, name: string, audience = 'app', providerProjectId = 'p1') =>
  ({ app: { id, name, displayName: name, audience, type: 'micro_app', typeId: new TypeId(`micro_app-${id}`) }, providerProjectId }) as unknown as ProjectApp;
const shop = entry(SHOP, 'shop');
const admin = entry(ADMIN, 'back-office', 'admin');
const docs = entry(DEP, 'docs', 'app', 'dep');
const showingApp = (id: string) => DockPointer.forAppEntity(new TypeId(`micro_app-${id}`));
const mount = () =>
  render(
    <TooltipProvider>
      <AppButton project={project} />
    </TooltipProvider>,
  );

beforeEach(() => {
  openDock.mockClear();
  launch.mockClear();
  dock.current = DockPointer.forAutomations();
  apps.current = [];
  agents.current = [];
  agents.listed = [];
});
afterEach(cleanup);

describe('the apps button', () => {
  it('is absent when the project has no apps or agents', () => {
    mount();
    expect(screen.queryByTestId('top-nav-app')).toBeNull();
    expect(screen.queryByTestId('top-nav-apps')).toBeNull();
  });

  it("lists an agent that comes with Flowpad after the project's own, with nothing to edit; a lone app still opens directly", async () => {
    agents.listed = [new Agent({ id: DEP, name: 'icon-builder', shipped: true })];
    apps.current = [shop];
    const { unmount } = mount();
    expect(screen.queryByTestId('top-nav-app')).not.toBeNull();
    unmount();

    agents.current = [new Agent({ id: SHOP, name: 'helper' })];
    mount();
    await userEvent.click(screen.getByTestId('top-nav-apps'));
    const rows = screen.getAllByTestId(/^top-nav-agent-/).map((row) => row.dataset.testid);
    expect(rows).toEqual(['top-nav-agent-helper', 'top-nav-agent-edit-helper', 'top-nav-agent-icon-builder']);
  });

  it('renders a shipped listed agent once when it already belongs to the viewed project', async () => {
    const iconBuilder = new Agent({ id: DEP, name: 'icon-builder', shipped: true });
    agents.current = [iconBuilder];
    agents.listed = [iconBuilder];

    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
    try {
      mount();
      await userEvent.click(screen.getByTestId('top-nav-apps'));
      const rows = screen.getAllByTestId(/^top-nav-agent-/).map((row) => row.dataset.testid);
      expect(rows).toEqual(['top-nav-agent-icon-builder']);
      const dupKeyErrors = consoleError.mock.calls.filter((args) => args.join(' ').includes('same key'));
      expect(dupKeyErrors).toEqual([]);
    } finally {
      consoleError.mockRestore();
    }
  });

  it.each([false, true])('lists agents with or without apps (with apps: %s)', async (withApps) => {
    const agent = new Agent({ id: SHOP, name: 'helper' });
    agents.current = [agent];
    apps.current = withApps ? [shop] : [];
    mount();
    const user = userEvent.setup();
    await user.click(screen.getByTestId('top-nav-apps'));
    const item = screen.getByTestId('top-nav-agent-helper');
    expect(item.querySelector('svg')).not.toBeNull();
    if (withApps) expect(screen.getByTestId('top-nav-app-shop').querySelector('svg')).not.toBeNull();
    await user.click(item);
    expect(launch).toHaveBeenCalledWith(agent, 'p1');
    expect(openDock).not.toHaveBeenCalled();
  });

  it("draws an agent's own avatar and an app's own icon when they have one", async () => {
    agents.current = [new Agent({ id: SHOP, name: 'helper', avatar: '🩺' })];
    shop.app.icon = '🛒';
    apps.current = [shop];
    try {
      mount();
      await userEvent.setup().click(screen.getByTestId('top-nav-apps'));
      expect(screen.getByTestId('top-nav-agent-helper').textContent).toContain('🩺');
      expect(screen.getByTestId('top-nav-app-shop').textContent).toContain('🛒');
    } finally {
      shop.app.icon = null;
    }
  });

  describe('an app set to open in the browser', () => {
    afterEach(() => {
      shop.app.open_in = null;
      browserUrl.current = '';
      openExternal.mockClear();
      openDock.mockClear();
    });

    it('opens its address in the browser, not a tab', async () => {
      shop.app.open_in = 'browser';
      browserUrl.current = 'http://localhost:3300/';
      apps.current = [shop, admin];
      mount();
      const user = userEvent.setup();
      await user.click(screen.getByTestId('top-nav-apps'));
      await user.click(screen.getByTestId('top-nav-app-shop'));
      expect(openExternal).toHaveBeenCalledWith('http://localhost:3300/');
      expect(openDock).not.toHaveBeenCalled();
    });

    it('opens in a tab while nothing serves it yet', async () => {
      shop.app.open_in = 'browser';
      apps.current = [shop, admin];
      mount();
      const user = userEvent.setup();
      await user.click(screen.getByTestId('top-nav-apps'));
      await user.click(screen.getByTestId('top-nav-app-shop'));
      expect(openExternal).not.toHaveBeenCalled();
      expect(openDock).toHaveBeenCalled();
    });
  });

  describe('with one app', () => {
    beforeEach(() => {
      apps.current = [shop];
    });

    it('opens it as its own top-level tab, by URL alone', async () => {
      mount();
      const button = screen.getByTestId('top-nav-app');
      expect(button.getAttribute('aria-label')).toBe('Apps and agents');
      await userEvent.setup().click(button);
      expect(openDock).toHaveBeenCalledTimes(1);
      expect(openDock.mock.calls[0][0].toUrl('/')).toBe(projectAppDock(shop, 'p1').toUrl('/'));
      expect(openDock.mock.calls[0][2]).toEqual({ topLevel: true });
    });

    it('rests while that app is the one on screen', () => {
      dock.current = showingApp(SHOP);
      mount();
      const button = screen.getByTestId('top-nav-app');
      expect(button).toHaveProperty('disabled', true);
      expect(button.getAttribute('aria-label')).toBe('Apps and agents');
    });
  });

  describe('with several apps', () => {
    beforeEach(() => {
      apps.current = [shop, admin, docs];
    });

    it('lists each app with its type, and marks a dependency', async () => {
      mount();
      expect(screen.queryByTestId('top-nav-app')).toBeNull();
      await userEvent.setup().click(screen.getByTestId('top-nav-apps'));
      expect(screen.getByTestId('top-nav-app-shop').textContent).toBe('shopUser');
      expect(screen.getByTestId('top-nav-app-back-office').textContent).toBe('back-officeAdmin');
      expect(screen.getByTestId('top-nav-app-docs').textContent).toBe('docsPackageUser');
      expect(openDock).not.toHaveBeenCalled();
    });

    it('opens the chosen app as its own top-level tab', async () => {
      mount();
      const user = userEvent.setup();
      await user.click(screen.getByTestId('top-nav-apps'));
      await user.click(screen.getByTestId('top-nav-app-back-office'));
      expect(openDock).toHaveBeenCalledTimes(1);
      expect(openDock.mock.calls[0][0].toUrl('/')).toBe(projectAppDock(admin, 'p1').toUrl('/'));
      expect(openDock.mock.calls[0][2]).toEqual({ topLevel: true });
    });

    it('marks the app on screen', async () => {
      dock.current = showingApp(ADMIN);
      mount();
      await userEvent.setup().click(screen.getByTestId('top-nav-apps'));
      const shown = (name: string) =>
        screen.getByTestId(`top-nav-app-${name}`).querySelector('svg.lucide-check')?.getAttribute('aria-hidden');
      expect(shown('back-office')).toBe('false');
      expect(shown('shop')).toBe('true');
    });
  });

  describe('the pencil', () => {
    const editorUrl = (id: string) =>
      DockPointer.forAssetEditorByTypeId('micro_app', new TypeId(`micro_app-${id}`)).toUrl('/');

    it('opens the app editor of its row, not the running app', async () => {
      apps.current = [shop, admin];
      mount();
      const user = userEvent.setup();
      await user.click(screen.getByTestId('top-nav-apps'));
      await user.click(screen.getByTestId('top-nav-app-edit-back-office'));
      expect(openDock).toHaveBeenCalledTimes(1);
      expect(openDock.mock.calls[0][0].toUrl('/')).toBe(editorUrl(ADMIN));
      expect(editorUrl(ADMIN)).toContain('/editor/app/typeid/micro_app-');
      expect(screen.queryByTestId('top-nav-app-shop')).toBeNull(); // the menu closed
    });

    it('sits beside a lone app', async () => {
      apps.current = [shop];
      mount();
      await userEvent.setup().click(screen.getByTestId('top-nav-app-edit-shop'));
      expect(openDock.mock.calls[0][0].toUrl('/')).toBe(editorUrl(SHOP));
    });
  });
});


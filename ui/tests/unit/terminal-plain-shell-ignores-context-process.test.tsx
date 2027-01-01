/**
 * A plain-shell terminal panel must never adopt `dataContext.agenticProcess`.
 *
 * When the user leaves a plain-shell tab for a chat tab, `loadProcess()` writes
 * `CurrentProcessTypeId` to global `dataContext` inside the React Router loader
 * BEFORE React Router commits the new URL to `currentDock`. Every mounted
 * `TerminalPanel` in `TerminalPool` receives that context update while the
 * outgoing plain-shell panel still has `active={true}`.
 *
 * `TerminalPanel` explicitly passes `process={undefined}` for plain-shell tabs
 * (`tab.target_type === 'shell'`). `InteractiveTerminal` must respect that
 * prop instead of falling back to `dataContext.agenticProcess`, otherwise the
 * plain-shell panel mounts a rogue `SimpleChatPane` and `ProcessToolbar`.
 */
import { type PropsWithChildren } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  AgenticProcess,
  connectionManager,
  ContextEntitiesEnum,
  dataContext,
  Shell,
  Tab,
  tabManager,
  TypeId,
} from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { ViewType } from '@src/types/ViewType';

const PROJECT_ID = 'c3f1a2b4-5d6e-4f70-8a91-b2c3d4e5f607';
const PROC_CHAT = '5b0c7d1e-2f3a-4b4c-8d5e-6f7a8b9c0d1e';
const PLAIN_SHELL = '2d3e4f5a-6b7c-4d8e-9f0a-1b2c3d4e5f6a';
const TAB_SHELL = '3c4d5e6f-7a8b-5c9d-8e0f-1a2b3c4d5e6f';
const TAB_CHAT = '4d5e6f7a-8b9c-5d0e-9f1a-2b3c4d5e6f7a';

const dockShell = new DockPointer(ViewType.SHELL, `shell-${PLAIN_SHELL}`);
const dockChat = new DockPointer(ViewType.SHELL, `agentic_process-${PROC_CHAT}`);
let currentDock: DockPointer = dockShell;

vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ currentDock, navigation: { openDock: vi.fn() } }),
  useCurrentDock: () => currentDock,
}));
vi.mock('@src/components/agent-layout/agent-layout', () => ({
  useAgentContext: () => ({ flow: null, project: { id: PROJECT_ID } }),
}));

import TabbedTerminal from '@src/components/terminal/TabbedTerminal';
import { TerminalPool } from '@src/components/terminal/TerminalPool';
import { terminalPool } from '@src/components/terminal/terminal-pool';

const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });

const App = ({ children }: PropsWithChildren) => (
  <QueryClientProvider client={queryClient}>
    {children}
    <TerminalPool />
  </QueryClientProvider>
);

const ShellLayout = () => (
  <div data-testid="shell-layout" style={{ height: 600 }}>
    <TabbedTerminal className="h-full" scope="all" spawnProjectId={PROJECT_ID} />
  </div>
);

function mkTab(tabId: string, dock: DockPointer, targetType: string, targetId: string, lastActive: number): Tab {
  return new Tab({
    id: tabId,
    pointer: dock.toJSON(),
    target_type: targetType,
    target_id: targetId,
    project_id: PROJECT_ID,
    last_active_at: lastActive,
    visible: true,
  } as never);
}

beforeEach(async () => {
  currentDock = dockShell;
  await dataContext.setContextEntityTypeId(ContextEntitiesEnum.CurrentProcessTypeId, null);
  new AgenticProcess({
    id: PROC_CHAT,
    shell_id: null,
    project_id: PROJECT_ID,
    status: 'running',
    visible: true,
    pty_mode: false,
  } as never);
  new Shell({ id: PLAIN_SHELL, project_id: PROJECT_ID } as never);
  tabManager.adoptGlobal([
    mkTab(TAB_SHELL, dockShell, 'shell', PLAIN_SHELL, 5_000),
    mkTab(TAB_CHAT, dockChat, 'agentic_process', PROC_CHAT, 4_000),
  ]);
  vi.spyOn(connectionManager, 'waitForConnected').mockResolvedValue(undefined as never);
  vi.spyOn(AgenticProcess.prototype, 'start').mockResolvedValue(true as never);
  vi.spyOn(Shell.prototype, 'ensureStarted').mockResolvedValue(undefined as never);
});

afterEach(async () => {
  cleanup();
  await dataContext.setContextEntityTypeId(ContextEntitiesEnum.CurrentProcessTypeId, null);
  tabManager.resetForTests();
  terminalPool.resetForTests();
  vi.restoreAllMocks();
});

// flowpad:capsule tag
// version: 1
// data:
//   tags:
//     breadcrumb.test.plain_shell_process.rules: FAILING? read this tag's rules before
//       editing — InteractiveTerminal must only use its explicit process prop, never
//       dataContext.agenticProcess
// flowpad:endcapsule tag
describe('plain-shell InteractiveTerminal in TerminalPool', () => {
  it('never adopts dataContext.agenticProcess or mounts SimpleChatPane when loadProcess updates context before navigation commits', async () => {
    const view = render(
      <App>
        <ShellLayout />
      </App>,
    );
    const settle = async () => {
      await act(async () => {
        await Promise.resolve();
        await Promise.resolve();
      });
    };
    const nextFrame = async () => {
      await act(async () => {
        await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));
      });
    };
    await settle();

    const shellPanel = document.querySelector(`[data-session-id="shell-${PLAIN_SHELL}"]`);
    expect(shellPanel, 'plain-shell panel did not mount').not.toBeNull();
    expect(shellPanel!.getAttribute('data-active')).toBe('true');

    // Exact sequence of navigating from a plain-shell tab back to a chat tab:
    // loadProcess() writes CurrentProcessTypeId to global dataContext BEFORE
    // React Router commits the new URL to currentDock.
    await act(async () => {
      await dataContext.setContextEntityTypeId(
        ContextEntitiesEnum.CurrentProcessTypeId,
        new TypeId(AgenticProcess.type, PROC_CHAT),
      );
    });
    await nextFrame();
    await settle();

    expect(
      shellPanel!.querySelector('[data-testid="simple-chat-overlay"]'),
      'plain-shell panel adopted dataContext.agenticProcess and mounted a rogue SimpleChatPane',
    ).toBeNull();
    expect(
      shellPanel!.querySelector('[data-testid="process-toolbar"]'),
      'plain-shell panel adopted dataContext.agenticProcess and mounted a ProcessToolbar',
    ).toBeNull();

    // Even after React Router commits the navigation to the chat tab, the
    // hidden plain-shell panel in TerminalPool must remain free of chat DOM.
    currentDock = dockChat;
    view.rerender(
      <App>
        <ShellLayout />
      </App>,
    );
    await nextFrame();
    await settle();

    expect(shellPanel!.getAttribute('data-active')).toBe('false');
    expect(shellPanel!.querySelector('[data-testid="simple-chat-overlay"]')).toBeNull();
    expect(shellPanel!.querySelector('[data-testid="process-toolbar"]')).toBeNull();
  });
});

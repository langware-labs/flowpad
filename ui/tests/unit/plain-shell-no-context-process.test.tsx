/**
 * A plain shell panel must NEVER adopt global `dataContext.agenticProcess` or mount
 * `SimpleChatPane` when a route loader updates `CurrentProcessTypeId` before React Router
 * commits the URL transition.
 *
 * When a user navigates from a plain shell tab (`/dock/shell/shell-<S>`) back to a headless
 * agent session (`/dock/vibe/agentic_process-<P>` or `/dock/shell/agentic_process-<P>`),
 * `load-process.ts` sets `dataContext.CurrentProcessTypeId` BEFORE React Router commits the
 * route and parks `shell-<S>`. `TerminalPanel` explicitly passes `process={undefined}` for
 * plain shell tabs, so `InteractiveTerminal` must use `propProcess` only — never falling back
 * to `contextProcess` — or the still-active pooled shell mounts a duplicate
 * `[data-testid="simple-chat-overlay"]` on top of the terminal.
 *
 * OBSERVATION POINT — `[data-testid="simple-chat-overlay"]` inside the real plain shell
 * `TerminalPanel` in `TerminalPool`. `TabbedTerminal`, `TerminalPool`, `TerminalPanel`,
 * `InteractiveTerminal`, `useSessionPane`, and `dataContext` all run for real.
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

beforeEach(() => {
  vi.useFakeTimers();
  currentDock = dockShell;
  new AgenticProcess({
    id: PROC_CHAT,
    shell_id: null,
    project_id: PROJECT_ID,
    status: 'stopped',
    visible: true,
    pty_mode: false,
  } as never);
  new Shell({ id: PLAIN_SHELL, project_id: PROJECT_ID } as never);
  tabManager.adoptGlobal([
    mkTab(TAB_CHAT, dockChat, 'agentic_process', PROC_CHAT, 2_000),
    mkTab(TAB_SHELL, dockShell, 'shell', PLAIN_SHELL, 3_000),
  ]);
  vi.spyOn(connectionManager, 'waitForConnected').mockResolvedValue(undefined as never);
  vi.spyOn(Shell.prototype, 'ensureStarted').mockResolvedValue(undefined as never);
});

afterEach(async () => {
  await dataContext.setContextEntityTypeId(ContextEntitiesEnum.CurrentProcessTypeId, null);
  cleanup();
  vi.runOnlyPendingTimers();
  vi.useRealTimers();
  tabManager.resetForTests();
  terminalPool.resetForTests();
  vi.restoreAllMocks();
});

// flowpad:capsule tag
// version: 1
// data:
//   tags:
//     breadcrumb.test.plain_shell_process.rules: FAILING? read this tag's rules before
//       editing
// flowpad:endcapsule tag
describe('Plain shell panel does not adopt global contextProcess', () => {
  it('never mounts simple-chat-overlay in an active plain shell when CurrentProcessTypeId switches to a headless agent', async () => {
    const { container } = render(
      <App>
        <div data-testid="shell-layout" style={{ height: 600 }}>
          <TabbedTerminal className="h-full" scope="all" spawnProjectId={PROJECT_ID} />
        </div>
      </App>,
    );

    await act(async () => {
      await Promise.resolve();
      vi.advanceTimersByTime(50);
    });

    const shellPanel = container.querySelector(`[data-session-id="shell-${PLAIN_SHELL}"]`);
    expect(shellPanel, 'plain shell panel should be mounted').not.toBeNull();
    expect(shellPanel!.getAttribute('data-active')).toBe('true');
    expect(shellPanel!.querySelector('[data-testid="simple-chat-overlay"]')).toBeNull();

    // Exact pre-commit loader write from load-process.ts when navigating back from a plain
    // shell tab to a headless agent session: dataContext updates BEFORE React Router commits
    // the new route and hides/parks the plain shell panel.
    await act(async () => {
      await dataContext.setContextEntityTypeId(
        ContextEntitiesEnum.CurrentProcessTypeId,
        new TypeId(AgenticProcess.type, PROC_CHAT),
      );
    });
    // Flush the requestAnimationFrame scheduled by useSessionPane's effect after re-render.
    act(() => {
      vi.advanceTimersByTime(50);
    });

    expect(
      shellPanel!.querySelector('[data-testid="simple-chat-overlay"]'),
      'plain shell panel adopted contextProcess and mounted SimpleChatPane',
    ).toBeNull();
  });
});

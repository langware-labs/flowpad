/**
 * The session pane as a layout part, in layouts nobody ships: a seeded random
 * walk moves three sessions between a plain tab, a workspace with the chat, a
 * workspace with the session's TERMINAL as its pane (alone, and beside a second
 * session's terminal) and a layout with no terminal — and after every move the
 * rules of the terminal pool and of the transport still hold. The pool, the
 * slots, the panels and the transport caller are real; only the URL is driven.
 */
import { type PropsWithChildren } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { AgenticProcess, connectionManager, Shell, Tab, tabManager } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { seededRandom } from '../utils/seeded-random';

const PROJECT_ID = 'c3f1a2b4-5d6e-4f70-8a91-b2c3d4e5f607';
const id = (kind: string, n: number) => `${kind}${n}000000-0000-4000-8000-000000000000`;
const SESSIONS = [1, 2, 3].map((n) => {
  const proc = id('a', n);
  // The terminal mode, stated by the address: the sessions are on a PTY, so no layout asks for a switch.
  const dock = DockPointer.fromUrl(`/dock/shell/agentic_process-${proc}?viewMode=advanced`);
  return { proc, shell: id('b', n), tab: id('c', n), dock, key: dock.tabHash as string };
});
const editorDock = DockPointer.fromUrl(
  `/dock/project/${PROJECT_ID}/editor/markdown/typeid/markdown-f745759c-9113-4057-a82f-883e472e2933`,
);
let currentDock: DockPointer = SESSIONS[0].dock;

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
import { WorkspaceSessionPane } from '@src/pages/flow-page/workspace-session-pane';
import { SessionTransportSync } from '@src/pages/flow-page/session-transport-sync';

type Session = (typeof SESSIONS)[number];
const LAYOUTS = ['tab', 'workspace-chat', 'workspace-terminal', 'workspace-two-terminals', 'editor'] as const;
type Layout = (typeof LAYOUTS)[number];

const Workspace = ({ panes }: { panes: Array<{ session: Session; pane: 'chat' | 'terminal' }> }) => (
  <div data-testid="workspace">
    {panes.map(({ session, pane }) => (
      <div key={session.key} data-pane-of={session.key} style={{ position: 'relative', height: 300 }}>
        <WorkspaceSessionPane pane={pane} tabKey={session.key} chat={<p>chat</p>} />
      </div>
    ))}
    <div>display</div>
  </div>
);

/** Each layout mounts fresh (its own type, or its own key), so React unmounts the previous one whole. */
function layoutFor(layout: Layout, on: Session, other: Session) {
  if (layout === 'tab')
    return (
      <div data-pane-of={on.key} style={{ height: 300 }}>
        <TabbedTerminal className="h-full" scope="all" />
      </div>
    );
  if (layout === 'editor') return <div data-testid="editor">editor</div>;
  if (layout === 'workspace-chat') return <Workspace key="chat" panes={[{ session: on, pane: 'chat' }]} />;
  const panes = [{ session: on, pane: 'terminal' as const }];
  if (layout === 'workspace-two-terminals') panes.push({ session: other, pane: 'terminal' as const });
  return <Workspace key={layout} panes={panes} />;
}

const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
const App = ({ children }: PropsWithChildren) => (
  <QueryClientProvider client={queryClient}>
    {children}
    <TerminalPool />
    <SessionTransportSync />
  </QueryClientProvider>
);

beforeEach(() => {
  for (const s of SESSIONS) {
    new AgenticProcess({
      id: s.proc,
      shell_id: s.shell,
      project_id: PROJECT_ID,
      status: 'running',
      visible: true,
      pty_mode: true,
    } as never);
    new Shell({ id: s.shell, project_id: PROJECT_ID } as never);
  }
  tabManager.adoptGlobal(
    SESSIONS.map(
      (s, i) =>
        new Tab({
          id: s.tab,
          pointer: s.dock.toJSON(),
          target_type: 'agentic_process',
          target_id: s.proc,
          project_id: PROJECT_ID,
          last_active_at: 5_000 + i,
          visible: true,
        } as never),
    ),
  );
  vi.spyOn(connectionManager, 'waitForConnected').mockResolvedValue(undefined as never);
});

afterEach(() => {
  cleanup();
  tabManager.resetForTests();
  terminalPool.resetForTests();
  vi.restoreAllMocks();
});

const settle = () =>
  act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });

it.each([7, 11, 23])('holds the pool and transport rules over random layouts (seed %i)', async (seed) => {
  const opened: string[] = [];
  vi.spyOn(AgenticProcess.prototype, 'start').mockImplementation(function (this: AgenticProcess) {
    opened.push(this.id);
    return Promise.resolve(true);
  });
  const switched = vi.spyOn(AgenticProcess.prototype, 'switchMode').mockResolvedValue(undefined);
  const random = seededRandom(seed);
  const pick = <T,>(items: readonly T[]): T => items[Math.floor(random() * items.length)];

  const view = render(<App>{layoutFor('tab', SESSIONS[0], SESSIONS[1])}</App>);
  await settle();
  const panelOf = (s: Session) => view.container.querySelector(`[data-session-id="agentic_process-${s.proc}"]`);
  const firstNode = new Map<string, Element>();

  for (let step = 0; step < 40; step++) {
    const layout = pick(LAYOUTS);
    const on = pick(SESSIONS);
    const other = pick(SESSIONS.filter((s) => s !== on));
    // A workspace and a tab sit on their session's own address; the editor on its own.
    currentDock = layout === 'editor' ? editorDock : on.dock;
    view.rerender(<App>{layoutFor(layout, on, other)}</App>);
    await settle();
    const at = (what: string) => `step ${step} (${layout}, session ${SESSIONS.indexOf(on) + 1}): ${what}`;

    // 1) One runtime per session: the panel is never rebuilt, and opened once.
    for (const s of SESSIONS) {
      const panel = panelOf(s);
      if (!panel) continue;
      if (!firstNode.has(s.key)) firstNode.set(s.key, panel);
      expect(panel, at('a layout rebuilt a terminal')).toBe(firstNode.get(s.key));
      expect(opened.filter((p) => p === s.proc).length, at('a terminal was opened twice')).toBeLessThanOrEqual(1);
    }

    // 2) At most one active panel, and it is the one the address names.
    const active = [...view.container.querySelectorAll('[data-active="true"]')];
    expect(active.length, at('two active panels')).toBeLessThanOrEqual(1);
    const showsTerminal = layout !== 'editor' && layout !== 'workspace-chat';
    if (showsTerminal) expect(active[0], at('the shown session is not the active panel')).toBe(panelOf(on));
    else expect(active, at('a panel is active with no terminal on screen')).toEqual([]);

    // 3) Each panel exists once, and a shown one sits in the slot that shows it.
    for (const s of SESSIONS) {
      const containers = view.container.ownerDocument.querySelectorAll(`[data-terminal-key="${s.key}"]`);
      expect(containers.length, at('a panel is in two places')).toBeLessThanOrEqual(1);
    }
    for (const pane of view.container.querySelectorAll('[data-pane-of]')) {
      const key = pane.getAttribute('data-pane-of') as string;
      if (!pane.querySelector('[data-testid="terminal-slot"]')) continue;
      const container = view.container.ownerDocument.querySelector(`[data-terminal-key="${key}"]`);
      expect(pane.contains(container), at('a terminal is not in the pane that shows it')).toBe(true);
    }

    // 4) Moving between layouts never asks for a transport switch.
    expect(switched, at('a layout change switched the transport')).not.toHaveBeenCalled();
  }
  expect(firstNode.size, 'the walk never showed all three terminals').toBe(3);
});

/**
 * The session pane as a layout part, in layouts nobody ships: a seeded random
 * walk moves three sessions between a plain tab, their workspace on its own
 * address, on a document tab and beside a terminal tab of its display, and a
 * layout with no terminal — and after every move the rules of the terminal pool
 * still hold. A workspace pane shows what its session runs as: two sessions are
 * on a PTY (the pane is their pooled terminal), one is a chat.
 *
 * The pool, the slots, the panels, the layout resolution and the transport
 * caller are real; only the URL is driven.
 */
import { useMemo, type PropsWithChildren } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { AgenticProcess, connectionManager, Shell, Tab, tabManager, tabKey, TypeId, WorkerMode } from '@sdk';
import { askTransport, resetTransportState } from '@sdk/process/transport/transport-controller';
import { DockPointer } from '@src/navigation/DockPointer';
import { seededRandom } from '../utils/seeded-random';

const PROJECT_ID = 'c3f1a2b4-5d6e-4f70-8a91-b2c3d4e5f607';
const DOC = `/dock/project/${PROJECT_ID}/editor/markdown/typeid/markdown-f745759c-9113-4057-a82f-883e472e2933`;
const id = (kind: string, n: number) => `${kind}${n}000000-0000-4000-8000-000000000000`;
const SESSIONS = [1, 2, 3].map((n) => {
  const proc = id('a', n);
  const host = `agentic_process-${proc}`;
  const onPty = n !== 3;
  // Its own tab states the mode its transport already is, so no tab asks for a switch.
  const tabDock = DockPointer.fromUrl(`/dock/shell/${host}?viewMode=${onPty ? 'advanced' : 'standard'}`);
  const hostDock = DockPointer.fromUrl(`/dock/vibe/${host}`);
  const childShell = id('d', n);
  const shellDock = DockPointer.fromUrl(`/dock/shell/shell-${childShell}?host=${host}&viewMode=vibe`);
  return {
    proc,
    onPty,
    shell: id('b', n),
    tab: id('c', n),
    tabDock,
    hostDock,
    docDock: DockPointer.fromUrl(`${DOC}?host=${host}&viewMode=vibe`),
    key: hostDock.tabHash as string,
    childShell,
    childTab: id('e', n),
    shellDock,
    childKey: shellDock.tabHash as string,
  };
});
const PTY_SESSIONS = SESSIONS.filter((s) => s.onPty);
const editorDock = DockPointer.fromUrl(DOC);
let currentDock: DockPointer = SESSIONS[0].tabDock;

vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ currentDock, navigation: { openDock: vi.fn() } }),
  useCurrentDock: () => currentDock,
}));
vi.mock('@src/components/agent-layout/agent-layout', () => ({
  useAgentContext: () => ({ flow: null, project: { id: PROJECT_ID } }),
}));
// The session's bar over a workspace pane is not what moves terminals; it has its own suite.
vi.mock('@src/components/terminal/interactive-terminal/ProcessToolbar', () => ({
  ProcessToolbar: () => null,
}));

import TabbedTerminal from '@src/components/terminal/TabbedTerminal';
import { terminalPool } from '@src/components/terminal/terminal-pool';
import { useEntity } from '@src/hooks/entity-hooks';
import { PooledTerminals } from '@src/pages/flow-page/pooled-terminals';
import { WorkspaceSessionPane } from '@src/pages/flow-page/workspace-session-pane';
import { SessionTransportSync } from '@src/pages/flow-page/session-transport-sync';

type Session = (typeof SESSIONS)[number];
const LAYOUTS = ['tab', 'workspace', 'workspace-doc', 'workspace-shell', 'editor'] as const;
type Layout = (typeof LAYOUTS)[number];
const WORKSPACES: readonly Layout[] = ['workspace', 'workspace-doc', 'workspace-shell'];

const SessionPane = ({ session }: { session: Session }) => {
  const typeId = useMemo(() => new TypeId(AgenticProcess.type, session.proc), [session.proc]);
  const { data: process } = useEntity<AgenticProcess>(typeId);
  return (
    <div data-pane-of={session.key} style={{ position: 'relative', height: 300 }}>
      <WorkspaceSessionPane
        process={process}
        tabKey={session.key}
        chat={<p data-testid="chat">chat</p>}
        onNewBuild={() => {}}
        newBuildPending={false}
      />
    </div>
  );
};

/** The session's own workspace: its address, or a terminal tab of its display (one component, as shipped). */
const HostWorkspace = ({ session, shellChild }: { session: Session; shellChild: boolean }) => (
  <div data-testid="workspace">
    <SessionPane session={session} />
    {shellChild ? (
      <div data-pane-of={session.childKey} style={{ height: 300 }}>
        <TabbedTerminal className="h-full" scope="all" />
      </div>
    ) : (
      <div>display</div>
    )}
  </div>
);
/** A document tab of the workspace: another layout component, so the pane is unmounted and mounted again. */
const DocWorkspace = ({ session }: { session: Session }) => (
  <div data-testid="doc-workspace">
    <SessionPane session={session} />
    <div>document</div>
  </div>
);

function layoutFor(layout: Layout, on: Session) {
  if (layout === 'tab')
    return (
      <div data-pane-of={on.key} style={{ height: 300 }}>
        <TabbedTerminal className="h-full" scope="all" />
      </div>
    );
  if (layout === 'editor') return <div data-testid="editor">editor</div>;
  if (layout === 'workspace-doc') return <DocWorkspace key={on.key} session={on} />;
  return <HostWorkspace key={on.key} session={on} shellChild={layout === 'workspace-shell'} />;
}
const dockFor = (layout: Layout, on: Session): DockPointer =>
  ({
    tab: on.tabDock,
    workspace: on.hostDock,
    'workspace-doc': on.docDock,
    'workspace-shell': on.shellDock,
    editor: editorDock,
  })[layout];

const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
const App = ({ children }: PropsWithChildren) => (
  <QueryClientProvider client={queryClient}>
    {children}
    <PooledTerminals />
    <SessionTransportSync />
  </QueryClientProvider>
);

const tabRow = (fields: Record<string, unknown>) => new Tab({ project_id: PROJECT_ID, visible: true, ...fields } as never);

beforeEach(() => {
  const rows: Tab[] = [];
  SESSIONS.forEach((s, i) => {
    new AgenticProcess({
      id: s.proc,
      shell_id: s.onPty ? s.shell : undefined,
      project_id: PROJECT_ID,
      status: s.onPty ? 'running' : 'idle',
      visible: s.onPty,
      pty_mode: s.onPty,
    } as never);
    new Shell({ id: s.shell, project_id: PROJECT_ID } as never);
    new Shell({ id: s.childShell, project_id: PROJECT_ID } as never);
    // The first session's row is stored as a Vibe HOST tab: one identity with its shell tab.
    const pointer = (i === 0 ? s.hostDock : s.tabDock).toJSON();
    rows.push(
      tabRow({ id: s.tab, pointer, target_type: 'agentic_process', target_id: s.proc, last_active_at: 5_000 + i }),
      tabRow({
        id: s.childTab,
        pointer: s.shellDock.toJSON(),
        target_type: 'shell',
        target_id: s.childShell,
        parent_tab_id: s.tab,
        last_active_at: 4_000 + i,
      }),
    );
  });
  tabManager.adoptGlobal(rows);
  vi.spyOn(connectionManager, 'waitForConnected').mockResolvedValue(undefined as never);
  vi.spyOn(Shell.prototype, 'ensureStarted').mockResolvedValue(undefined as never);
  vi.spyOn(AgenticProcess.prototype, 'loadHistory').mockResolvedValue(undefined as never);
});

afterEach(() => {
  cleanup();
  tabManager.resetForTests();
  terminalPool.resetForTests();
  resetTransportState();
  vi.restoreAllMocks();
});

const settle = () =>
  act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });

it('a Vibe host tab and its shell tab are one pool key', () => {
  for (const s of SESSIONS) {
    const row = tabManager.findByDockKey(s.key) as Tab;
    expect(row.id).toBe(s.tab);
    expect(tabKey(row)).toBe(s.key);
    expect(s.tabDock.tabHash).toBe(s.key);
    expect(s.childKey).not.toBe(s.key);
  }
});

it('a pick for the terminal holds the chat until it lands, and a refused one never starts a terminal', async () => {
  const chat = SESSIONS[2];
  const start = vi.spyOn(AgenticProcess.prototype, 'start').mockResolvedValue(true);
  let refuse: () => void = () => {};
  // As the entity does: the asked transport is on the session before the server answers.
  vi.spyOn(AgenticProcess.prototype, 'switchMode').mockImplementation(function (this: AgenticProcess) {
    this.pty_mode = true;
    return new Promise<void>((_resolve, reject) => {
      refuse = () => {
        this.pty_mode = false;
        reject(new Error('409: a turn is in flight'));
      };
    });
  });
  vi.spyOn(console, 'error').mockImplementation(() => {});
  currentDock = chat.hostDock;
  const view = render(<App>{layoutFor('workspace', chat)}</App>);
  await settle();
  const shows = () => ({
    chat: !!view.queryByTestId('chat'),
    terminal: !!view.queryByTestId('workspace-terminal-pane'),
  });

  act(() => askTransport(chat.proc, WorkerMode.Interactive));
  await settle();
  expect(shows(), 'while the switch is in flight').toEqual({ chat: true, terminal: false });

  await act(async () => {
    refuse();
    await Promise.resolve();
  });
  await settle();
  expect(shows(), 'once it was refused').toEqual({ chat: true, terminal: false });
  expect(start).not.toHaveBeenCalled();
});

it.each([7, 11, 23])('holds the pool rules over random layouts (seed %i)', async (seed) => {
  const opened: string[] = [];
  vi.spyOn(AgenticProcess.prototype, 'start').mockImplementation(function (this: AgenticProcess) {
    opened.push(this.id);
    return Promise.resolve(true);
  });
  const switched = vi.spyOn(AgenticProcess.prototype, 'switchMode').mockResolvedValue(undefined);
  const random = seededRandom(seed);
  const pick = <T,>(items: readonly T[]): T => items[Math.floor(random() * items.length)];

  const view = render(<App>{layoutFor('tab', SESSIONS[0])}</App>);
  await settle();
  const doc = view.container.ownerDocument;
  // Every time a pool container is put somewhere: a move re-lays-out the panel inside it.
  const moves: string[] = [];
  const observer = new MutationObserver((records) => {
    for (const node of records.flatMap((record) => [...record.addedNodes])) {
      const key = node instanceof HTMLElement ? node.dataset.terminalKey : undefined;
      if (key !== undefined) moves.push(key);
    }
  });
  observer.observe(doc.body, { childList: true, subtree: true });
  const panel = (key: string) =>
    doc.querySelector<HTMLElement>(`[data-terminal-key="${key}"] [data-testid="terminal-panel"]`);
  const firstNode = new Map<string, Element>();
  let before: { layout: Layout; on: Session } = { layout: 'tab', on: SESSIONS[0] };

  for (let step = 0; step < 60; step++) {
    const on = pick(SESSIONS);
    // A chat session has no terminal tab of its own in this walk.
    const layout = pick(on.onPty ? LAYOUTS : LAYOUTS.filter((l) => l !== 'tab'));
    currentDock = dockFor(layout, on);
    const movesBefore = moves.length;
    view.rerender(<App>{layoutFor(layout, on)}</App>);
    await settle();
    const at = (what: string) => `step ${step} (${layout}, session ${SESSIONS.indexOf(on) + 1}): ${what}`;
    const inWorkspace = WORKSPACES.includes(layout);

    // 1) One runtime per session: a panel is never rebuilt, and its session opened once.
    for (const s of SESSIONS) {
      for (const key of [s.key, s.childKey]) {
        const node = panel(key);
        if (!node) continue;
        if (!firstNode.has(key)) firstNode.set(key, node);
        expect(node, at('a layout rebuilt a terminal')).toBe(firstNode.get(key));
      }
      expect(opened.filter((p) => p === s.proc).length, at('a terminal was opened twice')).toBeLessThanOrEqual(1);
    }
    expect(opened, at('a chat session was started as a terminal')).not.toContain(SESSIONS[2].proc);

    // 2) Exactly the panels the address accounts for are active: the tab it names, and the
    //    terminal of the workspace on screen — on its own address and on every child's.
    const expected = new Set<string>();
    if (layout === 'tab') expected.add(on.key);
    if (inWorkspace && on.onPty) expected.add(on.key);
    if (layout === 'workspace-shell') expected.add(on.childKey);
    const active = [...doc.querySelectorAll('[data-active="true"]')];
    expect(new Set(active), at('the active panels are not the ones on screen')).toEqual(
      new Set([...expected].map((key) => panel(key))),
    );

    // 3) Each panel exists once, a shown one sits in the pane that shows it, and a workspace
    //    pane holds its own panel only — never the stack with every other panel in it.
    for (const s of SESSIONS) {
      for (const key of [s.key, s.childKey]) {
        expect(doc.querySelectorAll(`[data-terminal-key="${key}"]`).length, at('a panel is in two places')).toBeLessThanOrEqual(1);
      }
    }
    for (const pane of doc.querySelectorAll('[data-pane-of]')) {
      if (!pane.querySelector('[data-testid="terminal-slot"]')) continue;
      const container = doc.querySelector(`[data-terminal-key="${pane.getAttribute('data-pane-of')}"]`);
      expect(pane.contains(container), at('a terminal is not in the pane that shows it')).toBe(true);
    }
    const pane = doc.querySelector('[data-testid="workspace-terminal-pane"]');
    expect(!!pane, at('the workspace pane does not show what the session runs as')).toBe(inWorkspace && on.onPty);
    expect(!!doc.querySelector('[data-testid="chat"]'), at('the chat is not where a chat session is')).toBe(
      inWorkspace && !on.onPty,
    );
    if (pane) {
      expect(pane.querySelector('[data-testid="terminal-pool-stack"]'), at('the stack entered a pane')).toBeNull();
      expect(pane.querySelectorAll('[data-terminal-key]').length, at('a pane holds another panel')).toBe(1);
      expect(panel(on.key)?.dataset.bare, at('a hosted terminal is not bare')).toBe('true');
    }
    if (layout === 'tab') expect(panel(on.key)?.dataset.bare, at('a tab terminal is bare')).toBeUndefined();

    // 4) Inside one workspace, a move between its own address and a terminal tab moves
    //    nothing of the session's: the pane stays where it is.
    const sameWorkspace =
      before.on === on &&
      [before.layout, layout].every((l) => l === 'workspace' || l === 'workspace-shell');
    if (sameWorkspace) {
      expect(moves.slice(movesBefore), at('a child-tab switch moved the session terminal')).not.toContain(on.key);
    }

    before = { layout, on };
  }
  observer.disconnect();
  // A tab states the transport its session is on and a workspace states none: no layout
  // change starts or ends a worker.
  expect(switched, 'a layout change switched a transport').not.toHaveBeenCalled();
  expect(moves.length, 'the walk never moved a terminal between layouts').toBeGreaterThan(0);
  expect([...firstNode.keys()].filter((key) => PTY_SESSIONS.some((s) => s.key === key)).length).toBe(2);
});

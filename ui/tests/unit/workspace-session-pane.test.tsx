/**
 * A workspace's session pane follows the transport its session is CONFIRMED on.
 *
 * `switchMode` writes the asked transport on the session before the server
 * answers. A pane that followed the entity alone would, in that window, mount a
 * terminal for a PTY the server may refuse to start (and the terminal's own start
 * would then open one beside the chat worker), or draw a chat over a PTY the
 * server may refuse to end. The real transport controller runs; the session is
 * a stand-in that stages and rolls back `pty_mode` the way the entity does.
 */
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { WorkerMode } from '@sdk/process/agentic-types';
import { observeTransport, resetTransportState } from '@sdk/process/transport/transport-controller';
import { workspacePane } from '@src/navigation/session-pane';

vi.mock('@src/components/terminal/TerminalSlot', () => ({
  TerminalSlot: ({ tabKey, adopt }: { tabKey: string; adopt?: boolean }) => (
    <div data-testid="terminal-slot" data-key={tabKey} data-adopt={String(!!adopt)} />
  ),
}));
// The session's bar over the pane has its own suite (process-toolbar-cli-options); the session here is a stand-in.
vi.mock('@src/components/terminal/interactive-terminal/ProcessToolbar', () => ({
  ProcessToolbar: () => <div data-testid="process-toolbar" />,
}));

import { WorkspaceSessionPane } from '@src/pages/flow-page/workspace-session-pane';

const PTY = WorkerMode.Interactive;
const CHAT = WorkerMode.CLI;
/** The bar's New — not under test here. */
const NEW_BUILD = { onNewBuild: () => {}, newBuildPending: false };

afterEach(() => {
  cleanup();
  resetTransportState();
});

/** A session on `from`, asked for the other transport; the server answers when told. */
function switching(from: WorkerMode) {
  const process = { id: 'p-1', pty_mode: from === PTY };
  let settle: { resolve: () => void; reject: (error: Error) => void } | null = null;
  const host = {
    switchMode: (mode: WorkerMode) => {
      const before = process.pty_mode;
      process.pty_mode = mode === PTY;
      return new Promise<void>((resolve, reject) => {
        settle = {
          resolve,
          reject: (error) => {
            process.pty_mode = before;
            reject(error);
          },
        };
      });
    },
    loadHistory: () => Promise.resolve(),
    onFailure: () => {},
  };
  const to = from === PTY ? CHAT : PTY;
  const view = render(
    <WorkspaceSessionPane process={process as never} tabKey="session" chat={<p>chat</p>} {...NEW_BUILD} />,
  );
  const see = (mode: WorkerMode, key: string) =>
    act(() => observeTransport(process.id, { mode, key, actual: from, working: false, held: false }, host));
  const answer = (outcome: 'lands' | 'refused') =>
    act(async () => {
      if (outcome === 'lands') settle?.resolve();
      else settle?.reject(new Error('409'));
      await Promise.resolve();
      await Promise.resolve();
    });
  const shows = () => (screen.queryByTestId('terminal-slot') ? 'terminal' : 'chat');
  see(from, 'opened');
  return { view, to, ask: () => see(to, 'asked'), answer, shows };
}

describe('WorkspaceSessionPane', () => {
  it('holds the pane it is leaving until the server answers, then follows', async () => {
    for (const [from, pane, next] of [
      [PTY, 'terminal', 'chat'],
      [CHAT, 'chat', 'terminal'],
    ] as const) {
      const { view, ask, answer, shows } = switching(from);
      expect(shows(), 'before the ask').toBe(pane);
      ask();
      expect(shows(), 'while the switch is in flight').toBe(pane);
      await answer('lands');
      expect(shows(), 'once it landed').toBe(next);
      view.unmount();
      resetTransportState();
    }
  });

  it('stays where it was when the server refuses', async () => {
    for (const [from, pane] of [
      [PTY, 'terminal'],
      [CHAT, 'chat'],
    ] as const) {
      const { view, ask, answer, shows } = switching(from);
      ask();
      await answer('refused');
      expect(shows()).toBe(pane);
      view.unmount();
      resetTransportState();
    }
  });

  it('shows its terminal through an adopt slot, on the session’s own key', () => {
    render(
      <WorkspaceSessionPane process={{ id: 'p-2', pty_mode: true } as never} tabKey="session" chat={null} {...NEW_BUILD} />,
    );
    expect(screen.getByTestId('terminal-slot').dataset).toMatchObject({ key: 'session', adopt: 'true' });
  });

  it('is the chat for a chat session and for one not loaded yet — mounting a terminal starts one', () => {
    expect(workspacePane({ onPty: false, switchingTo: null })).toBe('chat');
    expect(workspacePane({ onPty: true, switchingTo: null })).toBe('terminal');
    for (const process of [null, { id: 'p-3', pty_mode: false }]) {
      const view = render(
    <WorkspaceSessionPane process={process as never} tabKey="session" chat={<p>chat</p>} {...NEW_BUILD} />,
  );
      expect(screen.queryByTestId('terminal-slot')).toBeNull();
      view.unmount();
    }
  });
});

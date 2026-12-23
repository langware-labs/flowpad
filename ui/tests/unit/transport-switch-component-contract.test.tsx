import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

/**
 * COMPONENT-level half of the transport-switch contract (FLOWPAD-2105).
 *
 * The sibling `transport-switch-gate-contract.test.ts` pins the pure predicate.
 * This file pins the two things the user actually touches, driven with the
 * SAME server-shaped busy state the backend would be carrying:
 *
 *   • the session's switch — `SessionRunsAsSwitch` (Chat | Terminal, on the tab
 *     and in Vibe) beside the `SessionSurfaceSwitch` (Vibe) —
 *     which control greys, and whether a click on it switches (through the REAL
 *     `surfaceTransportGate`);
 *   • `useProcessSurface` — which lifecycle call, if any, actually goes out.
 *
 * and asserts both behave the way the ROUTE behaves. There is one route now —
 * `switch-mode`, which 409s mid-turn, so every direction is refused mid-turn.
 * It used to be two, and →terminal's (`open`) had no guard, so a mid-turn click
 * went out and lost the live turn (FLOWPAD-2130).
 *
 * The rows come from `test_fixtures/status_sets.json`, the same file the Python
 * contract test loads, so "what the server does" is not restated here — it is
 * read from the shared table and asserted against on both sides.
 */

interface TransportSwitchCase {
  label: string;
  status: string;
  busy: boolean;
  pty_mode: boolean;
  session_id: string | null;
  view_mode: string;
  needs_switch: boolean;
  blocked: boolean;
  backend_route: string | null;
  backend_refuses: boolean;
}

const FIXTURE_PATH = resolve(__dirname, '../../../test_fixtures/status_sets.json');
const CASES: TransportSwitchCase[] = JSON.parse(readFileSync(FIXTURE_PATH, 'utf-8')).transport_switch_cases;

// ─── The one piece of state both components read ─────────────────────────────
// `busy` is the backend's own `is_turn_busy` answer serialized onto the entity;
// the client never recomputes it. Feeding the fixture row straight in is what
// makes this "the same busy state as the server".
const live = vi.hoisted(() => ({
  proc: null as unknown,
  mode: 'standard' as string,
  ptyMode: false as boolean,
}));

const switchMode = vi.hoisted(() => vi.fn<(mode: string) => Promise<void>>().mockResolvedValue(undefined));
const openDock = vi.hoisted(() => vi.fn());
/** The navigation the switch reaches: `exitVibe` is the REAL decision (which tab a session leaves to). */
const nav = vi.hoisted(() => ({
  openDock,
  switchSessionSurface: openDock,
  enterVibe: (target: { processId: string }) => Promise.resolve(openDock(target.processId, 'vibe')),
  exitVibe: vi.fn<(processId: string) => void>(),
}));

vi.mock('@src/hooks/entity-hooks', () => ({ useEntity: () => ({ data: live.proc }) }));
vi.mock('@src/hooks/use-preference', () => ({
  usePreferenceResolved: () => true,
  usePreference: () => [live.mode, () => {}],
}));
vi.mock('@src/notifications/notify', () => ({ notify: { error: vi.fn() } }));

const dock = vi.hoisted(() => ({
  get viewMode() {
    return live.mode;
  },
  get viewType() {
    return live.mode === 'vibe' ? 'vibe' : 'shell';
  },
  pointer: 'agentic_process-p-1',
  withViewMode(next: string) {
    return { pointer: 'agentic_process-x', viewMode: next };
  },
}));
vi.mock('@src/navigation', () => ({
  useDockNavigation: () => ({ currentDock: dock, navigation: nav }),
}));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useCurrentDock: () => dock,
  useDockNavigation: () => ({ currentDock: dock, navigation: nav }),
}));
// In Vibe the workspace is built around this session.
vi.mock('@src/pages/flow-page/use-vibe-workspace-session', () => ({
  useVibeWorkspaceSession: () =>
    live.mode === 'vibe' ? { processId: 'p-1', processTab: null, processDock: null, onProcessUrl: true } : null,
}));

import { newSessionViewMode, surfaceForViewMode, ViewMode } from '@src/contexts/view-mode-context';
import { SessionSurfaceSwitch } from '@src/components/terminal/interactive-terminal/SessionSurfaceSwitch';
import { SessionRunsAsSwitch } from '@src/components/terminal/interactive-terminal/SessionRunsAsSwitch';
import { TooltipProvider } from '@src/components/ui/tooltip';

/** A session's own tab: Chat | Terminal in the ribbon, Vibe in the header (the app supplies the tooltip provider). */
const renderOnTab = () =>
  render(
    <TooltipProvider>
      <SessionRunsAsSwitch process={live.proc as never} />
      <SessionSurfaceSwitch process={live.proc as never} />
    </TooltipProvider>,
  );
import { AgenticProcess, instancePreferences, PrefKey } from '@sdk';
import { NavigationActions } from '@src/navigation/NavigationActions';

vi.spyOn(AgenticProcess, 'getByIdFromCache').mockImplementation(() => live.proc as never);
nav.exitVibe.mockImplementation((processId) =>
  NavigationActions.prototype.exitVibe.call({ switchSessionSurface: openDock } as never, processId),
);
import {
  resetSurfaceReconcileState,
  useProcessSurface,
} from '@src/components/terminal/interactive-terminal/use-process-surface';

const VIEW_MODES: Record<string, ViewMode> = {
  vibe: ViewMode.Vibe,
  standard: ViewMode.Standard,
  advanced: ViewMode.Advanced,
  dev: ViewMode.Dev,
};

/** The entity as the wire delivers it for this row. */
function processFor(c: TransportSwitchCase) {
  return {
    id: 'p-1',
    typeId: { type: 'agentic_process', id: 'p-1' },
    get isHeadless() {
      return live.ptyMode === false;
    },
    status: c.status,
    busy: c.busy,
    pty_mode: c.pty_mode,
    session_id: c.session_id,
    switchMode,
    loadHistory: () => Promise.resolve(),
  } as never;
}

function Surface({ workspace }: { workspace?: boolean }) {
  useProcessSurface({ process: live.proc as never, workspace: workspace ? null : undefined });
  return null;
}

/** Mount the session on the row's STARTING transport, then move the view mode
 *  to the row's target — the real previous→current transition the effect acts
 *  on (it reconciles on a CHANGE, never on first sight). */
async function driveSurfaceTo(c: TransportSwitchCase) {
  const startMode = c.pty_mode ? ViewMode.Advanced : ViewMode.Standard;
  live.mode = startMode;
  live.ptyMode = c.pty_mode;
  live.proc = processFor(c);
  const view = render(<Surface />);
  await act(async () => {});

  live.mode = VIEW_MODES[c.view_mode];
  view.rerender(<Surface />);
  await act(async () => {});
  return view;
}

beforeEach(() => {
  localStorage.clear();
  instancePreferences.set(PrefKey.NEW_SESSION_MODE, ViewMode.Advanced);
  switchMode.mockClear();
  openDock.mockClear();
  resetSurfaceReconcileState();
});
afterEach(cleanup);

describe('the reconcile effect issues exactly the call the route accepts', () => {
  // Only rows that are a real transition from the row's own starting transport.
  const switching = CASES.filter((c) => c.needs_switch);

  it.each(switching.map((c) => [c.label, c] as const))('%s', async (_label, c) => {
    await driveSurfaceTo(c);

    if (c.blocked) {
      // Refused — because `switch-mode` would 409 on this exact `busy`.
      expect(switchMode).not.toHaveBeenCalled();
      return;
    }
    // Allowed — and it must reach the route the fixture names.
    expect(switchMode).toHaveBeenCalledTimes(1);
    const [mode] = switchMode.mock.calls[0];
    expect(mode).toBe(c.pty_mode ? 'cli' : 'interactive');
  });

  // Every row that names no route — re-picking the transport it is on, and Vibe,
  // which is a layout: over a PTY it shows the terminal, mid-turn or crashed.
  const still = CASES.filter((c) => !c.needs_switch);
  it.each(still.map((c) => [c.label, c] as const))('no call: %s', async (_label, c) => {
    expect(
      still.some((r) => r.view_mode === 'vibe' && r.pty_mode),
      'fixture must cover Vibe over a PTY',
    ).toBe(true);
    await driveSurfaceTo(c);
    expect(switchMode).not.toHaveBeenCalled();
  });

  it('a mid-turn →terminal does NOT go out any more (FLOWPAD-2130)', async () => {
    // Before the fix this call went out and put a second worker on the
    // in-flight turn's own transcript.
    const c = CASES.find((r) => r.needs_switch && r.busy && !r.pty_mode);
    expect(c, 'fixture must cover a mid-turn →terminal').toBeDefined();

    await driveSurfaceTo(c!);

    expect(switchMode).not.toHaveBeenCalled();
  });

  it('a mid-turn →chat does NOT go out, because `switch-mode` 409s', async () => {
    const c = CASES.find((r) => r.needs_switch && r.busy && r.pty_mode);
    expect(c, 'fixture must cover a mid-turn →chat').toBeDefined();

    await driveSurfaceTo(c!);

    expect(switchMode).not.toHaveBeenCalled();
  });
});

describe('the session switch greys exactly what the effect would refuse', () => {
  const seg = (m: ViewMode) => {
    if (m === ViewMode.Vibe) return screen.getByTestId('vibe-switch');
    return screen.getByTestId(`session-surface-${surfaceForViewMode(m)}`);
  };
  const renderSwitch = renderOnTab;

  // The switch has no Dev segment: Dev is a switch now (the avatar double-click),
  // not a surface. A Dev row's transport is still pinned by the effect suite above.
  const toggleCases = CASES.filter((c) => c.view_mode !== 'dev');
  it.each(toggleCases.map((c) => [c.label, c] as const))('%s', (_label, c) => {
    // The control reads the same live entity the effect does.
    live.ptyMode = c.pty_mode;
    live.proc = processFor(c);
    // Every row starts on the transport it is currently running.
    live.mode = c.pty_mode ? ViewMode.Advanced : ViewMode.Standard;
    renderSwitch();
    const target = seg(VIEW_MODES[c.view_mode]);
    expect(target.getAttribute('aria-disabled')).toBe(c.blocked ? 'true' : null);

    // …and greying is exactly "the server would refuse this", nothing more.
    expect(c.blocked).toBe(c.backend_refuses);
  });

  it('greys BOTH directions mid-turn, and the click is inert', () => {
    // End-to-end through the real component and gate. →terminal used to stay
    // clickable here.
    const busyPty = CASES.find((r) => r.needs_switch && r.busy && r.pty_mode)!;
    live.ptyMode = true;
    live.proc = processFor(busyPty);
    live.mode = ViewMode.Advanced;
    const view = renderSwitch();

    expect(seg(ViewMode.Standard).getAttribute('aria-disabled')).toBe('true');
    fireEvent.click(seg(ViewMode.Standard));
    expect(openDock).not.toHaveBeenCalled();

    view.unmount();
    const busyHeadless = CASES.find((r) => r.needs_switch && r.busy && !r.pty_mode)!;
    live.ptyMode = false;
    live.proc = processFor(busyHeadless);
    live.mode = ViewMode.Standard;
    renderSwitch();

    expect(seg(ViewMode.Advanced).getAttribute('aria-disabled')).toBe('true');
    fireEvent.click(seg(ViewMode.Advanced));
    expect(openDock).not.toHaveBeenCalled();
  });
});

describe('the session switch has two parts', () => {
  const part = (name: 'terminal' | 'chat' | 'vibe') =>
    screen.getByTestId(name === 'vibe' ? 'vibe-switch' : `session-surface-${name}`);
  const idle = (ptyMode: boolean) => {
    live.ptyMode = ptyMode;
    live.mode = ptyMode ? ViewMode.Advanced : ViewMode.Standard;
    live.proc = processFor({
      status: 'ready',
      busy: false,
      pty_mode: ptyMode,
      session_id: 's1',
    } as TransportSwitchCase);
  };
  /** Click, and let the request it makes (and a refusal of it) play out. */
  const clickAndSettle = async (el: HTMLElement) => {
    fireEvent.click(el);
    await act(async () => {
      await Promise.resolve();
    });
  };
  /** The workspace as mounted: the screen reports no transport, the pair switches it, the bar draws Vibe. */
  const renderWorkspace = async () => {
    live.mode = ViewMode.Vibe;
    const view = render(
      <TooltipProvider>
        <Surface workspace />
        <SessionRunsAsSwitch process={live.proc as never} />
        <SessionSurfaceSwitch process={live.proc as never} workspace />
      </TooltipProvider>,
    );
    await act(async () => {});
    return view;
  };
  /** Exactly one of the pair is pressed: what the session runs as. */
  const expectLit = (lit: 'terminal' | 'chat') =>
    expect((['chat', 'terminal'] as const).filter((n) => part(n).getAttribute('aria-checked') === 'true')).toEqual([
      lit,
    ]);

  it('on a tab: the other segment re-points the tab, the lit one does nothing; Vibe opens the workspace', () => {
    idle(true);
    renderOnTab();

    expectLit('terminal');
    expect(part('vibe').getAttribute('aria-pressed')).toBe('false');

    fireEvent.click(part('terminal'));
    fireEvent.click(part('chat'));
    fireEvent.click(part('vibe'));
    expect(openDock.mock.calls).toEqual([
      ['p-1', ViewMode.Standard],
      ['p-1', ViewMode.Vibe],
    ]);
  });

  it('in a workspace: the pair follows what the session runs as, and a pick asks the session', async () => {
    idle(true);
    await renderWorkspace();
    expectLit('terminal');
    expect(part('vibe').getAttribute('aria-pressed')).toBe('true');

    await clickAndSettle(part('chat'));
    expect(switchMode.mock.calls).toEqual([['cli']]);
    expect(openDock, 'a pick in a workspace is not a navigation').not.toHaveBeenCalled();
  });

  it('session switches preserve the new-chat default in either direction', () => {
    idle(true);
    renderOnTab();
    fireEvent.click(part('chat'));
    fireEvent.click(part('vibe'));
    expect(newSessionViewMode()).toBe(ViewMode.Advanced);

    cleanup();
    instancePreferences.set(PrefKey.NEW_SESSION_MODE, ViewMode.Standard);
    idle(false);
    renderOnTab();
    fireEvent.click(part('terminal'));
    expect(newSessionViewMode()).toBe(ViewMode.Standard);
  });

  it('in a workspace: Vibe off goes to the tab of whichever is lit', async () => {
    for (const [ptyMode, tab] of [
      [true, ViewMode.Advanced],
      [false, ViewMode.Standard],
    ] as const) {
      idle(ptyMode);
      const view = await renderWorkspace();
      fireEvent.click(part('vibe'));
      expect(openDock.mock.calls.at(-1)).toEqual(['p-1', tab]);
      expect(switchMode).not.toHaveBeenCalled();
      view.unmount();
    }
  });

  it('a pick still waiting is lit as picked, and picking the other one takes it back', async () => {
    idle(true);
    switchMode.mockRejectedValueOnce(new Error('409: background tasks are running'));
    await renderWorkspace();

    await clickAndSettle(part('chat'));
    expectLit('chat');
    fireEvent.click(part('vibe'));
    expect(openDock.mock.calls.at(-1), 'Vibe off follows the pick').toEqual(['p-1', ViewMode.Standard]);

    await clickAndSettle(part('terminal'));
    expectLit('terminal');
    expect(switchMode).toHaveBeenCalledTimes(1);
  });

  it('greys a pick mid-turn in a workspace too, and the click asks nothing', async () => {
    const busyPty = CASES.find((r) => r.needs_switch && r.busy && r.pty_mode)!;
    live.ptyMode = true;
    live.proc = processFor(busyPty);
    await renderWorkspace();

    expect(part('chat').getAttribute('aria-disabled')).toBe('true');
    await clickAndSettle(part('chat'));
    expect(switchMode).not.toHaveBeenCalled();
    expect(part('vibe').getAttribute('aria-disabled'), 'the layout is never refused').toBeNull();
  });
});

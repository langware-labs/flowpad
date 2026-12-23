/**
 * Regression (C11 — blank terminal after a chat⇄terminal round trip):
 *
 * The xterm container div is only rendered while `!process.isHeadless`
 * (pty_mode transport). Switching terminal→chat (pty_mode=false) unmounts the
 * container; switching back re-mounts a FRESH div. The terminal init/dispose
 * useLayoutEffect used to depend on `[sessionId]` only — sessionId doesn't
 * change across the round trip, so the effect never re-ran: the old XTerm
 * stayed attached to the removed div and the new container was never opened
 * into. Result: pty_mode=true on the API but BOTH the .xterm and the chat pane
 * absent — a blank window. The fix keys the effect on `[sessionId, isHeadless]`
 * so the round trip disposes on unmount and re-initializes on re-mount.
 *
 * This test renders the REAL InteractiveTerminal (heavy peripherals mocked,
 * lifecycle path real) and flips isHeadless false→true→false, asserting the
 * xterm open/init path runs again on the way back. It fails with the pre-fix
 * `[sessionId]` dependency array (open stays at 1) and passes with the fix.
 *
 * Note the tri-state skin: the Standard-view chat OVERLAY (chatUiOverride)
 * deliberately keeps the xterm mounted underneath (same `!isHeadless` gate),
 * so only the pty_mode TRANSPORT flip exercises this unmount/remount path.
 *
 * Regression 2 (Hebrew reversed for a whole session) is the OPPOSITE leg of
 * the same conditional mount, and it is the one a user can actually reach:
 * useProcessSurface only ever calls switchMode(WorkerMode.Interactive) — chat
 * and vibe need no transport of their own — so a PTY session never returns to
 * headless, but a session CREATED headless (`pty_mode: false`: open-new-chat,
 * use-start-vibe-session, start-wizard-process) mounts its container for the
 * first time when the user opens the Terminal view.
 *
 * The RTL/bidi contract `.xterm-rtl-grid` was stamped ONLY from the layout
 * effect keyed on `[process?.worker_type]`. Through the whole headless phase
 * that effect ran with no container to stamp, and by the time one mounts
 * worker_type has long since resolved — so it never fires again and the
 * first-ever container is bare. On Windows + Claude Code, whose RTL text is
 * pre-reversed into visual order, the browser then reorders every RTL run a
 * second time and the session reads backwards; a session started directly in
 * the terminal is fine, because there the container exists on the first render
 * while worker_type is still undefined. Container-mount and vendor-resolution
 * are independent triggers, so the contract has to be stamped at term.open()
 * too. What a bare container then PAINTS is asserted in
 * tests/browser_render/xterm-rtl.spec.ts — jsdom has no bidi engine, so this
 * tier can only assert the contract itself.
 */
import { act, cleanup, render } from '@testing-library/react';
import { SessionStatus, type AgenticProcess } from '@sdk';
import React from 'react';
import { MemoryRouter } from 'react-router';
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

// ---------------------------------------------------------------------------
// xterm — a spy-instrumented stand-in. `open` is the observable "the terminal
// actually attached to the DOM container" signal the regression is about.
// ---------------------------------------------------------------------------
const xtermSpies = vi.hoisted(() => ({
  open: { calls: 0, lastContainer: null as HTMLElement | null },
  dispose: { calls: 0 },
}));

vi.mock('@xterm/xterm', () => {
  class Terminal {
    options: Record<string, unknown> = {};
    parser = { registerCsiHandler: () => ({ dispose() {} }) };
    rows = 24;
    cols = 80;
    loadAddon() {}
    attachCustomKeyEventHandler() {}
    registerLinkProvider() {
      return { dispose() {} };
    }
    open(el: HTMLElement) {
      xtermSpies.open.calls += 1;
      xtermSpies.open.lastContainer = el;
    }
    onTitleChange() {
      return { dispose() {} };
    }
    onData() {
      return { dispose() {} };
    }
    write() {}
    reset() {}
    refresh() {}
    scrollToBottom() {}
    focus() {}
    hasSelection() {
      return false;
    }
    getSelection() {
      return '';
    }
    clearSelection() {}
    dispose() {
      xtermSpies.dispose.calls += 1;
    }
  }
  return { Terminal };
});
vi.mock('@xterm/addon-fit', () => ({
  FitAddon: class {
    fit() {}
  },
}));
vi.mock('@xterm/addon-search', () => ({ SearchAddon: class {} }));

// ---------------------------------------------------------------------------
// pty-sync — inert session so the real lifecycle effect can call initialize/
// dispose without a live adapter.
// ---------------------------------------------------------------------------
const PTY_SNAPSHOT = vi.hoisted(() => ({ adapter: null, vt: null, refLines: [], version: 0 }));
vi.mock('@sdk/pty-sync/PtySyncSession.js', () => ({
  PtySyncSession: class {
    initialize() {}
    getSnapshot() {
      return PTY_SNAPSHOT;
    }
    initSegments() {}
    notifyBufferReady() {}
    processChunk() {}
    resetSession() {}
    dispose() {}
    subscribe() {
      return () => {};
    }
  },
}));
vi.mock('@sdk/pty-sync/ui/useScrollSync.js', () => ({ useScrollSync: () => null }));
vi.mock('@sdk/pty-sync/ui/XTermHarness.js', () => ({
  XTermHarness: class {
    setHoverHighlight() {}
  },
}));
vi.mock('@src/components/terminal/interactive-terminal/PtySyncContext', () => ({
  PtySyncProvider: ({ children }: { children: React.ReactNode }) => children,
  usePtySyncSession: () => PTY_SNAPSHOT,
}));

// ---------------------------------------------------------------------------
// Peripheral chrome — not the unit under test; keep the mount tree light. The
// SimpleChatPane stub is observable so we can assert the headless leg really
// swapped views.
// ---------------------------------------------------------------------------
vi.mock('@src/components/terminal/interactive-terminal/ProcessToolbar', () => ({ ProcessToolbar: () => null }));
// The view-mode SURFACE and the chat pane's mount count, driven by the tests below.
const paneControls = vi.hoisted(() => ({ surface: 'terminal' as string, mounts: 0 }));
vi.mock('@src/components/terminal/interactive-terminal/SimpleChatPane', async () => {
  const { useEffect } = await import('react');
  return {
    SimpleChatPane: () => {
      useEffect(() => {
        paneControls.mounts += 1;
      }, []);
      return <div data-testid="simple-chat" />;
    },
  };
});
vi.mock('@src/components/terminal/interactive-terminal/ChatComposerBar', () => ({ ChatComposerBar: () => null }));
vi.mock('@src/components/terminal/interactive-terminal/TerminalBottomRibbon', () => ({
  TerminalBottomRibbon: () => null,
}));
vi.mock('@src/components/terminal/interactive-terminal/ColumnHeaderBar', () => ({ ColumnHeaderBar: () => null }));
vi.mock('@src/components/terminal/interactive-terminal/PaneBar', () => ({ PaneBar: () => null }));
vi.mock('@src/components/terminal/interactive-terminal/PaneSelectorBar', () => ({ PaneSelectorBar: () => null }));
vi.mock('@src/components/terminal/interactive-terminal/PaneView', () => ({ PaneView: () => null }));
vi.mock('@src/components/terminal/interactive-terminal/ShellTerminal', () => ({
  ShellTerminal: () => null,
}));
vi.mock('@src/components/terminal/interactive-terminal/TerminalSearchBar', () => ({ TerminalSearchBar: () => null }));
vi.mock('@src/components/terminal/interactive-terminal/TerminalRuntimeErrorBanner', () => ({
  TerminalRuntimeErrorBanner: () => null,
}));
vi.mock('@src/components/terminal/interactive-terminal/TraceGutter', () => ({ TraceGutter: () => null }));
vi.mock('@src/components/terminal/interactive-terminal/TimeGutter', () => ({
  TimeGutter: () => null,
  calcTimeGutterWidth: () => 0,
}));
vi.mock('@src/components/terminal/interactive-terminal/AnnotationGutter', () => ({ AnnotationGutter: () => null }));
vi.mock('@src/components/terminal/interactive-terminal/LastPromptTooltip', () => ({
  SideTabTooltipContent: () => null,
}));
vi.mock('@src/components/terminal/interactive-terminal/chat-plan-mode-context', () => ({
  ChatPlanModeProvider: ({ children }: { children: React.ReactNode }) => children,
}));
vi.mock('@src/components/ui/side-drawer', () => ({ TabbedSideDrawer: () => null }));
vi.mock('@src/components/entity-context', () => ({ EntityContextPanel: () => null }));
vi.mock('@src/components/terminal/interactive-terminal/side-windows', async () => {
  const types = await import('@src/components/terminal/interactive-terminal/side-windows/SideWindowTypes');
  return {
    ...types,
    GitPanel: () => null,
    PromptIndexPanel: () => null,
    InputFilesPanel: () => null,
    AnalysisPanel: () => null,
    QueuePanel: () => null,
    SimpleDirTree: () => null,
    SkillsAgentsPanel: () => null,
    usePromptsForProcess: () => ({ transcriptPrompts: [], refresh: () => {} }),
  };
});

// Gutter data hooks — inert.
vi.mock('@src/components/terminal/interactive-terminal/use-trace-gutter', () => ({
  useTraceGutter: () => ({
    entries: [],
    totalTraceEvents: 0,
    historicalCount: 0,
    liveCount: 0,
    sessionStartTime: null,
    allEvents: [],
  }),
}));
vi.mock('@src/components/terminal/interactive-terminal/use-annotation-gutter', () => ({
  getAnchors: () => [],
  useAnnotationGutter: () => ({
    elements: [],
    createBookmark: () => {},
    createComment: () => {},
    deleteBookmark: () => {},
    pendingScrollLine: null,
    sessionAnnotations: [],
  }),
}));
vi.mock('@src/components/terminal/interactive-terminal/use-time-gutter', () => ({ useTimeGutter: () => [] }));
vi.mock('@src/components/terminal/interactive-terminal/pty-replay', () => ({
  fetchPtyStream: () => Promise.resolve(null),
  replayPtyStream: () => Promise.resolve(null),
}));
// terminalConfig is REAL: applyRtlGridContract is under test below. Only the
// OSC 52 registration is stubbed — it installs an OSC handler on the terminal,
// and the xterm stand-in above exposes `parser.registerCsiHandler` alone.
vi.mock('@src/components/terminal/interactive-terminal/terminalConfig', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@src/components/terminal/interactive-terminal/terminalConfig')>()),
  registerOsc52ClipboardWrite: () => {},
}));

// App-level hooks/contexts — resolved, empty environment.
const EMPTY_WINDOWS = vi.hoisted<string[]>(() => []);
vi.mock('@src/hooks/useContext', () => ({
  useContext: () => ({ agenticProcessTypeId: null, agenticProcess: null }),
}));
vi.mock('@src/hooks/entity-hooks', () => ({ useEntity: () => ({ data: null }) }));
vi.mock('@src/hooks/useShell', () => ({ useShell: () => ({ shell: null }) }));
vi.mock('@src/hooks/use-instance-preferences', () => ({ useInstancePreferences: () => ({ preferences: {} }) }));
vi.mock('@src/hooks/use-preference', () => {
  const tuples = new Map<string, [Record<string, never>, () => void]>();
  return {
    // Resolved: the surface reconcile only acts once the mode is known.
    usePreferenceResolved: () => true,
    usePreference: (key: string) => {
      if (!tuples.has(key)) tuples.set(key, [{}, () => {}]);
      return tuples.get(key);
    },
  };
});
vi.mock('@src/hooks/useFS', () => ({ useFS: () => null }));
vi.mock('@src/hooks/use-input-dir', () => ({ useInputDir: () => null }));
vi.mock('@src/navigation', () => ({
  DockPointer: class {},
  useDockNavigation: () => ({ navigation: {}, currentDock: null }),
  useSideWindows: () => ({
    windows: EMPTY_WINDOWS,
    active: null,
    open: () => {},
    close: () => {},
    select: () => {},
    toggle: () => {},
  }),
}));
vi.mock('next-themes', () => ({ useTheme: () => ({ resolvedTheme: 'light' }) }));
vi.mock('@src/components/view-mode', () => ({ useIsAdvanced: () => true }));
// On the terminal surface unless a test moves it, so in the transport round trip only the
// pty_mode flip moves the view.
vi.mock('@src/contexts/view-mode-context', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@src/contexts/view-mode-context')>()),
  useSessionSurface: () => paneControls.surface,
  useViewMode: () => 'advanced',
}));
vi.mock('@src/notifications/notify', () => ({
  notify: { error: () => {}, success: () => {}, info: () => {}, warning: () => {} },
}));
vi.mock('@src/components/image-annotator/annotate-files', () => ({
  annotateImageFiles: (files: File[]) => Promise.resolve({ files, caption: '' }),
}));

import InteractiveTerminal from '@src/components/terminal/interactive-terminal/InteractiveTerminal';

// jsdom reports 0x0 layout; the init path waits for real dimensions before
// opening xterm, so give every element a nonzero box for this file.
const dimensionProps: PropertyDescriptorMap = {
  offsetWidth: { get: () => 800, configurable: true },
  offsetHeight: { get: () => 600, configurable: true },
};
let savedOffsetWidth: PropertyDescriptor | undefined;
let savedOffsetHeight: PropertyDescriptor | undefined;

beforeAll(() => {
  savedOffsetWidth = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetWidth');
  savedOffsetHeight = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetHeight');
  Object.defineProperties(HTMLElement.prototype, dimensionProps);
});
afterAll(() => {
  if (savedOffsetWidth) Object.defineProperty(HTMLElement.prototype, 'offsetWidth', savedOffsetWidth);
  if (savedOffsetHeight) Object.defineProperty(HTMLElement.prototype, 'offsetHeight', savedOffsetHeight);
});

beforeEach(() => {
  paneControls.surface = 'terminal';
  paneControls.mounts = 0;
  // Deterministic timers: the lifecycle defers fit (50ms) and dispose (10ms)
  // behind setTimeout; fake timers keep each test synchronous and stop one
  // test's deferred dispose from leaking into the next test's spy counts.
  vi.useFakeTimers();
  xtermSpies.open.calls = 0;
  xtermSpies.open.lastContainer = null;
  xtermSpies.dispose.calls = 0;
});
afterEach(() => {
  cleanup();
  vi.runOnlyPendingTimers();
  vi.useRealTimers();
});

// Transport flag flipped between renders — the mock process derives
// pty_mode/isHeadless from it, exactly like the entity after switchMode.
let headless = false;

// The CLI in the terminal. Only the RTL contract reads it, and only `claude`
// takes the pre-reversed buffer-order contract — see applyRtlGridContract.
let workerType = 'codex';

const mockProcess = {
  id: '0b54c9f6-8f6e-4f0a-9a4e-2f0d64f7c111',
  typeId: null,
  status: SessionStatus.READY,
  busy: false,
  session_id: 'shell-sess-1',
  get worker_type() {
    return workerType;
  },
  workdir: '/tmp/proj',
  project_id: null,
  plan_path: null,
  sidecar_shell_id: null,
  shell_id: null,
  markdown_docs: [],
  // The ribbon's artifacts chip reads the process property and hydrates it
  // once; this stand-in has no server behind it.
  artifacts: [],
  loadArtifacts: () => Promise.resolve([]),
  applyArtifactEvent: () => false,
  get pty_mode() {
    return !headless;
  },
  get isHeadless() {
    return headless;
  },
  getPlan: () => Promise.resolve(null),
  onPlan: () => () => {},
  on: () => {},
  off: () => {},
  watch: () => Promise.resolve(() => Promise.resolve()),
  loadHistory: () => Promise.resolve(),
} as unknown as AgenticProcess;

// className varies per render so React.memo's prop comparator (same sessionId,
// same process.id) doesn't swallow the re-render — in the app the equivalent
// re-render comes from the reactive entity update after switchMode.
const ui = (marker: string) => (
  <MemoryRouter>
    <InteractiveTerminal sessionId="shell-sess-1" active process={mockProcess} className={marker} />
  </MemoryRouter>
);

describe('InteractiveTerminal — headless (pty_mode) round trip re-initializes xterm', () => {
  it('re-opens a terminal into the re-mounted container after chat → terminal', async () => {
    headless = false;
    const { container, rerender } = render(ui('r1'));

    // Interactive leg: xterm opened into the rendered container.
    expect(xtermSpies.open.calls).toBe(1);
    const firstContainer = xtermSpies.open.lastContainer;
    expect(firstContainer).toBeTruthy();
    expect(container.contains(firstContainer)).toBe(true);
    expect(container.querySelector('[data-testid="simple-chat"]')).toBeNull();

    // terminal → chat: container unmounts, chat pane is the whole view.
    headless = true;
    rerender(ui('r2'));
    // The pane mounts a frame after the panel is shown as chat (see `chatMounted`).
    act(() => {
      vi.advanceTimersByTime(20);
    });
    // The chat pane is a lazy chunk: wait for it to load, not just to mount.
    await vi.waitFor(() => expect(container.querySelector('[data-testid="simple-chat"]')).toBeTruthy());
    expect(container.contains(firstContainer)).toBe(false);
    expect(xtermSpies.open.calls).toBe(1); // no phantom re-init while headless

    // chat → terminal: THE regression. A fresh container is mounted and the
    // init effect must run again — with `[sessionId]`-only deps it never did,
    // leaving both the xterm and the chat pane absent (blank window).
    headless = false;
    rerender(ui('r3'));
    // The pane is HIDDEN, not rebuilt, when the surface moves on — a flip back to chat
    // must not re-render the transcript (FLOWPAD-2193) — so it stays in the tree, out of sight.
    expect(container.querySelector('[data-testid="simple-chat-overlay"]')?.getAttribute('data-shown')).toBe('false');
    expect(xtermSpies.open.calls).toBe(2);
    expect(xtermSpies.open.lastContainer).not.toBe(firstContainer);
    expect(container.contains(xtermSpies.open.lastContainer)).toBe(true);
  });

  it('disposes the orphaned terminal when the transport goes headless', () => {
    headless = false;
    const { rerender } = render(ui('d1'));
    expect(xtermSpies.open.calls).toBe(1);

    // terminal → chat: the dep-array change makes the effect cleanup run NOW,
    // scheduling exactly one deferred dispose (setTimeout(…, 10)) for the
    // orphaned xterm instead of leaving it attached to the removed container.
    headless = true;
    rerender(ui('d2'));
    act(() => {
      vi.advanceTimersByTime(15);
    });
    expect(xtermSpies.dispose.calls).toBe(1);
  });
});

describe('InteractiveTerminal — the chat pane follows the panel being SHOWN, not the global surface', () => {
  const frame = () =>
    act(() => {
      vi.advanceTimersByTime(20);
    });
  const withProps = (active: boolean, marker: string) => (
    <MemoryRouter>
      <InteractiveTerminal sessionId="shell-sess-1" active={active} process={mockProcess} className={marker} />
    </MemoryRouter>
  );
  const overlay = (c: HTMLElement) => c.querySelector('[data-testid="simple-chat-overlay"]');

  // The surface (view mode) is one value for the whole app, and every pooled panel — shown
  // or not — reads it. A flip to chat used to mount a full transcript render in EACH of them
  // and the flip back unmounted them all: 11 s with three long chats pooled (FLOWPAD-2193).
  it('mounts nothing in a panel that is not shown when the surface flips to chat', () => {
    headless = false;
    const { container, rerender } = render(withProps(false, 'a1'));
    paneControls.surface = 'chat';
    rerender(withProps(false, 'a2'));
    frame();

    expect(overlay(container), 'a hidden panel rendered a whole transcript').toBeNull();
    expect(paneControls.mounts).toBe(0);
  });

  it('does not mount a pane on the tab being LEFT when the surface moves first', () => {
    // On a switch the surface follows the new url at once, while the pool still lists the
    // old panel as shown for one commit. That commit must not be enough to mount.
    headless = false;
    const { container, rerender } = render(withProps(true, 'b1'));
    paneControls.surface = 'chat';
    rerender(withProps(true, 'b2')); // surface is chat, panel still "active"
    rerender(withProps(false, 'b3')); // ...and the very next commit it is not
    frame();

    expect(overlay(container), 'the tab being left mounted a pane').toBeNull();
    expect(paneControls.mounts).toBe(0);
  });

  it('mounts the pane once when shown as chat, and hides — never rebuilds — it when the surface moves on', () => {
    headless = false;
    const { container, rerender } = render(withProps(true, 'c1'));
    expect(overlay(container)).toBeNull(); // terminal surface: no pane

    paneControls.surface = 'chat';
    rerender(withProps(true, 'c2'));
    frame();
    const pane = overlay(container);
    expect(pane, 'the pane did not mount for the panel shown as chat').not.toBeNull();
    expect(pane!.getAttribute('data-shown')).toBe('true');
    expect(paneControls.mounts).toBe(1);

    paneControls.surface = 'terminal';
    rerender(withProps(true, 'c3'));
    frame();
    expect(overlay(container), 'the flip to terminal rebuilt the pane').toBe(pane);
    expect(pane!.getAttribute('data-shown')).toBe('false');

    paneControls.surface = 'chat';
    rerender(withProps(true, 'c4'));
    frame();
    expect(overlay(container), 'the flip back to chat rebuilt the pane').toBe(pane);
    expect(pane!.getAttribute('data-shown')).toBe('true');
    expect(paneControls.mounts, 'the transcript was rendered again on a flip').toBe(1);
  });
});

// flowpad:capsule tag
// version: 1
// data:
//   tags:
//     breadcrumb.test.terminal_bidi.rules: FAILING? read this tag's rules before editing
//       — the contract has TWO triggers (container mount AND vendor resolution); do
//       not delete either stamp
// flowpad:endcapsule tag
describe('InteractiveTerminal — a session opened from chat gets the RTL grid contract', () => {
  let savedPlatform: PropertyDescriptor | undefined;

  beforeEach(() => {
    // The reporting host: applyRtlGridContract reads navigator.platform, and
    // Windows + claude is the one pair that takes the buffer-order contract.
    savedPlatform = Object.getOwnPropertyDescriptor(navigator, 'platform');
    Object.defineProperty(navigator, 'platform', { value: 'Win32', configurable: true });
    workerType = 'claude';
  });
  afterEach(() => {
    if (savedPlatform) Object.defineProperty(navigator, 'platform', savedPlatform);
    workerType = 'codex';
  });

  it('stamps the container a chat session mounts when it switches to the terminal', () => {
    // A vibe/chat session (pty_mode=false): no container exists, so the
    // vendor-keyed effect has nothing to stamp for the whole headless phase.
    headless = true;
    const { rerender } = render(ui('s1'));
    expect(xtermSpies.open.calls).toBe(0);

    // The user opens the Terminal view — the one direction switchMode goes.
    // worker_type resolved long ago and does not move, so the vendor-keyed
    // effect cannot be what stamps this first-ever container.
    headless = false;
    rerender(ui('s2'));
    expect(xtermSpies.open.calls).toBe(1);
    expect(xtermSpies.open.lastContainer!.classList.contains('xterm-rtl-grid')).toBe(true);
  });
});

describe('InteractiveTerminal — a status that lands on screen', () => {
  it('is reported as looked at, once per status, and never dismissed from here', () => {
    const activate = vi.fn(() => Promise.resolve());
    const dismiss = vi.fn();
    const at = (status: string, active = true) => {
      const process = Object.defineProperties({}, Object.getOwnPropertyDescriptors(mockProcess));
      Object.assign(process, { status, needs_you: true, activate, dismiss });
      return (
        <MemoryRouter>
          <InteractiveTerminal sessionId="shell-sess-1" active={active} process={process as AgenticProcess} className={`${status}${Math.random()}`} />
        </MemoryRouter>
      );
    };
    const { rerender } = render(at('error.turn', false));
    expect(activate).not.toHaveBeenCalled(); // a hidden tab is not being looked at

    rerender(at('error.turn'));
    rerender(at('error.turn')); // another entity object, the same status
    expect(activate).toHaveBeenCalledTimes(1);

    rerender(at(SessionStatus.WAITING_QUESTION));
    expect(activate).toHaveBeenCalledTimes(2);
    expect(dismiss).not.toHaveBeenCalled();
  });
});

/**
 * The preview points the frame at the file's own served url — it does not paste
 * the file's markup in.
 *
 * This test replaces two others (`html-preview-relative-link-base`,
 * `html-preview-relative-assets`), and the replacement is the point. Both of
 * those pinned WORKAROUNDS for one defect: a `srcdoc` document has no url, so
 * the browser resolved its relative references against the parent — the app's
 * dock route — and `<a href="page2.html">` became `/dock/shell/page2.html`.
 * One test pinned a click-interceptor that caught links before the frame could
 * follow them; the other pinned a rewriter that read sibling images and
 * stylesheets in the PARENT and inlined them as data: uris, because an
 * origin-less frame could not fetch them itself.
 *
 * Both existed only because the frame had no address. `fs/serve` gives it one,
 * whose tail is the file's path, so relative refs resolve to the real siblings
 * and there is nothing left to intercept or inline. What is pinned here instead
 * is the small set of properties that whole class now depends on.
 */
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const FILE = '/home/user/Flowpad workspace/Course Project/clouds-site/index.html';
const SERVE_BASE = 'http://localhost:8000/api/v1/graph/compute_node/@local/fs/serve';

let revision = 0;
let shownBeside: string | null = null;
let tab: string | undefined;

vi.mock('@src/components/agent-layout/agent-layout', () => ({
  useAgentContext: () => ({
    computeNode: { typeId: { type: 'compute_node', id: '@local', toString: () => 'compute_node-@local' } },
    flowId: shownBeside,
  }),
}));
const opened: string[] = [];
vi.mock('@src/lib/open-external', () => ({ openExternal: (url: string) => opened.push(url) }));
const docks: string[] = [];
const navigation = { openDock: (dock: { toUrl(): string }) => docks.push(dock.toUrl()) };
vi.mock('@src/navigation/useDockNavigation', async (original) => ({
  ...(await original<object>()),
  useDockNavigation: () => ({ navigation, currentDock: { tabHash: tab } }),
}));
vi.mock('@src/hooks/useFS', () => ({
  useFS: () => ({
    revision: () => revision,
    getServeUrl: (p: string) => `${SERVE_BASE}${p}`,
  }),
}));

import { FSRef, Tab, tabManager } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { ViewType } from '@src/types/ViewType';
import { DisplayToolbar } from '@src/components/display-toolbar';
import { HtmlPreview } from '@src/components/html-preview/HtmlPreview';

function frame(): HTMLIFrameElement {
  return screen.getByTestId('html-preview');
}

describe('HtmlPreview', () => {
  afterEach(() => {
    revision = 0;
    shownBeside = null;
    opened.length = 0;
    docks.length = 0;
    tab = undefined;
    cleanup();
  });

  it('keeps the page while a tab that showed it is open, and frees it with the last one', () => {
    vi.spyOn(tabManager, 'start').mockReturnValue(undefined);
    const openTabs = (...docks: DockPointer[]) =>
      tabManager.adoptGlobal(
        docks.map((dock) => new Tab({ id: crypto.randomUUID(), pointer: dock.toJSON(), visible: true } as never)),
      );
    const [a, b] = [1, 2].map(() => new DockPointer(ViewType.SHELL, `shell-${crypto.randomUUID()}`));
    const frames = () => document.querySelectorAll(`iframe[src*="${FILE.split('/').pop()}?process=tabs"]`).length;
    shownBeside = 'tabs';
    openTabs(a, b);
    tab = a.tabHash;
    const view = render(<HtmlPreview path={FILE} />);
    tab = b.tabHash;
    view.rerender(<HtmlPreview path={FILE} />);
    view.rerender(<></>);
    expect(frames()).toBe(1); // parked: both tabs are open

    openTabs(b);
    expect(frames()).toBe(1);

    view.rerender(<HtmlPreview path={FILE} />);
    openTabs();
    expect(frames()).toBe(1); // its last tab closed, the view has not left yet
    view.rerender(<></>);
    expect(frames()).toBe(0);
    tabManager.resetForTests();
    vi.restoreAllMocks();
  });

  it('names the process the page is shown beside, so the served page can reach it', () => {
    shownBeside = '3f2a1b4c-0000-4000-8000-0000000000aa';
    render(<HtmlPreview path={FILE} />);

    const url = new URL(frame().getAttribute('src') ?? '');
    // The server turns this into `__FLOWPAD_PROCESS_ID__` inside the page.
    expect(url.searchParams.get('process')).toBe('3f2a1b4c-0000-4000-8000-0000000000aa');
  });

  it('sends no process when none is in context', () => {
    render(<HtmlPreview path={FILE} />);
    expect(new URL(frame().getAttribute('src') ?? '').searchParams.has('process')).toBe(false);
  });

  it('points the frame at the served url, not at inlined markup', () => {
    render(<HtmlPreview path={FILE} />);

    const src = frame().getAttribute('src') ?? '';
    expect(src.startsWith(`${SERVE_BASE}${FILE}`)).toBe(true);
    // No markup travels in the attribute any more — that WAS the bug.
    expect(frame().getAttribute('srcdoc')).toBeNull();
  });

  it("ends the url with the file's own path, so siblings resolve to real files", () => {
    render(<HtmlPreview path={FILE} />);

    // The browser resolves a relative href against the url's directory. Doing
    // that here is the assertion: `cloud-types.html` beside index.html must
    // land on the sibling's served url, not on an app route.
    const resolved = new URL('cloud-types.html', frame().getAttribute('src') ?? '');
    expect(resolved.pathname).toBe(new URL(`${SERVE_BASE}${FILE}`.replace('index.html', 'cloud-types.html')).pathname);
    expect(resolved.pathname).not.toContain('/dock/');
  });

  it('grants allow-same-origin, without which a gated instance serves Forbidden', () => {
    render(<HtmlPreview path={FILE} />);
    const sandbox = frame().getAttribute('sandbox') ?? '';

    // This assertion was once its own inverse, and the flip is the point.
    // Withholding allow-same-origin gives the frame an opaque origin, whose
    // *site for cookies* is null — so every request the document itself makes
    // is treated as cross-site and the SameSite=Lax __Host-cookie-gate cookie
    // is withheld. Measured on e2b: the frame's first load is parent-initiated
    // so the page renders, then its own image fetch and its own link clicks
    // come back as the gate's Forbidden page. Same host; the host is not what
    // the browser decides on.
    //
    // Do NOT "harden" this back. It is the posture PersistentIframe has always
    // used for served apps on the same host through the same gate. Real
    // isolation requires a separate, un-gated origin, not a flag here.
    expect(sandbox).toContain('allow-same-origin');
    expect(sandbox).toContain('allow-scripts');
    expect(sandbox).toContain('allow-forms');
    expect(sandbox).toContain('allow-modals');
    expect(sandbox).toContain('allow-popups');
  });

  it("keeps the page's short sandbox and asks for no browser features, though its frame is an app's", () => {
    render(<HtmlPreview path={FILE} />);
    const sandbox = frame().getAttribute('sandbox') ?? '';

    // The parked frame is the app mechanism; an app's powers are not part of it.
    expect(sandbox).not.toContain('allow-popups-to-escape-sandbox');
    expect(sandbox).not.toContain('allow-storage-access-by-user-activation');
    expect(frame().getAttribute('allow')).toBeNull();
  });

  it('reloads the same frame when the file changes, so an edit reaches the screen', () => {
    const { rerender } = render(<HtmlPreview path={FILE} />);
    const before = frame();
    const navigations = vi.spyOn(before, 'src', 'set');

    revision = 1;
    rerender(<HtmlPreview path={FILE} />);

    // The response is no-store, but a frame keeps the document it already has
    // until it is navigated again. The SAME frame is navigated: a revision in the
    // url would park a new frame per edit and keep every old one.
    expect(frame()).toBe(before);
    expect(navigations).toHaveBeenCalledTimes(1);
  });

  it('shows the page it already loaded when its session is shown again, without reloading it', () => {
    shownBeside = '3f2a1b4c-0000-4000-8000-0000000000bb';
    const first = render(<HtmlPreview path={FILE} />);
    const loaded = frame();
    const navigations = vi.spyOn(loaded, 'src', 'set');
    first.unmount();

    render(<HtmlPreview path={FILE} />);

    expect(frame()).toBe(loaded);
    expect(navigations).not.toHaveBeenCalled();
  });

  it("gives another session's page a frame of its own", () => {
    shownBeside = '3f2a1b4c-0000-4000-8000-0000000000cc';
    const first = render(<HtmlPreview path={FILE} />);
    const mine = frame();
    first.unmount();

    shownBeside = '3f2a1b4c-0000-4000-8000-0000000000dd';
    render(<HtmlPreview path={FILE} />);

    expect(frame()).not.toBe(mine);
    expect(mine.isConnected).toBe(true);
  });

  it("opens a share link its own page asks for, and nothing else's", () => {
    render(<HtmlPreview path={FILE} />);
    const page = frame().contentWindow;
    const send = (url: string, source: MessageEventSource | null) =>
      act(() => {
        window.dispatchEvent(new MessageEvent('message', { data: { type: 'flowpad:open-external', url }, source }));
      });

    send('https://wa.me/?text=hi', page);
    send('https://example.com/', page);
    send('https://api.whatsapp.com/send/?text=other', window);

    // WhatsApp and Gmail refuse a window the sandboxed frame opens itself, so the host opens
    // its own page's share link — and only a share link (`previewShareUrl`).
    expect(opened).toEqual(['https://wa.me/?text=hi']);
  });

  it("opens in the app what its own page asks for, and nothing else's", () => {
    render(<HtmlPreview path={FILE} />);
    const ask = (address: string, source: MessageEventSource | null) =>
      act(() => {
        window.dispatchEvent(new MessageEvent('message', { data: { type: 'flowpad:navigate', address }, source }));
      });

    ask('/dock/tag/browse/debt', frame().contentWindow);
    ask('/dock/tag/browse/other', window);
    ask('https://example.com/dock/tag/browse/debt', frame().contentWindow);

    expect(docks).toEqual(['/dock/tag/browse/debt']);
  });

  it('opens the file itself in the system browser', () => {
    const open = vi.spyOn(FSRef.prototype, 'open').mockResolvedValue(null);
    render(<HtmlPreview path={FILE} />);
    fireEvent.click(screen.getByTestId('html-preview-open-browser'));
    expect(open.mock.contexts.map((ref) => (ref as FSRef).path)).toEqual([FILE]);
    open.mockRestore();
  });

  it("puts its buttons in the display's strip, never over the page", () => {
    render(
      <DisplayToolbar historySlot={<button data-testid="history" />}>
        <HtmlPreview path={FILE} />
      </DisplayToolbar>,
    );
    const strip = within(screen.getByTestId('history').parentElement!.parentElement!);
    strip.getByTestId('html-preview-refresh');
    strip.getByTestId('html-preview-open-browser');
  });

  it('fills the window from the display and comes back, on the same page', () => {
    render(
      <DisplayToolbar>
        <HtmlPreview path={FILE} />
      </DisplayToolbar>,
    );
    const page = frame();
    const button = screen.getByTestId('full-screen-toggle');
    const display = button.closest('.flex-col')!;

    fireEvent.click(button);
    expect(display.className).toContain('fixed inset-0');
    fireEvent.keyDown(button, { key: 'Escape' });
    expect(display.className).not.toContain('fixed');

    fireEvent.click(button);
    fireEvent.click(button);
    expect(display.className).not.toContain('fixed');
    expect(frame()).toBe(page);
  });
});

import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { I18nProvider } from '@lingui/react';
import { i18n } from '@lingui/core';
import type { AgenticProcess, BrowserStatus, BrowserTab, IBrowser } from '@sdk';

const openBrowser = vi.fn(() => Promise.resolve({ url: '' }));
const selectBrowser = vi.fn(() => Promise.resolve({ browser: '' }));
let status: BrowserStatus;
let tab: BrowserTab | null = null;
vi.mock('@src/components/data-sources/use-channel-browser', () => ({
  // Only asked for this session is its own browser in the answer (one no list shows is, too).
  useChannelBrowsers: (session = '') => ({
    status: session === 'p1' ? status : null,
    project: { openBrowser, selectBrowser },
    refresh: vi.fn(),
  }),
  useBrowserTabById: (id: string | null) => (id ? tab : null),
}));

const notifyError = vi.fn();
vi.mock('@src/notifications', () => ({ notify: { error: (...args: unknown[]) => notifyError(...args) } }));

const { SessionTabLine } = await import('@src/components/tabs/SessionTabLine');

const debug = {
  id: 'canary:debug',
  name: 'Chrome debug',
  driver: 'chrome_debug',
  owner: 'flowpad',
  state: 'connected',
} as IBrowser;
const own = { id: 'chrome:Default', name: 'Private', driver: 'extension', owner: 'user', state: 'ready' } as IBrowser;
const docs = { state: 'ready', target: 'T1', site: 'docs.google.com', url: 'https://docs.google.com/' } as BrowserTab;
/** This computer's browsers; the session can be moved to every one. */
const machine = (browsers: IBrowser[]) =>
  ({ selected: 'canary:debug', browsers, choices: browsers.map((b) => b.id) }) as BrowserStatus;
const tabs = {
  browser: 'canary:debug',
  tabs: [
    {
      target: 'T1',
      title: 'Google Docs',
      url: 'https://docs.google.com/',
      host: 'docs.google.com',
      owner: '',
      mine: false,
      owner_name: '',
    },
    {
      target: 'T2',
      title: 'WhatsApp',
      url: 'https://web.whatsapp.com/',
      host: 'web.whatsapp.com',
      owner: 'data_source-1',
      mine: false,
      owner_name: 'WhatsApp Web',
    },
  ],
};
const session = (browser_tab: string | null, more: object = {}, open: object = tabs) =>
  ({
    type: 'agentic_process',
    id: 'p1',
    browser_tab,
    ...more,
    browserTabs: vi.fn(() => Promise.resolve({ ...open })),
    useTab: vi.fn(() => Promise.resolve('bt1')),
  }) as unknown as AgenticProcess & { useTab: ReturnType<typeof vi.fn> };
const line = (p: AgenticProcess) =>
  render(
    <I18nProvider i18n={i18n}>
      <SessionTabLine process={p} />
    </I18nProvider>,
  );

describe("a session's browser tab line", () => {
  it('has no tab, lists the browser tabs with another owner greyed, and gives the picked one', async () => {
    status = machine([debug, own]);
    tab = null;
    const p = session(null);
    line(p);
    await waitFor(() => expect(screen.getByTestId('session-tab-status').textContent).toBe('No tab'));
    fireEvent.click(screen.getByTestId('session-tab-action'));
    expect(p.browserTabs).toHaveBeenCalledTimes(2); // opening the list reads the tabs open now
    const options = screen.getAllByTestId('session-tab-option');
    expect(options.map((o) => o.textContent)).toEqual([
      'Chrome debug',
      'Private',
      'Remove the browser from this session',
      'New tab',
      'Google Docs · docs.google.com',
      'WhatsApp · used by WhatsApp Web',
    ]);
    expect((options[5] as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(options[4]);
    expect(p.useTab).toHaveBeenCalledWith({ target: 'T1' });
  });

  it("says the backend's reason when a tab is refused", async () => {
    status = machine([debug]);
    tab = null;
    const p = session(null);
    const refusal = { response: { data: { message: 'that tab is not open any more' } } };
    p.useTab.mockRejectedValueOnce(Object.assign(new Error('Request failed with status code 500'), refusal));
    line(p);
    await waitFor(() => expect(screen.getByTestId('session-tab-status').textContent).toBe('No tab'));
    fireEvent.click(screen.getByTestId('session-tab-action'));
    fireEvent.click(screen.getByText('Google Docs · docs.google.com'));
    await waitFor(() =>
      expect(notifyError).toHaveBeenCalledWith(expect.objectContaining({ message: 'that tab is not open any more' })),
    );
  });

  it('is ready, its site is a link that shows that very tab, and it can be removed', async () => {
    status = machine([debug]);
    tab = docs;
    const p = session('bt1');
    line(p);
    await waitFor(() => expect(screen.getByTestId('session-tab-status').textContent).toBe('docs.google.com·Ready'));
    expect(screen.queryByTestId('session-tab-action')).toBeNull(); // the link is the one way to show it
    fireEvent.click(screen.getByTestId('session-tab-link'));
    expect(openBrowser).toHaveBeenLastCalledWith('canary:debug', false, 'https://docs.google.com/', true, 'T1');
    fireEvent.click(screen.getByTestId('session-tab-name'));
    fireEvent.click(screen.getAllByTestId('session-tab-option').at(-1)!);
    expect(p.useTab).toHaveBeenCalledWith({});
  });

  it("shows the site its page is on now, and Refresh reads the tab again; the person's own browser has none", async () => {
    status = machine([debug, own]);
    tab = { ...docs, site: 'old.example.com' } as BrowserTab;
    const open = { ...tabs };
    const refreshTab = vi.fn(() => {
      open.tabs = [{ ...tabs.tabs[0], host: 'sheets.google.com' }]; // where the page went
      return Promise.resolve();
    });
    const { unmount } = line(session('bt1', { refreshTab }, open));
    await waitFor(() => expect(screen.getByTestId('session-tab-link').textContent).toBe('docs.google.com'));
    fireEvent.click(screen.getByTestId('session-tab-refresh'));
    expect(screen.getByTestId('session-tab-status').textContent).toBe('docs.google.com·Checking…');
    expect(screen.getByTestId<HTMLButtonElement>('session-tab-refresh').disabled).toBe(true);
    const said = new Set<string | null>();
    await waitFor(() => {
      said.add(screen.getByTestId('session-tab-status').textContent);
      expect(screen.getByTestId<HTMLButtonElement>('session-tab-refresh').disabled).toBe(false);
    });
    expect(screen.getByTestId('session-tab-status').textContent).toBe('sheets.google.com·Ready');
    expect(said).not.toContain('docs.google.com·Ready');
    expect(refreshTab).toHaveBeenCalledOnce();
    unmount();
    line(session('bt1', {}, { browser: 'chrome:Default', tabs: [] }));
    await waitFor(() => expect(screen.getByTestId('session-tab-link').textContent).toBe('old.example.com'));
    expect(screen.queryByTestId('session-tab-refresh')).toBeNull();
  });

  it('moves the session to another browser, or removes its browser', async () => {
    status = machine([debug, own]);
    tab = docs;
    line(session('bt1'));
    for (const [option, order] of [
      ['Private', 'chrome:Default'],
      ['Remove the browser from this session', 'none'],
    ]) {
      await waitFor(() => expect(screen.getByTestId<HTMLButtonElement>('session-tab-link').disabled).toBe(false));
      fireEvent.click(screen.getByTestId('session-tab-name'));
      fireEvent.click(screen.getByText(option));
      expect(selectBrowser).toHaveBeenLastCalledWith('p1', order);
    }
  });

  it('offers a restart while the running worker still has the browser it started with', async () => {
    status = machine([debug]);
    tab = docs;
    const restart = vi.fn(() => Promise.resolve());
    const waiting = { status: 'ready', pty_mode: true, restart_required: true, restart_changes: [{ field: 'browser' }], restart };
    line(session('bt1', waiting));
    await waitFor(() => expect(screen.getByTestId('session-tab-status').textContent).toBe('docs.google.com·Restart to apply'));
    fireEvent.click(screen.getByTestId('session-tab-action'));
    expect(restart).toHaveBeenCalledOnce();
  });

  it('a session whose browser was removed says so and offers the browsers again', async () => {
    status = machine([debug, own]);
    tab = null;
    line(session(null, { context_data: { browser: 'none' } }, { ...tabs, browser: '', tabs: [] }));
    await waitFor(() => expect(screen.getByTestId('session-tab-name').textContent).toBe('No browser'));
    fireEvent.click(screen.getByTestId('session-tab-action'));
    expect(screen.getAllByTestId('session-tab-option').map((o) => o.textContent)).toEqual(['Chrome debug', 'Private']);
  });

  it('says the browser is not running and opens it without taking the front', async () => {
    status = machine([{ ...debug, state: 'stopped' as IBrowser['state'] }]);
    tab = null;
    line(session(null));
    await waitFor(() => expect(screen.getByTestId('session-tab-status').textContent).toBe('Not running'));
    fireEvent.click(screen.getByTestId('session-tab-action'));
    expect(openBrowser).toHaveBeenLastCalledWith('canary:debug', false, '', false);
  });

  it('says a reported failure as Failing with its reason, not as a stopped browser', async () => {
    const error = 'The served page returned HTTP 401';
    status = machine([{ ...debug, state: 'failing', error }]);
    tab = null;
    line(session(null));
    await waitFor(() => expect(screen.getByTestId('session-tab-status').textContent).toBe(`Failing · ${error}`));
    expect(screen.getByTitle(error)).toBeTruthy();
  });

  it('says a page failure in a running browser as a warning with its reason, and keeps the tab', async () => {
    const error = 'The served page returned HTTP 401';
    status = machine([{ ...debug, error }]);
    tab = docs;
    line(session('bt1'));
    await waitFor(() => expect(screen.getByTestId('session-tab-status').textContent).toContain(`Warning · ${error}`));
    expect(screen.getByTestId('session-tab').dataset.dot).toBe('warn');
    expect(screen.getByTestId('session-tab-link').textContent).toBe('docs.google.com');
  });
});

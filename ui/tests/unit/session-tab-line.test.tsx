import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { I18nProvider } from '@lingui/react';
import { i18n } from '@lingui/core';
import type { AgenticProcess, BrowserStatus, BrowserTab, IBrowser } from '@sdk';

const openBrowser = vi.fn(() => Promise.resolve({ url: '' }));
let status: BrowserStatus;
let tab: BrowserTab | null = null;
vi.mock('@src/components/data-sources/use-channel-browser', () => ({
  // Only asked for this session is its own browser in the answer (one no list shows is, too).
  useChannelBrowsers: (session = '') => ({
    status: session === 'p1' ? status : null,
    project: { openBrowser },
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
const session = (browser_tab: string | null) =>
  ({
    type: 'agentic_process',
    id: 'p1',
    browser_tab,
    browserTabs: vi.fn(() => Promise.resolve(tabs)),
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
    status = { selected: 'canary:debug', browsers: [debug] } as BrowserStatus;
    tab = null;
    const p = session(null);
    line(p);
    await waitFor(() => expect(screen.getByTestId('session-tab-status').textContent).toBe('No tab'));
    fireEvent.click(screen.getByTestId('session-tab-action'));
    expect(p.browserTabs).toHaveBeenCalledTimes(2); // opening the list reads the tabs open now
    const options = screen.getAllByTestId('session-tab-option');
    expect(options.map((o) => o.textContent)).toEqual([
      'New tab',
      'Google Docs · docs.google.com',
      'WhatsApp · used by WhatsApp Web',
    ]);
    expect((options[2] as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(options[1]);
    expect(p.useTab).toHaveBeenCalledWith({ target: 'T1' });
  });

  it("says the backend's reason when a tab is refused", async () => {
    status = { selected: 'canary:debug', browsers: [debug] } as BrowserStatus;
    tab = null;
    const p = session(null);
    const refusal = { response: { data: { message: 'that tab is not open any more' } } };
    p.useTab.mockRejectedValueOnce(Object.assign(new Error('Request failed with status code 500'), refusal));
    line(p);
    await waitFor(() => expect(screen.getByTestId('session-tab-status').textContent).toBe('No tab'));
    fireEvent.click(screen.getByTestId('session-tab-action'));
    fireEvent.click(screen.getAllByTestId('session-tab-option')[1]);
    await waitFor(() =>
      expect(notifyError).toHaveBeenCalledWith(expect.objectContaining({ message: 'that tab is not open any more' })),
    );
  });

  it('is ready, its site is a link that shows that very tab, and it can be removed', async () => {
    status = { selected: 'canary:debug', browsers: [debug] } as BrowserStatus;
    tab = { state: 'ready', target: 'T1', site: 'docs.google.com', url: 'https://docs.google.com/' } as BrowserTab;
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

  it('says the browser is not running and opens it without taking the front', async () => {
    status = {
      selected: 'canary:debug',
      browsers: [{ ...debug, state: 'stopped' as IBrowser['state'] }],
    } as BrowserStatus;
    tab = null;
    line(session(null));
    await waitFor(() => expect(screen.getByTestId('session-tab-status').textContent).toBe('Not running'));
    fireEvent.click(screen.getByTestId('session-tab-action'));
    expect(openBrowser).toHaveBeenLastCalledWith('canary:debug', false, '', false);
  });

  it('says a reported failure as Failing with its reason, not as a stopped browser', async () => {
    const error = 'The served page returned HTTP 401';
    status = { selected: 'canary:debug', browsers: [{ ...debug, state: 'failing', error }] } as BrowserStatus;
    tab = null;
    line(session(null));
    await waitFor(() => expect(screen.getByTestId('session-tab-status').textContent).toBe(`Failing · ${error}`));
    expect(screen.getByTitle(error)).toBeTruthy();
  });

  it('says a page failure in a running browser as a warning with its reason, and keeps the tab', async () => {
    const error = 'The served page returned HTTP 401';
    status = { selected: 'canary:debug', browsers: [{ ...debug, error }] } as BrowserStatus;
    tab = { state: 'ready', target: 'T1', site: 'docs.google.com', url: 'https://docs.google.com/' } as BrowserTab;
    line(session('bt1'));
    await waitFor(() => expect(screen.getByTestId('session-tab-status').textContent).toContain(`Warning · ${error}`));
    expect(screen.getByTestId('session-tab').dataset.dot).toBe('warn');
    expect(screen.getByTestId('session-tab-link').textContent).toBe('docs.google.com');
  });
});

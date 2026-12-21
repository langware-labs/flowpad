import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { I18nProvider } from '@lingui/react';
import { i18n } from '@lingui/core';
import type { BrowserStatus, BrowserTab, DataSource, IBrowser } from '@sdk';

const openBrowser = vi.fn(() => Promise.resolve({ url: '' }));
let status: BrowserStatus;
let tab: BrowserTab | null = null;
vi.mock('@src/components/data-sources/use-channel-browser', () => ({
  useChannelBrowsers: () => ({ status, project: { openBrowser }, refresh: vi.fn() }),
  useBrowserTab: () => tab,
}));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: vi.fn() } }),
}));

const { ChannelBrowserLine } = await import('@src/components/data-sources/ChannelBrowserLine');

const debug = (over: Partial<IBrowser> = {}) =>
  ({
    id: 'canary:debug',
    name: 'Chrome debug -langware',
    driver: 'chrome_debug',
    owner: 'flowpad',
    state: 'connected',
    pickable: true,
    hidden: false,
    ...over,
  }) as IBrowser;
const source = {
  config: { connector: 'whatsapp', browser: 'canary:debug' },
  isParked: false,
  isRetrying: false,
} as unknown as DataSource;
const line = () =>
  render(
    <I18nProvider i18n={i18n}>
      <ChannelBrowserLine
        source={source}
        channel="WhatsApp"
        signInUrl="https://web.whatsapp.com/"
        onChanged={vi.fn()}
      />
    </I18nProvider>,
  );

describe("a channel's browser line", () => {
  it("names the browser, says it is connected, and Show tab shows the channel's own tab in front", () => {
    status = { selected: 'canary:debug', browsers: [debug()] } as BrowserStatus;
    tab = { state: 'ready', target: 'T1' } as BrowserTab;
    line();
    expect(screen.getByTestId('channel-browser-name').textContent).toBe('Chrome debug -langware');
    expect(screen.getByTestId('channel-browser-status').textContent).toBe('Connected');
    fireEvent.click(screen.getByTestId('channel-browser-action'));
    expect(openBrowser).toHaveBeenLastCalledWith('canary:debug', false, 'https://web.whatsapp.com/', true, 'T1');
  });

  it('starts a browser that is not running without bringing it to the front, and its name opens the picker', () => {
    status = {
      selected: 'canary:debug',
      browsers: [debug({ state: 'stopped' as IBrowser['state'] })],
    } as BrowserStatus;
    tab = null;
    line();
    expect(screen.getByTestId('channel-browser-status').textContent).toBe('Not running');
    fireEvent.click(screen.getByTestId('channel-browser-action'));
    expect(openBrowser).toHaveBeenLastCalledWith('canary:debug', false, '', false, '');
    fireEvent.click(screen.getByTestId('channel-browser-name'));
    expect(screen.getAllByTestId('channel-browser-option').map((o) => o.dataset.browser)).toEqual([
      'default',
      'canary:debug',
    ]);
  });
});

import { describe, expect, it } from 'vitest';
import type { BrowserStatus, BrowserTab, DataSource, IBrowser } from '@sdk';
import { browserChoices, browserLine, lineState } from '@src/components/data-sources/channel-browser';

const browser = (id: string, over: Partial<IBrowser> = {}): IBrowser =>
  ({ id, name: id.split(':')[1], driver: 'chrome_debug', owner: 'user', state: 'connected', pickable: true, hidden: false, ...over }) as IBrowser;
const status = (browsers: IBrowser[], selected = browsers[0]?.id ?? ''): BrowserStatus => ({ selected, browsers }) as BrowserStatus;
const source = (browserValue: unknown, over: Record<string, unknown> = {}) =>
  ({ config: { connector: 'linkedin', browser: browserValue }, isParked: false, isRetrying: false, ...over }) as unknown as DataSource;

describe('the browser a channel reads through', () => {
  it('names the default by the selected browser, and a pinned one by its own name', () => {
    const live = status([browser('canary:Debug'), browser('chrome:Work')]);
    expect(browserLine(source('default'), live)).toMatchObject({ browser: 'canary:Debug', isDefault: true, problem: null });
    expect(browserLine(source('chrome:Work'), live)).toMatchObject({ browser: 'chrome:Work', isDefault: false, problem: null });
  });

  it('warns live, before a read fails, each with its fix', () => {
    const live = status([browser('canary:Debug', { pickable: false }), browser('chrome:Flow', { owner: 'flowpad', state: 'stopped' as IBrowser['state'] })]);
    expect(browserLine(source('chrome:Gone'), live)).toMatchObject({ problem: 'not_found', verb: 'pick' });
    expect(browserLine(source('canary:Debug'), live)).toMatchObject({ problem: 'setup_required', verb: 'setup' });
    expect(browserLine(source('chrome:Flow'), live)).toMatchObject({ problem: 'not_connected', verb: 'open' });
    expect(browserLine(source('default'), status([], ''))).toMatchObject({ problem: 'not_selected', verb: 'pick' });
  });

  it("shows a failed read's browser error, and offers only browsers that can be used", () => {
    const live = status([browser('canary:Debug'), browser('chrome:Off', { pickable: false })]);
    const parked = source('default', { isParked: true, error_code: 'browser_signed_out' });
    expect(browserLine(parked, live)).toMatchObject({ problem: 'signed_out', verb: 'sign_in' });
    expect(browserLine(source('default', { isParked: true, error_code: 'account_changed' }), live)?.problem).toBe('account_changed');
    expect(browserChoices(live).map((b) => b.id)).toEqual(['canary:Debug']);
  });

  it('gives the line under a channel a dot, a word and one button per state', () => {
    const live = status([
      browser('canary:Debug'),
      browser('chrome:Flow', { owner: 'flowpad', state: 'stopped' as IBrowser['state'] }),
      browser('canary:New', { pickable: false }),
    ]);
    const state = (s: DataSource) => lineState(browserLine(s, live)!, 'WhatsApp');
    expect(state(source('canary:Debug'))).toEqual({ dot: 'connected', word: 'Connected', action: 'show' });
    expect(state(source('chrome:Flow'))).toEqual({ dot: 'off', word: 'Not running', action: 'open' });
    expect(state(source('canary:New'))).toEqual({ dot: 'warn', word: 'Needs setup', action: 'setup' });
    expect(state(source('default', { isParked: true, error_code: 'browser_signed_out' }))).toEqual({
      dot: 'warn',
      word: 'Signed out of WhatsApp',
      action: 'sign_in',
    });
    expect(state(source('chrome:Gone'))).toMatchObject({ dot: 'warn', action: 'pick' });
    // A working browser whose channel tab is still opening says so, from the tab's own row.
    const opening = { state: 'init', detail: 'Loading WhatsApp' } as BrowserTab;
    expect(lineState(browserLine(source('canary:Debug'), live)!, 'WhatsApp', opening)).toEqual({
      dot: 'off',
      word: 'Loading WhatsApp',
      action: 'show',
    });
  });
});

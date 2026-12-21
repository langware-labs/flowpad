import { describe, expect, it } from 'vitest';
import type { BrowserStatus, DataSource, IBrowser } from '@sdk';
import { browserChoices, browserLine, healthOf } from '@src/components/data-sources/channel-browser';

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

  it('gives the icon one of three states: connected, not running, or an error', () => {
    const live = status([browser('canary:Debug'), browser('chrome:Flow', { owner: 'flowpad', state: 'stopped' as IBrowser['state'] })]);
    const health = (s: DataSource) => healthOf(browserLine(s, live)!);
    expect(health(source('canary:Debug'))).toBe('connected');
    expect(health(source('chrome:Flow'))).toBe('disconnected');
    expect(health(source('default', { isParked: true, error_code: 'browser_signed_out' }))).toBe('error');
    expect(browserLine(source('default', { isParked: true, error_code: 'browser_signed_out' }), live)?.status).toBe('Not signed in');
  });
});

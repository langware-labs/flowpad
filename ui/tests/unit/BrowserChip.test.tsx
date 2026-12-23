import { describe, expect, it } from 'vitest';
import type { BrowserStatus } from '@sdk';
import { chipDisabled, chipState } from '@src/components/footer/BrowserChip';

const session = { browser: 'canary:chrome_debug-default', name: 'Chrome debug', kind: 'chrome_debug', source: 'selected', worker: 'claude', asked: '', reason: '' } as const;
const base: BrowserStatus = { selected: session.browser, session, browsers: [], last_use: null };
const now = Date.parse('2026-11-15T12:00:00Z');
const use = (family: string, secondsAgo: number, failed = false) => ({
  family,
  tool: 'navigate',
  url: 'https://example.com',
  at: new Date(now - secondsAgo * 1000).toISOString(),
  failed,
});

describe('chipState', () => {
  it('idle with no call', () => expect(chipState(base, now)).toBe('idle'));
  it('live right after a call on its own browser', () => expect(chipState({ ...base, last_use: use('chrome_debug', 3) }, now)).toBe('live'));
  it('idle after a while', () => expect(chipState({ ...base, last_use: use('chrome_debug', 60) }, now)).toBe('idle'));
  it('dropped when the last call on its browser failed', () =>
    expect(chipState({ ...base, session: { ...session, kind: 'extension' }, last_use: use('extension', 3, true) }, now)).toBe('dropped'));
  it('a session with no browser is never lit', () =>
    expect(chipState({ ...base, session: { ...session, browser: '', kind: '', source: 'none', reason: 'nothing_selected' }, last_use: use('', 3) }, now)).toBe('idle'));
  it('a call on another browser does not light it', () =>
    expect(chipState({ ...base, last_use: use('playwright', 3) }, now)).toBe('idle'));
});

describe('chipDisabled', () => {
  const none = { ...session, browser: '', kind: '', source: 'none', reason: 'control_off' } as const;
  it('off, and nothing gave the session a browser: the disabled icon', () => expect(chipDisabled({ ...base, control: false, session: none })).toBe(true));
  it('off, but the session was given a browser by name: its icon', () => expect(chipDisabled({ ...base, control: false })).toBe(false));
  it('on, or an older backend that does not say', () => expect([chipDisabled({ ...base, control: true }), chipDisabled(base)]).toEqual([false, false]));
});

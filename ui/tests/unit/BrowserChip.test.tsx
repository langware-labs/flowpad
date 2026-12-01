import { describe, expect, it } from 'vitest';
import type { BrowserStatus } from '@sdk';
import { chipState } from '@src/components/footer/BrowserChip';

const base: BrowserStatus = {
  setting: 'agent',
  pick: '',
  effective: 'agent',
  effective_browser: '',
  source: 'default',
  requested: '',
  worker: 'claude',
  browsers: [],
  last_use: null,
};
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
  it('live right after a call on its own browser', () => expect(chipState({ ...base, last_use: use('agent', 3) }, now)).toBe('live'));
  it('idle after a while', () => expect(chipState({ ...base, last_use: use('agent', 60) }, now)).toBe('idle'));
  it('dropped when the last call on the extension failed', () =>
    expect(chipState({ ...base, effective: 'extension', last_use: use('extension', 3, true) }, now)).toBe('dropped'));
  it('a call on another browser does not light it', () =>
    expect(chipState({ ...base, last_use: use('playwright', 3) }, now)).toBe('idle'));
});

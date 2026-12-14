// A terminal's scrollback is the "Terminal scrollback lines" setting, kept to 1,000–100,000.
import { instancePreferences, PREF_REGISTRY, PrefKey } from '@sdk';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DEFAULT_SCROLLBACK_LINES, terminalScrollback } from '@src/components/terminal/interactive-terminal/terminalScrollback';

const setting = (value: unknown) =>
  vi.spyOn(instancePreferences, 'get').mockImplementation((key) => (key === PrefKey.SCROLLBACK_LINES ? value : undefined));

afterEach(() => vi.restoreAllMocks());

describe('terminalScrollback', () => {
  it('is the registry default when nothing is stored', () => {
    expect(DEFAULT_SCROLLBACK_LINES).toBe(PREF_REGISTRY[PrefKey.SCROLLBACK_LINES].defaultValue);
    expect(terminalScrollback()).toBe(10_000);
  });

  it('reads the setting', () => {
    setting(25_000);
    expect(terminalScrollback()).toBe(25_000);
  });

  it('keeps a junk or extreme value to a sane range', () => {
    setting('abc');
    expect(terminalScrollback()).toBe(DEFAULT_SCROLLBACK_LINES);
    setting(10);
    expect(terminalScrollback()).toBe(1_000);
    setting(5_000_000);
    expect(terminalScrollback()).toBe(100_000);
  });
});

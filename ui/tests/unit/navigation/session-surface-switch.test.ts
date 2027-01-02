/**
 * "Switch to chat / terminal / Vibe" moves ONE session between its three surfaces
 * with the footer's own switch: the same tab (the session's dock), the requested
 * mode, marked as a switch so it is recorded.
 */
import { readdirSync, readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { describe, expect, it, vi } from 'vitest';
import { AgenticProcess, tabManager } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { NavigationActions } from '@src/navigation/NavigationActions';
import { ViewMode } from '@src/contexts/view-mode-context';

const ID = 'aaaa1111-1111-4111-8111-111111111111';

function switchFrom(fromUrl: string, mode: ViewMode): { url: string; state: unknown } {
  NavigationActions.resetPendingNavigationForTests();
  window.history.pushState({}, '', fromUrl);
  const navigate = vi.fn();
  new NavigationActions(navigate).switchSessionSurface(ID, mode);
  return { url: String(navigate.mock.calls[0][0]), state: navigate.mock.calls[0][1]?.state };
}

describe('session surface switch', () => {
  it('terminal → chat: the session dock in Chat, marked as a switch', () => {
    const { url, state } = switchFrom(`/dock/shell/agentic_process-${ID}?viewMode=advanced`, ViewMode.Standard);
    expect(url).toContain(`/dock/shell/agentic_process-${ID}`);
    expect(url).toContain('viewMode=standard');
    expect(state).toBeTruthy();
  });

  it('chat → Vibe: the Vibe host dock', () => {
    const { url } = switchFrom(`/dock/shell/agentic_process-${ID}?viewMode=standard`, ViewMode.Vibe);
    expect(url).toContain(`/dock/vibe/agentic_process-${ID}`);
  });

  it('Vibe → terminal, from a child the workspace shows', () => {
    const { url } = switchFrom(
      `/dock/editor/notes.md?viewMode=vibe&host=agentic_process-${ID}`,
      ViewMode.Advanced,
    );
    expect(url).toContain(`/dock/shell/agentic_process-${ID}`);
    expect(url).toContain('viewMode=advanced');
    expect(url).not.toContain('host=');
  });
});

describe('Vibe in and out is one pair of calls', () => {
  const VIBE = `/dock/vibe/agentic_process-${ID}`;
  const act = (fromUrl: string, run: (nav: NavigationActions) => unknown): string => {
    NavigationActions.resetPendingNavigationForTests();
    window.history.pushState({}, '', fromUrl);
    const navigate = vi.fn();
    void run(new NavigationActions(navigate));
    return String(navigate.mock.calls[0][0]);
  };

  it('enterVibe: the session becomes its Vibe host tab', () => {
    expect(act(`/dock/shell/agentic_process-${ID}?viewMode=advanced`, (nav) => nav.enterVibe({ processId: ID }))).toContain(VIBE);
    expect(DockPointer.forVibeSession(ID).toUrl()).toContain(VIBE);
  });

  it.each([
    [false, 'advanced'],
    [true, 'standard'],
  ])('exitVibe: back to the tab the session runs as (headless=%s → %s)', (isHeadless, mode) => {
    const cached = vi.spyOn(AgenticProcess, 'getByIdFromCache').mockReturnValue({ isHeadless } as never);
    const url = act(VIBE, (nav) => nav.exitVibe(ID));
    cached.mockRestore();
    expect(url).toContain(`/dock/shell/agentic_process-${ID}`);
    expect(url).toContain(`viewMode=${mode}`);
  });

  it('from a page: its own session goes in, and the Vibe it is in is left — from a nested tab too', () => {
    expect(act(`/dock/shell/agentic_process-${ID}?viewMode=advanced`, (nav) => nav.enterVibeHere())).toContain(VIBE);
    const cached = vi.spyOn(AgenticProcess, 'getByIdFromCache').mockReturnValue({ isHeadless: true } as never);
    const nested = `/dock/editor/notes.md?viewMode=vibe&host=agentic_process-${ID}`;
    const url = act(nested, (nav) => expect(nav.exitVibeHere()).toBe(true));
    cached.mockRestore();
    expect(url).toContain(`/dock/shell/agentic_process-${ID}`);
    expect(url).toContain('viewMode=standard');
    // In no Vibe there is nothing to leave: the caller opens what it would anyway.
    NavigationActions.resetPendingNavigationForTests();
    window.history.pushState({}, '', '/dock/editor/notes.md?viewMode=standard');
    const navigate = vi.fn();
    expect(new NavigationActions(navigate).exitVibeHere()).toBe(false);
    expect(navigate).not.toHaveBeenCalled();
  });

  it('no call site spells a session\'s Vibe address itself', () => {
    const SRC = resolve(__dirname, '../../../src');
    const files = (dir: string): string[] =>
      readdirSync(dir, { withFileTypes: true }).flatMap((e) =>
        e.isDirectory() ? files(join(dir, e.name)) : /\.tsx?$/.test(e.name) ? [join(dir, e.name)] : [],
      );
    // A session's Vibe address, the Vibe home, a tab nested in a Vibe: each is spelled once,
    // in `DockPointer` / `NavigationActions`. Anything else that states the Vibe mode builds one by hand.
    const spelled = /openShellProcess\([^)]*ViewMode\.Vibe|viewMode: ViewMode\.Vibe|withViewMode\((ViewMode\.Vibe|VIBE_MODE)\)/;
    const OWNERS = ['navigation/DockPointer.ts', 'navigation/NavigationActions.ts'];
    const offenders = files(SRC).filter(
      (f) => !OWNERS.some((o) => f.endsWith(o)) && spelled.test(readFileSync(f, 'utf-8').replace(/^\s*(\/\/|\*).*$/gm, '')),
    );
    expect(offenders.map((f) => f.slice(SRC.length + 1))).toEqual([]);
  });

  it('openFromSession: an item opened from inside a chat follows that session\'s vibe_mode', async () => {
    const from = `/dock/shell/agentic_process-${ID}?viewMode=advanced`;
    const file = DockPointer.forFile('/ws/notes.md');
    const open = async (mode: 'auto' | 'on' | 'off') => {
      vi.spyOn(tabManager, 'sessionVibeMode').mockReturnValue(mode);
      NavigationActions.resetPendingNavigationForTests();
      window.history.pushState({}, '', from);
      const navigate = vi.fn();
      await new NavigationActions(navigate).openFromSession(ID, file); // a file's owner is looked up first
      return String(navigate.mock.calls[0][0]);
    };
    // auto: inside the session's Vibe, which is what makes its tab a Vibe tab.
    expect(await open('auto')).toContain(`host=agentic_process-${ID}`);
    // off (and on, whose own strip already nests it): the plain address, as before.
    expect(await open('off')).not.toContain('host=');
    expect(await open('on')).not.toContain('host=');
  });
});

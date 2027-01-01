import { describe, expect, it } from 'vitest';
import type { TransportWait } from '@sdk/process/transport/transport-machine';
import type { SessionSurface } from '@src/contexts/view-mode-context';
import { sessionPane, type SessionPaneInput } from '@src/navigation/session-pane';

const pane = (over: Partial<SessionPaneInput> = {}) =>
  sessionPane({ surface: 'chat', embedded: false, hasProcess: true, headless: false, switchWait: null, ...over });

describe('sessionPane — the pane a session tab shows', () => {
  it('the chat surface shows the chat, whatever transport the session is still on', () => {
    expect(pane()).toBe('chat');
    expect(pane({ headless: true })).toBe('chat');
  });

  it('a waiting switch keeps the terminal up', () => {
    expect(pane({ switchWait: 'busy' })).toBe('terminal');
    expect(pane({ switchWait: 'background' })).toBe('terminal');
  });

  it('any other surface follows the transport the session is on', () => {
    for (const surface of ['terminal', 'vibe'] as const) {
      expect(pane({ surface })).toBe('terminal');
      expect(pane({ surface, headless: true })).toBe('chat');
      expect(pane({ surface, headless: true, switchWait: 'busy' })).toBe('chat');
    }
  });

  it('never shows a chat in an embedded terminal or a shell-only tab', () => {
    const surfaces: SessionSurface[] = ['vibe', 'chat', 'terminal'];
    const waits: Array<TransportWait | null> = [null, 'busy', 'background', 'switching'];
    const flags = [false, true];
    for (const surface of surfaces)
      for (const switchWait of waits)
        for (const embedded of flags)
          for (const hasProcess of flags)
            for (const headless of flags) {
              const input = { surface, switchWait, embedded, hasProcess, headless };
              const shown = sessionPane(input);
              if (embedded || !hasProcess) expect(shown, JSON.stringify(input)).toBe('terminal');
            }
  });
});

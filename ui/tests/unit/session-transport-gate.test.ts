import { acceptsPrompt, SessionStatus } from '@sdk';
import { describe, expect, it } from 'vitest';

// The chat⇄terminal switch may only be used while the agent is awaiting the
// user's input — a mid-turn switchMode is 409'd by the backend. The gate is
// `acceptsPrompt`: ready / waiting / a failed turn, or a headless-idle chat
// session (closed between per-turn workers with a live session_id). `working`
// never accepts, so enabling on it can never hit the backend's busy 409.

describe('acceptsPrompt — the "your turn" transport gate', () => {
  it('is true for a ready, waiting or turn-failed session', () => {
    for (const status of ['ready', 'ready.done', 'waiting.question', 'error.turn.limit']) {
      expect(acceptsPrompt({ status })).toBe(true);
    }
  });

  it('is true for a headless-idle session (chat transport, closed, live session_id)', () => {
    // RCA #12a: switching terminal→chat kills the per-turn PTY and lands the
    // process closed with its session_id preserved. The switch must stay
    // enabled so the user can switch back without first sending a message.
    expect(acceptsPrompt({ status: SessionStatus.CLOSED, pty_mode: false, session_id: 'sess-abc' })).toBe(true);
  });

  it('is false while working and for states with no live session', () => {
    expect(acceptsPrompt({ status: SessionStatus.WORKING, session_id: 'sess-abc' })).toBe(false);
    // A closed PTY (interactive transport) is not headless-idle.
    expect(acceptsPrompt({ status: SessionStatus.CLOSED, pty_mode: true, session_id: 'sess-abc' })).toBe(false);
    for (const status of [SessionStatus.STARTING, SessionStatus.CLOSING, SessionStatus.CLOSED, SessionStatus.ERROR_CRASHED]) {
      expect(acceptsPrompt({ status })).toBe(false);
    }
    expect(acceptsPrompt({})).toBe(false);
  });
});

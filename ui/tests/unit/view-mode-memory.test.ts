import { savedSessionMode, Tab } from '@sdk';
import { describe, expect, it } from 'vitest';

describe('session layout authority', () => {
  it('a stale process cache cannot override an explicit exit', () => {
    const stale = { last_mode: 'vibe', pty_mode: false };
    expect(savedSessionMode({ vibe_mode: 'off', session_mode: 'advanced' }, stale)).toBe('advanced');
    expect(savedSessionMode({ vibe_mode: 'off' }, stale)).toBe('standard');
    expect(savedSessionMode(null, stale)).toBe('vibe');
  });

  it('a late tab snapshot cannot undo an acknowledged switch', () => {
    const id = 'f1919d38-bc44-443f-aa63-798b00fec385';
    const [tab] = Tab.fromResponse([{ id, pointer: 'vibe|p', session_mode: 'vibe', vibe_mode: 'on', workspace_revision: 2 }]);
    Tab.fromResponse([{ id, pointer: 'shell|p', session_mode: 'standard', vibe_mode: 'off', workspace_revision: 1 }]);
    expect(tab).toMatchObject({ pointer: 'vibe|p', session_mode: 'vibe', vibe_mode: 'on', workspace_revision: 2 });
  });
});

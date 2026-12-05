import { describe, expect, it } from 'vitest';
import { DockPointer } from '@src/navigation/DockPointer';
import { DockLayout } from '@src/navigation/dock-layout';
import { onScreenSession } from '@src/navigation/on-screen-session';

const PROC = 'dddddddd-dddd-4ddd-8ddd-dddddddddddd';
const HOST = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee';
const shell = DockPointer.fromUrl(`/dock/shell/agentic_process-${PROC}`);
const panels = (entries: Array<[string, boolean]> = []) => new Map(entries);

const session = (over: Partial<Parameters<typeof onScreenSession>[0]> = {}) =>
  onScreenSession({ dock: shell, layout: DockLayout.CONTENT, vibeProcessId: null, activePanels: panels(), ...over });

describe('onScreenSession — the one session whose transport follows the mode', () => {
  it('a session tab is on screen once its terminal panel is the active one', () => {
    expect(session()).toBeNull();
    expect(session({ activePanels: panels([[HOST, true]]) })).toBeNull();
  });

  it('is held while that panel is still starting it', () => {
    expect(session({ activePanels: panels([[PROC, false]]) })).toEqual({ processId: PROC, held: true });
    expect(session({ activePanels: panels([[PROC, true]]) })).toEqual({ processId: PROC, held: false });
  });

  it('a workspace shows its host session, never held, whatever panel is active', () => {
    for (const layout of [DockLayout.VIBE_WORKSPACE, DockLayout.ASSET_WORKSPACE]) {
      const shown = session({ layout, vibeProcessId: HOST, activePanels: panels([[PROC, false]]) });
      expect(shown, layout).toEqual({ processId: HOST, held: false });
      expect(session({ layout }), layout).toBeNull();
    }
  });

  it('nothing else is a session: the home, a plain shell, a page that is not a session view', () => {
    const active = panels([[PROC, true]]);
    expect(session({ layout: DockLayout.VIBE_NEW_CHAT, vibeProcessId: HOST, activePanels: active })).toBeNull();
    expect(session({ dock: null, activePanels: active })).toBeNull();
    expect(session({ dock: DockPointer.fromUrl('/dock/shell/shell-1'), activePanels: active })).toBeNull();
    expect(session({ dock: DockPointer.fromUrl('/dock/hub/home'), activePanels: active })).toBeNull();
  });
});

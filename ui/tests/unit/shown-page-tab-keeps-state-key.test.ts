// A form on a page an agent showed answers that agent's session only while the tab keeps the page's key.
import { Tab } from '@sdk';
import { describe, expect, it } from 'vitest';
import { STATE_KEY_PARAM } from '@src/navigation/DockPointer';
import { dockForDisplayTarget } from '@src/navigation/display-target-pointer';
import { placeDockInProject } from '@src/navigation/present-dock-tab';

describe('a shown page keeps its session key on its tab', () => {
  it('the tab reopens the page with the key it was shown with', () => {
    // What `on_show` broadcasts for a file target (`navigate.with_state_key`).
    const shown = dockForDisplayTarget({ kind: 'vfs', path: '/tmp/questions.mcp.html', state_key: 'session-minted-key' });
    expect(shown?.options?.[STATE_KEY_PARAM]).toBe('session-minted-key');

    // `presentDockTab` stores this, and a chip click reopens what was stored.
    const stored = placeDockInProject(shown!, 'p1').toJSON();
    const reopened = new Tab({ id: '6f1c2a54-9d3e-4b7a-8c21-5e0d9a7b3c11', pointer: stored! }).dockPointer;

    expect(reopened?.options?.[STATE_KEY_PARAM]).toBe('session-minted-key');
  });
});

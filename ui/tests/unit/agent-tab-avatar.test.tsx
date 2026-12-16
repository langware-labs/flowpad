/**
 * A session launched AS an agent shows that agent's avatar on its tab chip; any
 * other session keeps its provider glyph. A Vibe tab falls back to the shown
 * app's icon, then to the Vibe glyph.
 */
import { render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Agent, Tab, WebApp, type TypeId } from '@sdk';

const h = vi.hoisted(() => ({ deploymentId: null as string | null, agent: null as unknown, app: null as unknown }));

vi.mock('@src/hooks/entity-hooks', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useEntity: (typeId: TypeId | null) => {
    if (typeId?.type === 'micro_app') return { data: h.app };
    if (typeId?.type !== 'agentic_process') return { data: null };
    const displayStack = h.app ? [{ kind: 'app', micro_app_id: APP }] : [];
    return { data: { deployment_id: h.deploymentId, displayStack } };
  },
}));
vi.mock('@src/hooks/use-launching-agent', () => ({
  useLaunchingAgent: (deploymentId: string | null) => (deploymentId ? h.agent : null),
}));

import { tabItem } from '@src/tabs/tab-row-item';

const PROC = '6f1c2b3a-1111-4111-8111-111111111111';
const APP = '6f1c2b3a-2222-4222-8222-222222222222';
const agent = (avatar?: string) =>
  new Agent({ id: '7e1b3386-0f22-4950-87dc-fd754a4a1545', name: 'helper', avatar } as never);
const app = (icon?: string) => new WebApp({ id: APP, name: 'desk', icon } as never);
const chip = (viewType = 'shell') =>
  tabItem(
    new Tab({
      id: '00000000-0000-4000-8000-0000000000aa',
      pointer: JSON.stringify({ viewType, pointer: `agentic_process-${PROC}` }),
      target_type: 'agentic_process',
      target_id: PROC,
      icon_key: 'claude',
      name: 'Claude Code tab',
      visible: true,
    } as never),
  );

afterEach(() => {
  h.deploymentId = null;
  h.agent = null;
  h.app = null;
});

describe('session tab icon', () => {
  it("shows the agent's avatar when the session was launched as an agent", () => {
    h.deploymentId = 'dep-1';
    h.agent = agent('🦊');
    render(<>{chip().icon}</>);
    expect(screen.getByTestId('tab-agent-avatar')).toBeTruthy();
    expect(document.querySelector('[data-provider]')).toBeNull();
  });

  it('keeps the provider glyph for a plain session', () => {
    render(<>{chip().icon}</>);
    expect(screen.queryByTestId('tab-agent-avatar')).toBeNull();
    expect(document.querySelector('[data-provider="claude"]')).not.toBeNull();
  });

  it("a Vibe tab shows its agent's own avatar, before the shown app's icon", () => {
    h.deploymentId = 'dep-1';
    h.agent = agent('🦊');
    h.app = app('🍋');
    render(<>{chip('vibe').icon}</>);
    expect(screen.getByTestId('tab-agent-avatar').textContent).toBe('🦊');
  });

  it('a Vibe tab shows the icon of the app on its display', () => {
    h.app = app('🍋');
    render(<>{chip('vibe').icon}</>);
    expect(screen.getByText('🍋')).toBeTruthy();
    expect(screen.queryByTestId('tab-vibe-icon')).toBeNull();
  });

  it('a Vibe tab keeps the Vibe glyph when neither has an icon', () => {
    h.deploymentId = 'dep-1';
    h.agent = agent();
    h.app = app();
    render(<>{chip('vibe').icon}</>);
    expect(screen.getByTestId('tab-vibe-icon')).toBeTruthy();
  });
});

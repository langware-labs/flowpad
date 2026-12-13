/**
 * The agent card under the chat turn that built an agent. It must show in the
 * vibe chat, where the "files touched" chip row is off, and only for a CREATED
 * `agent.json`.
 */
import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { FlowData, FlowElementTypes } from '@sdk';
import type { TurnGroup } from '@src/components/floating-chat/groupTurnEvents';

const agent = { displayName: 'morning-brief', description: 'Sends you a morning brief.', enabled: true, id: 'a1' };
vi.mock('@src/hooks/use-entity-by-path', () => ({ useEntityByPath: () => ({ entity: agent }) }));
vi.mock('@src/components/assets/editor/agent-profile/use-agent-places', () => ({
  useAgentPlaces: () => ({ places: [] }),
  isPublicPlace: () => false,
}));
vi.mock('@src/components/agents/use-agent-launcher', () => ({
  useAgentLauncher: () => ({ launch: vi.fn(), busyId: null }),
}));
vi.mock('@src/components/agents/AgentAvatar', () => ({ AgentAvatar: () => <div /> }));
vi.mock('@src/components/entity-execution-panel/execution-message/execution-message', () => ({
  default: () => <div />,
}));

import { TurnGroupsList } from '@src/components/entity-execution-panel/TurnGroupsList';

let seq = 0;
function turn(kind: 'file_write' | 'file_edit', path: string): TurnGroup[] {
  const msg = (content: string, role: 'user' | 'assistant'): TurnGroup => ({
    kind: 'message',
    index: seq++,
    flowData: new FlowData(role === 'user' ? FlowElementTypes.USER_MESSAGE : FlowElementTypes.CHAT, content, {
      i: String(seq++),
      t: '2026-12-07T10:00:00Z',
      'data-type': 'string',
      role,
    }),
  });
  const fd = new FlowData(FlowElementTypes.TOOL_CALL, JSON.stringify({ tool_call_id: `tu-${seq}`, args: {} }), {
    i: String(seq++),
    t: '2026-12-07T10:00:00Z',
    'data-type': 'object',
    subtype: kind,
  });
  fd.processEntry = { transcript_entry: { kind, path } };
  return [msg('build it', 'user'), { kind: 'dense', index: seq++, events: [fd] }, msg('done', 'assistant')];
}

const renderVibe = (groups: TurnGroup[]) =>
  render(
    <MemoryRouter>
      <TurnGroupsList groups={groups} />
    </MemoryRouter>,
  );

afterEach(cleanup);

describe('BuiltAgentCard', () => {
  it('shows under a turn that created agent.json, with the file chips off', () => {
    renderVibe(turn('file_write', '/repo/agents/morning-brief/agent.json'));

    const card = screen.getByTestId('built-agent-card');
    expect(card.textContent).toContain('morning-brief');
    expect(screen.getByTestId('built-agent-card-status').textContent).toBe('Agent · Not deployed yet');
    expect(card.textContent).toContain('Sends you a morning brief.');
    expect(screen.getByTestId('built-agent-card-open').textContent).toBe('Open morning-brief');
    expect(screen.getByTestId('built-agent-card-chat')).not.toBeNull();
    expect(screen.queryByTestId('turn-files')).toBeNull();
  });

  it('does not show for an edit to an existing agent.json', () => {
    renderVibe(turn('file_edit', '/repo/agents/morning-brief/agent.json'));

    expect(screen.queryByTestId('built-agent-card')).toBeNull();
  });
});

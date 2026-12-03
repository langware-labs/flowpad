import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@sdk', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@sdk')>()),
  createHelpDeskAgent: vi.fn(() => Promise.resolve({ agent_id: 'a1' })),
}));

import { createHelpDeskAgent, HelpDeskAgentSide } from '@sdk';
import { FirstAgentCard } from '@src/pages/hub-home/first-agent/FirstAgentCard';

const DESK = 'd0d0d0d0-0000-4000-8000-000000000001';
const launched = () => vi.mocked(createHelpDeskAgent).mock.calls.map(([agent]) => agent);

function open({ side = HelpDeskAgentSide.CUSTOMER, hasTeamAgent = false } = {}) {
  const teamEmails = ['team@acme.test'];
  const desk = { id: DESK, name: 'Acme Support', side, hasTeamAgent, teamEmails, onSettled: vi.fn(), onDone: vi.fn() };
  render(<FirstAgentCard desk={desk} />);
  return desk;
}

async function launch(count: number) {
  fireEvent.click(screen.getByTestId('desk-agent-launch'));
  await waitFor(() => expect(createHelpDeskAgent).toHaveBeenCalledTimes(count));
}

describe('FirstAgentCard on a help desk', () => {
  beforeEach(() => vi.mocked(createHelpDeskAgent).mockClear());
  afterEach(cleanup);

  it('starts at the instructions with the desk as its channel, then launches the support agent and goes on to the team agent', async () => {
    const desk = open();
    expect(screen.getByTestId('first-agent-crumbs')).toHaveTextContent('Help desk · Acme Support');
    expect(screen.getByTestId('desk-agent-role-customer')).toBeChecked();
    expect(screen.getByTestId('desk-agent-role-team')).toBeDisabled(); // the desk's other agent has its own row
    fireEvent.click(screen.getByTestId('desk-agent-next'));
    expect(screen.getByText('Where does it reach customers?')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('desk-agent-email'));
    await launch(1);

    expect(launched()[0]).toMatchObject({ desk_project_id: DESK, side: 'customer', instructions: '', email: true });
    expect(await screen.findByTestId('desk-agent-role-team')).toBeChecked();
    expect(desk.onDone).not.toHaveBeenCalled();
    expect(desk.onSettled).toHaveBeenCalledTimes(1);
  });

  it('the team agent emails its report only to an address it was given, with the permissions chosen', async () => {
    const desk = open({ side: HelpDeskAgentSide.TEAM });
    fireEvent.change(screen.getByTestId('desk-agent-instructions'), { target: { value: 'Run /rca.' } });
    fireEvent.click(screen.getByTestId('desk-agent-next'));
    expect(screen.getByText('Where does it talk to the team?')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('desk-agent-email'));
    expect(screen.getByTestId('desk-agent-launch')).toBeDisabled();
    fireEvent.change(screen.getByTestId('desk-agent-team-email'), { target: { value: 'team@acme.test' } });
    fireEvent.click(screen.getByTestId('desk-agent-auto-mode'));
    await launch(1);

    expect(launched()[0]).toMatchObject({
      side: 'team',
      instructions: 'Run /rca.',
      permissions: 'auto',
      email: true,
      team_email: 'team@acme.test',
    });
    await waitFor(() => expect(desk.onDone).toHaveBeenCalledTimes(1));
  });

  it('a failed launch still reads the desk again, since the agent may already exist', async () => {
    vi.mocked(createHelpDeskAgent).mockRejectedValueOnce(new Error('was made, but its deploy failed'));
    const desk = open({ hasTeamAgent: true });
    fireEvent.click(screen.getByTestId('desk-agent-next'));
    await launch(1);
    await waitFor(() => expect(desk.onSettled).toHaveBeenCalledTimes(1));
    expect(desk.onDone).not.toHaveBeenCalled();
  });
});

/** Changing a credential asks which machines get it, also those deployed after Settings was opened. */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

vi.mock('@src/notifications', () => ({ notify: { error: vi.fn(), warning: vi.fn() } }));

import { Agent } from '@sdk';
import { AgentEnvironment } from '@src/components/assets/editor/agent-profile/AgentEnvironment';
import { TooltipProvider } from '@src/components/ui/tooltip';

afterEach(cleanup);

it('asks about a machine deployed since the page opened', async () => {
  const agent = new Agent({ id: '33333333-3333-4333-8333-333333333333', name: 'crm' });
  const deployments = vi.spyOn(agent, 'deployments').mockResolvedValue([]);
  const secrets = {
    project: { id: 'p1', setSecret: vi.fn().mockResolvedValue(undefined) },
    rows: [{ name: 'stripe', vars: ['STRIPE_KEY'], status: 'set' }],
    setNames: new Set(['STRIPE_KEY']),
    reload: vi.fn().mockResolvedValue(undefined),
  };
  render(
    <TooltipProvider>
      <AgentEnvironment agent={agent} secrets={secrets as never} />
    </TooltipProvider>,
  );
  await waitFor(() => expect(deployments).toHaveBeenCalledTimes(1));

  deployments.mockResolvedValue([
    { isLocal: false, secretsInventory: () => Promise.resolve({ secrets: [], authorizations: [] }) } as never,
  ]);
  fireEvent.click(screen.getByTestId('agent-env-set-stripe'));
  fireEvent.change(screen.getByTestId('agent-env-value-STRIPE_KEY'), { target: { value: 'new' } });
  fireEvent.click(screen.getByTestId('agent-env-save-stripe'));

  expect(await screen.findByRole('dialog')).toHaveTextContent('Which machines get it?');
});

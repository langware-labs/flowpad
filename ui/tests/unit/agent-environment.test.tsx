/** Changing or adding a credential asks which machines get it, and a value the project holds is never replaced unasked. */
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

vi.mock('@src/notifications', () => ({ notify: { error: vi.fn(), warning: vi.fn() } }));

import { Agent, AgentMode, credentialsService, Project } from '@sdk';
import { AgentEnvironment } from '@src/components/assets/editor/agent-profile/AgentEnvironment';
import { useAgentSecrets } from '@src/components/assets/editor/agent-profile/use-agent-secrets';
import { TooltipProvider } from '@src/components/ui/tooltip';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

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

it('a variable the project already holds is used as it is, or replaced only when the person says so', async () => {
  const agent = new Agent({ id: '33333333-3333-4333-8333-333333333333', name: 'crm' });
  const update = vi.fn().mockResolvedValue({});
  const inventory = () => Promise.resolve({ secrets: [], authorizations: [] });
  const machine = { isLocal: false, computeNodeId: 'n1', secretsInventory: inventory, update };
  const ofEach = { ...machine, name: 'crm-each', computeNodeId: null, agent_mode: AgentMode.Private };
  vi.spyOn(agent, 'deployments').mockResolvedValue([machine, { ...machine }, ofEach] as never);
  vi.spyOn(credentialsService, 'status').mockResolvedValue({
    credentials: [{ name: 'stripe', scope: 'project', vars: [{ env_var: 'STRIPE_KEY' }] }],
  } as never);
  const setSecret = vi.fn().mockResolvedValue(undefined);
  const credentialsChanged = vi.fn().mockResolvedValue(undefined);
  const secrets = {
    project: { id: 'p1', setSecret, credentialsChanged, secretNames: () => Promise.resolve(['STRIPE_KEY']) },
    rows: [],
    setNames: new Set(),
    reload: vi.fn().mockResolvedValue(undefined),
  };
  const onRequire = vi.fn().mockResolvedValue(true);
  render(
    <TooltipProvider>
      <AgentEnvironment agent={agent} secrets={secrets as never} onRequire={onRequire} />
    </TooltipProvider>,
  );
  const type = () => {
    fireEvent.click(screen.getByTestId('agent-env-add'));
    fireEvent.change(screen.getByTestId('agent-env-add-name'), { target: { value: 'STRIPE_KEY' } });
    fireEvent.change(screen.getByTestId('agent-env-add-value'), { target: { value: 'mine' } });
    fireEvent.click(screen.getByTestId('agent-env-add-save'));
  };
  type();
  expect(await screen.findByTestId('agent-env-add-held')).toHaveTextContent('already has a value for STRIPE_KEY');
  expect(onRequire).not.toHaveBeenCalled();

  fireEvent.click(screen.getByTestId('agent-env-add-use'));
  // Its machines run without it: they are offered, though the variable was not in the list before.
  expect(await screen.findByTestId('agent-env-machines-dialog')).toHaveTextContent('Which machines get it?');
  expect(screen.getByTestId('agent-env-update-all')).toHaveTextContent('Update all machines (2)');
  // Not the private deployment's: its people keep the machines they have, which is said.
  expect(screen.getByRole('dialog')).toHaveTextContent('their own machine of crm-each keep it without this variable');
  expect(onRequire).toHaveBeenCalledWith({ name: 'stripe', vars: ['STRIPE_KEY'] });
  expect(setSecret).not.toHaveBeenCalled();

  // A machine takes the variable with the agent's new version, published once for both.
  fireEvent.click(screen.getByTestId('agent-env-update-all'));
  await waitFor(() => expect(screen.queryByTestId('agent-env-machines-dialog')).toBeNull());
  expect(update.mock.calls).toEqual([[{ publish: true, commitChanges: true, now: true }], [{ now: true }]]);
  type();
  fireEvent.click(await screen.findByTestId('agent-env-add-replace'));
  await waitFor(() => expect(setSecret).toHaveBeenCalledWith('STRIPE_KEY', 'mine', true));
});

it('only private deployments: adding a variable says who stays without it, with nothing to choose', async () => {
  const agent = new Agent({ id: '33333333-3333-4333-8333-333333333333', name: 'crm' });
  vi.spyOn(agent, 'deployments').mockResolvedValue([
    { name: 'crm-each', isLocal: false, computeNodeId: null, agent_mode: AgentMode.Private },
  ] as never);
  vi.spyOn(credentialsService, 'status').mockResolvedValue({ credentials: [] } as never);
  vi.spyOn(credentialsService, 'save').mockResolvedValue(undefined as never);
  const project = { id: 'p1', setSecret: vi.fn(), secretNames: () => Promise.resolve([]) };
  const secrets = { project, rows: [], setNames: new Set(), reload: vi.fn().mockResolvedValue(undefined) };
  render(
    <TooltipProvider>
      <AgentEnvironment agent={agent} secrets={secrets as never} onRequire={() => Promise.resolve(true)} />
    </TooltipProvider>,
  );
  fireEvent.click(screen.getByTestId('agent-env-add'));
  fireEvent.change(screen.getByTestId('agent-env-add-name'), { target: { value: 'STRIPE_KEY' } });
  fireEvent.change(screen.getByTestId('agent-env-add-value'), { target: { value: 'mine' } });
  fireEvent.click(screen.getByTestId('agent-env-add-save'));
  expect(await screen.findByRole('dialog')).toHaveTextContent('crm-each keep it without this variable');
  expect(screen.queryByTestId('agent-env-update-all')).toBeNull();
});

it('a read asked for before the variable was added does not take its row away', async () => {
  vi.spyOn(Project.prototype, 'secretNames').mockResolvedValue(['STRIPE_KEY']);
  vi.spyOn(credentialsService, 'status').mockResolvedValue({
    credentials: [{ name: 'stripe', scope: 'project', vars: [{ env_var: 'STRIPE_KEY' }] }],
  } as never);
  // Worked out now, not the row's own list, which is empty until the agent is published.
  const agent = (needs: object[]) => {
    const of = new Agent({
      id: '33333333-3333-4333-8333-333333333333',
      project_id: '44444444-4444-4444-8444-444444444444',
      updated_date: `2026-12-24T10:00:0${needs.length}Z`,
    } as never);
    vi.spyOn(of, 'currentRequirements').mockResolvedValue(needs as never);
    return of;
  };
  const { result, rerender } = renderHook((props: { agent: Agent }) => useAgentSecrets(props.agent), {
    initialProps: { agent: agent([]) },
  });
  const { reload } = result.current;
  rerender({ agent: agent([{ kind: 'credential', name: 'stripe', vars: ['STRIPE_KEY'] }]) });
  await waitFor(() => expect(result.current.rows).toHaveLength(1));
  await act(() => reload());
  expect(result.current.rows).toHaveLength(1);
});

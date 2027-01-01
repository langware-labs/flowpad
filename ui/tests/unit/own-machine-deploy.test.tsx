/** "Your own machine": a refused or failed deploy is retried on the same approved machine. */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Agent, ComputeNode, Deployment, MoveSharing, Project } from '@sdk';

vi.mock('@src/components/hub/AddMachineDialog', () => ({
  AddMachineDialog: ({ open, onApproved }: { open: boolean; onApproved: (id: string) => void }) =>
    open ? <button onClick={() => onApproved('node-1')}>approve</button> : null,
}));
const machines = vi.hoisted(() => ({ list: [] as unknown[], remove: vi.fn() }));
vi.mock('@src/hooks/use-sandboxes', async (real) => ({
  ...(await real<typeof import('@src/hooks/use-sandboxes')>()),
  useSandboxes: () => ({ sandboxes: machines.list, deleteSandbox: machines.remove, deletingIds: new Set() }),
}));
const ALLOCATION = { source: 'llm_endpoint-88888888-8888-4888-8888-888888888888', model: 'claude-sonnet-4-6' };
vi.mock('@src/components/assets/editor/agent-profile/TokenAllocationField', async (real) => ({
  ...(await real<object>()),
  TokenAllocationField: ({ onChange }: { onChange: (v: typeof ALLOCATION) => void }) => (
    <button onClick={() => onChange(ALLOCATION)}>allocate</button>
  ),
  useTokenAllocationProblem: () => '',
}));
const roster = vi.hoisted(() => ({ read: vi.fn(() => Promise.resolve([] as object[])) }));
vi.mock('@sdk', async (real) => ({ ...(await real<object>()), getMembers: roster.read }));
const deployActivity = vi.hoisted(() => ({ spec: null as object | null }));
vi.mock('@src/store/activity-store', () => ({ useActivitySpec: () => deployActivity.spec }));

import { OwnMachineDeploy } from '@src/components/assets/editor/agent-profile/OwnMachineDeploy';

afterEach(() => {
  cleanup();
  machines.list = [];
  deployActivity.spec = null;
});

// flowpad:capsule tag
// version: 1
// data:
//   tags:
//     breadcrumb.test.own_machine_continue.rules: FAILING? an enrolled machine must
//       be pickable with no code - read this tag's rules before touching OwnMachineDeploy's
//       machine list
// flowpad:endcapsule tag
describe('Your own machine', () => {
  it('shows why the deploy failed and retries on the same machine', async () => {
    const project = new Project({ id: '44444444-4444-4444-8444-444444444444', name: 'p' } as never);
    vi.spyOn(project, 'requirements').mockResolvedValue([]);
    vi.spyOn(Deployment, 'forMainAgent').mockResolvedValue([]);
    const deploy = vi.spyOn(project, 'deploy').mockRejectedValue(new Error('this deployment runs on another machine'));
    const agent = new Agent({ id: '33333333-3333-4333-8333-333333333333', name: 'brief' } as never);
    render(<OwnMachineDeploy agent={agent} project={project} open onClose={vi.fn()} onDeployed={vi.fn()} />);

    fireEvent.click(screen.getByTestId('own-machine-enter-code'));
    fireEvent.click(screen.getByText('approve'));
    expect(await screen.findByTestId('own-machine-failure')).toHaveTextContent('runs on another machine');

    fireEvent.click(screen.getByTestId('own-machine-retry'));
    await waitFor(() => expect(deploy).toHaveBeenCalledTimes(2));
    expect(deploy.mock.calls[1][0]).toMatchObject({ nodeId: 'node-1' });
  });

  it('offers the install command a refusal names to copy, instead of the refusal', async () => {
    const project = new Project({ id: '44444444-4444-4444-8444-444444444444', name: 'p' } as never);
    vi.spyOn(project, 'requirements').mockResolvedValue([]);
    vi.spyOn(Deployment, 'forMainAgent').mockResolvedValue([]);
    vi.spyOn(project, 'deploy').mockRejectedValue(
      new Error(
        'Claude is not installed on this machine. Install it there with `flow wizard run llm-setup-claude-code`, then deploy again.',
      ),
    );
    const agent = new Agent({ id: '99999999-9999-4999-8999-999999999999', name: 'brief' } as never);
    render(<OwnMachineDeploy agent={agent} project={project} open onClose={vi.fn()} onDeployed={vi.fn()} />);

    fireEvent.click(screen.getByTestId('own-machine-enter-code'));
    fireEvent.click(screen.getByText('approve'));
    expect(await screen.findByTestId('own-machine-run-there')).toHaveTextContent(
      /^flow wizard run llm-setup-claude-code$/,
    );
    expect(screen.queryByTestId('own-machine-failure')).toBeNull();
  });

  it('deploys on, or removes, one of your machines, with no code, on the token source chosen', async () => {
    const project = new Project({ id: '44444444-4444-4444-8444-444444444444', name: 'p' } as never);
    vi.spyOn(project, 'requirements').mockResolvedValue([]);
    vi.spyOn(Deployment, 'forMainAgent').mockResolvedValue([]);
    const deploy = vi.spyOn(project, 'deploy').mockResolvedValue({ deployment_id: 'dep-1' } as never);
    machines.list = [new ComputeNode({ id: 'node-2', name: '@laptop', node_provider: 'user_machine' } as never)];
    const agent = new Agent({ id: '77777777-7777-4777-8777-777777777777', name: 'brief' } as never);
    render(<OwnMachineDeploy agent={agent} project={project} open onClose={vi.fn()} onDeployed={vi.fn()} />);

    expect(screen.queryByTestId('own-machine-pick')).toBeNull();
    fireEvent.click(screen.getByTestId('own-machine-yours-toggle'));
    expect(screen.getByTestId('own-machine-yours')).toHaveTextContent('@laptop');
    fireEvent.click(screen.getByTestId('own-machine-remove'));
    expect(machines.remove).toHaveBeenCalledWith(machines.list[0]);
    fireEvent.click(screen.getByText('allocate'));
    fireEvent.click(screen.getByTestId('own-machine-pick'));
    await waitFor(() => expect(deploy).toHaveBeenCalledTimes(1));
    expect(deploy.mock.calls[0][0]).toMatchObject({ nodeId: 'node-2', tokenAllocation: ALLOCATION });
  });

  it('a deploy that ended with something to say shows it before the dialog closes', async () => {
    const project = new Project({ id: '44444444-4444-4444-8444-444444444444', name: 'p' } as never);
    vi.spyOn(project, 'requirements').mockResolvedValue([]);
    vi.spyOn(Deployment, 'forMainAgent').mockResolvedValue([]);
    vi.spyOn(project, 'deploy').mockResolvedValue({ activity: {}, deployment_id: 'dep-1' } as never);
    const agent = new Agent({ id: '13131313-1313-4131-8131-131313131313', name: 'brief' } as never);
    const onDeployed = vi.fn();
    const dialog = () => (
      <OwnMachineDeploy agent={agent} project={project} open onClose={vi.fn()} onDeployed={onDeployed} />
    );
    const { rerender } = render(dialog());
    fireEvent.click(screen.getByTestId('own-machine-enter-code'));
    fireEvent.click(screen.getByText('approve'));
    await screen.findByTestId('own-machine-deploying');
    deployActivity.spec = { activity_id: 'a1', state: 'completed', message: 'Not answered: Slack.', children: [] };
    rerender(dialog());
    expect(await screen.findByTestId('own-machine-note')).toHaveTextContent('Not answered: Slack.');
    expect(onDeployed).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('own-machine-done'));
    expect(onDeployed).toHaveBeenCalledWith('dep-1');
  });

  it('a machine the hub would not remove says why in the dialog, not in a notification', async () => {
    const project = new Project({ id: '44444444-4444-4444-8444-444444444444', name: 'p' } as never);
    vi.spyOn(project, 'requirements').mockResolvedValue([]);
    machines.list = [new ComputeNode({ id: 'node-2', name: '@laptop', node_provider: 'user_machine' } as never)];
    machines.remove.mockRejectedValueOnce(new Error('the machine is still running a deployment'));
    const agent = new Agent({ id: '12121212-1212-4121-8121-121212121212', name: 'brief' } as never);
    render(<OwnMachineDeploy agent={agent} project={project} open onClose={vi.fn()} onDeployed={vi.fn()} />);

    fireEvent.click(screen.getByTestId('own-machine-yours-toggle'));
    fireEvent.click(screen.getByTestId('own-machine-remove'));
    expect(await screen.findByTestId('own-machine-remove-failure')).toHaveTextContent('still running a deployment');
  });

  it.each([
    { link: 'closed', press: 'confirm', sent: undefined, named: null },
    { link: 'closed', press: 'confirm', sent: undefined, named: 'Added by name: Dana, yossi@x.co.' },
    { link: 'open', press: 'confirm', sent: MoveSharing.Keep, named: 'Added by name: Dana, yossi@x.co.' },
    { link: 'open', press: 'alternative', sent: MoveSharing.Close, named: 'Could not check who was added by name' },
  ])('moves an agent running elsewhere only once confirmed (link $link, $press)', async (one) => {
    const { link, press, sent, named } = one;
    const person = (user_id: string, name: string, role: string) => ({ user_id, name, roles: [role] });
    const people = [person('u-1', 'Dana', 'runner'), { ...person('u-2', '', 'runner'), email: 'yossi@x.co' }];
    const others = [person('u-3', 'Sees the project', 'reader'), person('u-4', 'Its owner', 'owner')];
    if (named?.startsWith('Could not')) roster.read.mockRejectedValueOnce(new Error('403'));
    else roster.read.mockResolvedValueOnce(named ? [...people, ...others] : others);
    const project = new Project({ id: '44444444-4444-4444-8444-444444444444', name: 'p' } as never);
    vi.spyOn(project, 'requirements').mockResolvedValue([]);
    const deploy = vi.spyOn(project, 'deploy').mockResolvedValue({ deployment_id: 'dep-1' } as never);
    const agent = new Agent({ id: '55555555-5555-4555-8555-555555555555', name: 'brief' } as never);
    vi.spyOn(Deployment, 'forMainAgent').mockResolvedValue([
      new Deployment({
        id: 'dep-1',
        name: 'old',
        parent_type_id: project.typeId.toString(),
        target: { provider: 'e2b', scope: 'x' },
        origin: { external_id: 'compute_node-66666666-6666-4666-8666-666666666666' },
      } as never),
    ]);
    vi.spyOn(ComputeNode, 'fetchShared').mockResolvedValue({ name: 'box-x' } as never);
    vi.spyOn(agent, 'publicDeployments').mockResolvedValue({
      settings: { allow_visitor_deployment: link === 'open', deployment_id: 'dep-1' },
    } as never);
    render(<OwnMachineDeploy agent={agent} project={project} open onClose={vi.fn()} onDeployed={vi.fn()} />);

    fireEvent.click(screen.getByTestId('own-machine-enter-code'));
    fireEvent.click(screen.getByText('approve'));
    expect(await screen.findByTestId('move-deployment')).toHaveTextContent('brief already runs on box-x');
    expect(deploy).not.toHaveBeenCalled();

    expect(!!screen.queryByTestId('move-deployment-sharing')).toBe(link === 'open');
    if (named) expect(screen.getByTestId('move-deployment-named')).toHaveTextContent(named);
    else expect(screen.queryByTestId('move-deployment-named')).toBeNull();

    fireEvent.click(screen.getByTestId(`move-deployment-${press}`));
    await waitFor(() => expect(deploy).toHaveBeenCalledTimes(1));
    expect(deploy.mock.calls[0][0]).toMatchObject({ nodeId: 'node-1', deploymentId: 'dep-1', confirmMove: true });
    expect(deploy.mock.calls[0][0].moveSharing).toBe(sent);
  });

  it.each([
    ['on the hub', { code: 'sharing_open' }],
    ['through this computer', { error_code: 'rejected', hub_code: 'sharing_open' }],
  ])('a move refused for its open link or codes asks about them on a retry (%s)', async (_where, data) => {
    const project = new Project({ id: '44444444-4444-4444-8444-444444444444', name: 'p' } as never);
    vi.spyOn(project, 'requirements').mockResolvedValue([]);
    const deploy = vi
      .spyOn(project, 'deploy')
      .mockRejectedValueOnce(
        Object.assign(new Error('409'), { response: { status: 409, data: { message: 'its codes are open', data } } }),
      )
      .mockResolvedValue({ deployment_id: 'dep-1' } as never);
    const agent = new Agent({ id: '14141414-1414-4141-8141-141414141414', name: 'brief' } as never);
    vi.spyOn(Deployment, 'forMainAgent').mockResolvedValue([
      new Deployment({
        id: 'dep-1',
        name: 'old',
        parent_type_id: project.typeId.toString(),
        target: { provider: 'e2b', scope: 'x' },
        origin: { external_id: 'compute_node-66666666-6666-4666-8666-666666666666' },
      } as never),
    ]);
    vi.spyOn(ComputeNode, 'fetchShared').mockResolvedValue({ name: 'box-x' } as never);
    // Not readable here, so the first question says nothing of them.
    vi.spyOn(agent, 'publicDeployments').mockRejectedValue(new Error('403'));
    render(<OwnMachineDeploy agent={agent} project={project} open onClose={vi.fn()} onDeployed={vi.fn()} />);

    fireEvent.click(screen.getByTestId('own-machine-enter-code'));
    fireEvent.click(screen.getByText('approve'));
    fireEvent.click(await screen.findByTestId('move-deployment-confirm'));
    expect(await screen.findByTestId('own-machine-failure')).toHaveTextContent('its codes are open');

    fireEvent.click(screen.getByTestId('own-machine-retry'));
    expect(await screen.findByTestId('move-deployment-sharing')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('move-deployment-alternative'));
    await waitFor(() => expect(deploy).toHaveBeenCalledTimes(2));
    expect(deploy.mock.calls[1][0]).toMatchObject({ confirmMove: true, moveSharing: MoveSharing.Close });
  });
});

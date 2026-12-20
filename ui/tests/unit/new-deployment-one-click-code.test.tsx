/**
 * New deployment with invites already on: the code tile is one click to a new code, shown on the same card with
 * Copy, Open machine (the student page with the code in its fragment) and an optional name saved on Done.
 */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// The wizard offers what the hub lets this caller ALLOCATE from (an editor can; see `agent._source_refusal`).
vi.mock('@src/components/llm-endpoints/use-llm-endpoints', () => ({
  useLlmEndpoints: () => ({
    endpoints: [
      {
        id: 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee',
        name: 'Course',
        enabled: true,
        isAllowedAction: (a: string) => a === 'allocate',
      },
      { id: 'bbbbbbbb-bbbb-4ccc-8ddd-eeeeeeeeeeee', name: 'Read only', enabled: true, isAllowedAction: () => false },
    ],
  }),
}));
vi.mock('@src/navigation/useDockNavigation', () => ({ useDockNavigation: () => ({ navigation: {} }) }));
vi.mock('@src/components/assets/editor/agent-profile/agent-public-access', async (original) => ({
  ...(await original<object>()),
  useVisitorRole: () => ['runner', () => undefined],
}));
// The agent's project, and a cloud deploy that is taken on at once.
vi.mock('@sdk/react/hooks', async (original) => ({
  ...(await original<object>()),
  useEntity: (typeId: unknown) => ({ data: typeId ? { id: 'project' } : null }),
}));
vi.mock('@src/components/assets/editor/agent-profile/OwnMachineDeploy', () => ({ OwnMachineDeploy: () => null }));
vi.mock('@src/components/assets/editor/agent-profile/NewDeploymentDialog', () => ({
  NewDeploymentDialog: ({ onLaunched }: { onLaunched: (id?: string) => void }) => (
    <button type="button" data-testid="mock-launched" onClick={() => onLaunched('dep-1')} />
  ),
}));

const { Agent, cloudManager, dataManager } = await import('@sdk');
const { NewDeploymentWizard } = await import('@src/components/assets/editor/agent-profile/NewDeploymentWizard');

const AGENT_ID = '11111111-2222-4333-8444-555555555555';
const HUB = 'https://app.flowpad.ai';
let STATE: Record<string, unknown>;
const ON = {
  settings: { allow_visitor_deployment: true, mode: 'code', max_deployments: 8, llm_source: null, cap_usd: 5 },
  codes: [],
  deployments: [],
};

let calls: { url: string; body: Record<string, unknown> }[];
beforeEach(() => {
  calls = [];
  STATE = ON;
  vi.spyOn(cloudManager, 'cloudAppUrl', 'get').mockReturnValue(HUB);
  vi.spyOn(dataManager, 'callAction').mockImplementation((info) => {
    calls.push({ url: info.fullActionUrl, body: (info.bodyParameters ?? {}) as Record<string, unknown> });
    if (info.fullActionUrl.endsWith('/add_public_codes'))
      return Promise.resolve({ codes: [{ id: 'n1', code: 'ABCD-EFGH', last4: 'EFGH', name: '' }] });
    if (info.fullActionUrl.endsWith('/public_deployments')) return Promise.resolve(STATE);
    return Promise.resolve({});
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const wizard = (onOpenInvite = () => undefined) => (
  <NewDeploymentWizard
    agent={new Agent({ id: AGENT_ID, name: 'game-builder' })}
    onClose={() => undefined}
    onDeployed={() => undefined}
    onOpenInvite={onOpenInvite}
  />
);

describe('NewDeploymentWizard — one-click invite code', () => {
  it('mints one code in one click and shows it with Copy and Open machine', async () => {
    render(wizard());
    const tile = await screen.findByTestId('new-deployment-kind-code');
    await waitFor(() => expect(tile).toHaveTextContent('Get an invite code'));
    fireEvent.click(tile);

    expect(await screen.findByTestId('one-click-code-value')).toHaveTextContent('ABCD-EFGH');
    expect(calls.find((c) => c.url.endsWith('/add_public_codes'))?.body).toEqual({ count: 1, machine_size: 'sm' });
    expect(screen.getByTestId('one-click-copy')).toBeInTheDocument();
    expect(screen.getByText(/8 of 8 machines left/)).toBeInTheDocument();

    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    fireEvent.click(screen.getByTestId('one-click-open-machine'));
    expect(open).toHaveBeenCalledWith(`${HUB}/open-pc/${AGENT_ID}#code=ABCD-EFGH`, '_blank', 'noopener');
  });

  it('opens the code on the size picked on the tile', async () => {
    render(wizard());
    const tile = await screen.findByTestId('new-deployment-kind-code');
    await waitFor(() => expect(tile).toHaveTextContent('Get an invite code'));
    fireEvent.click(screen.getByTestId('invite-size-md'));
    expect(screen.getByTestId('invite-size-line')).toHaveTextContent('2 CPU · 4 GB');
    fireEvent.click(tile);

    await screen.findByTestId('one-click-code-value');
    expect(calls.find((c) => c.url.endsWith('/add_public_codes'))?.body).toEqual({ count: 1, machine_size: 'md' });
    expect(screen.getByTestId('one-click-size')).toHaveTextContent('Machine: Medium · 2 CPU · 4 GB');
  });

  it('saves the typed name on Done and opens the invite deployment', async () => {
    const onOpenInvite = vi.fn();
    render(wizard(onOpenInvite));
    const tile = await screen.findByTestId('new-deployment-kind-code');
    await waitFor(() => expect(tile).toHaveTextContent('Get an invite code'));
    fireEvent.click(tile);
    fireEvent.change(await screen.findByTestId('one-click-name'), { target: { value: 'Noa' } });
    fireEvent.click(screen.getByTestId('one-click-done'));

    await waitFor(() => expect(onOpenInvite).toHaveBeenCalled());
    expect(calls.find((c) => c.url.endsWith('/rename_public_code'))?.body).toEqual({ code_id: 'n1', name: 'Noa' });
  });

  it('with invites off, setting them up ends on the same one-machine code', async () => {
    STATE = { settings: { allow_visitor_deployment: false }, codes: [], deployments: [] };
    render(wizard());
    const tile = await screen.findByTestId('new-deployment-kind-code');
    await waitFor(() => expect(tile).toHaveTextContent('Invite codes'));
    fireEvent.click(tile);
    expect(screen.queryByTestId('new-deployment-count')).toBeNull();
    STATE = ON;
    fireEvent.click(screen.getByTestId('new-deployment-next'));

    expect(await screen.findByTestId('one-click-code-value')).toHaveTextContent('ABCD-EFGH');
    expect(calls.find((c) => c.url.endsWith('/add_public_codes'))?.body).toEqual({ count: 1, machine_size: 'sm' });
  });

  it('a refused read leaves the invite tiles out, never the first-time setup', async () => {
    vi.spyOn(dataManager, 'callAction').mockRejectedValue(
      Object.assign(new Error('only the owner or an admin can manage deployments'), { response: { status: 403 } }),
    );
    render(wizard());
    expect(await screen.findByTestId('new-deployment-kind-machine')).toBeInTheDocument();
    expect(screen.queryByTestId('new-deployment-kind-code')).toBeNull();
    expect(screen.queryByTestId('new-deployment-kind-link')).toBeNull();
  });

  it('a read that never reached the hub keeps the invite tiles, disabled with the reason', async () => {
    vi.spyOn(dataManager, 'callAction').mockRejectedValue(new Error('Network Error'));
    render(wizard());
    const tile = await screen.findByTestId('new-deployment-kind-code');
    expect(tile).toBeDisabled();
    expect(tile).toHaveTextContent('Network Error');
    expect(screen.getByTestId('new-deployment-kind-link')).toBeDisabled();
  });
});

describe('NewDeploymentWizard — a cloud machine', () => {
  it('ends on the agent deployments once launched, not back on the tab it was opened from', async () => {
    const onClose = vi.fn();
    const onDeployed = vi.fn();
    render(
      <NewDeploymentWizard
        agent={new Agent({ id: AGENT_ID, name: 'counter', project_id: '66666666-6666-4666-8666-666666666666' })}
        onClose={onClose}
        onDeployed={onDeployed}
        onOpenInvite={() => undefined}
      />,
    );
    fireEvent.click(await screen.findByTestId('new-deployment-kind-machine'));
    fireEvent.click(await screen.findByTestId('mock-launched'));
    expect(onDeployed).toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
  });
});

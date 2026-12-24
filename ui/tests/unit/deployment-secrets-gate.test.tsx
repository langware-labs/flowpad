import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
/**
 * A cloud deploy refused with `not_ready` lists what the placement's machine lacks; "Use mine" and
 * "Authorize" fix an item and re-plan (the hub's answer, never a local guess). The Secrets tab lists
 * what the hub holds — names only — and revokes a connection.
 */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  Agent,
  Deployment,
  OAuthEventType,
  OAuthStatus,
  Project,
  credentialsService,
  dataManager,
  oauthService,
  type AgentReadiness,
  type AgentReadinessItem,
} from '@sdk';
import * as hubRuntime from '@sdk/utils/hub-runtime';

vi.mock('@src/notifications', () => ({
  notify: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() },
}));

vi.mock('@src/components/assets/editor/agent-profile/AgentDeployChecklist', () => ({
  AgentDeployChecklist: () => null,
  LaunchAlso: () => null,
}));
vi.mock('@src/hooks/entity-hooks', () => ({ useEntitiesQuery: () => ({ data: [] }) }));
vi.mock('@src/hooks/use-deploy-providers', () => ({
  useDeployProviders: () => ({ providers: ['e2b', 'gcp_vm'], isLoading: false }),
}));

import { notify } from '@src/notifications';
import { NewDeploymentDialog } from '@src/components/assets/editor/agent-profile/NewDeploymentDialog';
import { AgentPlaceSecrets } from '@src/components/assets/editor/agent-profile/AgentPlaceSecrets';
import { DeploymentSecretsGate } from '@src/components/assets/editor/agent-profile/DeploymentSecretsGate';

function renderInQuery(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

const DEPLOYMENT = {
  id: '22222222-2222-4222-8222-222222222222',
  name: 'brief (production)',
  environment: 'production',
  target: { provider: 'e2b', scope: 'machine', location: null },
  status: { sync_state: 'current', provider_state: 'planned' },
};

function item(name: string, extra: Partial<AgentReadinessItem> = {}): AgentReadinessItem {
  return {
    requirement: {
      kind: 'credential',
      name,
      vars: [],
      scopes: [],
      on: '',
      why: '',
      derived: true,
      used_by: [],
    },
    status: 'missing',
    where: 'hub',
    vars: [],
    missing: [],
    connection: '',
    group: '',
    scopes: [],
    fix: `flow credentials set ${name} --stdin`,
    remedy: 'use_mine',
    ...extra,
  };
}

function readiness(items: AgentReadinessItem[]): AgentReadiness {
  return {
    agent_id: 'a',
    deployment_id: DEPLOYMENT.id,
    environment: 'production',
    ready: items.every((i) => i.status !== 'missing'),
    items,
  };
}

const agent = () => new Project({ id: '66666666-6666-4666-8666-666666666666', name: 'proj' } as never);

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('the deploy gate', () => {
  it('"Use mine" copies the item\'s variables into the planned placement and shows the hub\'s new answer', async () => {
    const stripe = item('stripe', { vars: ['STRIPE_KEY'], missing: ['STRIPE_KEY'] });
    const a = agent();
    const asked = vi
      .spyOn(a, 'readiness')
      .mockResolvedValue(readiness([{ ...stripe, status: 'declared', where: 'hub' }]));
    const useMine = vi
      .spyOn(credentialsService, 'useMine')
      .mockResolvedValue({ copied: ['STRIPE_KEY'], not_here: [], hub_funded: [] });
    const onChange = vi.fn();

    render(
      <DeploymentSecretsGate
        project={a}
        deployment={new Deployment(DEPLOYMENT as never)}
        readiness={readiness([stripe])}
        onChange={onChange}
      />,
    );
    fireEvent.click(screen.getByTestId('deployment-secret-use-mine-stripe'));

    await waitFor(() => expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ ready: true })));
    expect(useMine).toHaveBeenCalledWith(DEPLOYMENT.id, ['STRIPE_KEY']);
    expect(asked).toHaveBeenCalledWith(DEPLOYMENT.id, null);
  });

  it('a value this computer lacks too says so and offers no "Use mine" again', async () => {
    const stripe = item('stripe', { vars: ['STRIPE_KEY'], missing: ['STRIPE_KEY'] });
    const a = agent();
    vi.spyOn(a, 'readiness').mockResolvedValue(readiness([stripe]));
    vi.spyOn(credentialsService, 'useMine').mockResolvedValue({ copied: [], not_here: ['STRIPE_KEY'], hub_funded: [] });

    render(
      <DeploymentSecretsGate
        project={a}
        deployment={new Deployment(DEPLOYMENT as never)}
        readiness={readiness([stripe])}
        onChange={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByTestId('deployment-secret-use-mine-stripe'));

    await waitFor(() =>
      expect(screen.getByTestId('deployment-secret-stripe')).toHaveTextContent('Not on this computer either'),
    );
    expect(screen.queryByTestId('deployment-secret-use-mine-stripe')).toBeNull();
  });

  it('everything missing is a warning, never a red cross: it can be published without', () => {
    const gmail = item('gmail', { requirement: { ...item('gmail').requirement, kind: 'connection' } });
    const funding = item('model funding', {
      requirement: { ...item('model funding').requirement, kind: 'funding' },
      fix: "limit 'cost_usd_total' exceeded on endpoint my default",
      remedy: '',
    });

    renderInQuery(
      <DeploymentSecretsGate
        project={agent()}
        deployment={new Deployment(DEPLOYMENT as never)}
        readiness={readiness([gmail, funding])}
        onChange={vi.fn()}
      />,
    );

    const row = screen.getByTestId('deployment-secret-model funding');
    expect(screen.getByTestId('deployment-secret-warning-model funding')).toBeInTheDocument();
    expect(row.querySelector('.text-destructive')).toBeNull();
    expect(screen.getByTestId('deployment-secret-warning-gmail')).toBeInTheDocument();
    expect(row).toHaveTextContent('cost_usd_total');
  });

  it('a connection held here but not granted to that machine is authorized for it', async () => {
    const drive = item('permission.google.drive.read', {
      requirement: { ...item('x').requirement, kind: 'permission', name: 'permission.google.drive.read' },
      connection: 'google',
      fix: 'authorize google for this deployment',
      remedy: 'authorize',
    });
    const a = agent();
    vi.spyOn(a, 'readiness').mockResolvedValue(readiness([drive]));
    const authorize = vi.spyOn(Deployment.prototype, 'authorize').mockResolvedValue();

    render(
      <DeploymentSecretsGate
        project={a}
        deployment={new Deployment(DEPLOYMENT as never)}
        readiness={readiness([drive])}
        onChange={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByTestId('deployment-secret-authorize-permission.google.drive.read'));

    await waitFor(() => expect(authorize).toHaveBeenCalledWith('google', ['permission.google.drive.read']));
  });

  it('a connection not held on this computer is connected right here, once for all it grants', async () => {
    const connect = vi.spyOn(oauthService, 'connect').mockResolvedValue(null);
    const slack = {
      connection: 'slack',
      scopes: ['chat:write'],
      fix: 'flow connections connect slack',
      remedy: '' as const,
    };
    const permission = { ...item('x').requirement, kind: 'permission' as const, name: 'permission.slack.chat.write' };
    render(
      <DeploymentSecretsGate
        project={agent()}
        deployment={new Deployment(DEPLOYMENT as never)}
        readiness={readiness([item('slack_channel', slack), item('x', { ...slack, requirement: permission })])}
        onChange={vi.fn()}
      />,
    );
    // One row for all of it, said in words: a terminal command is no help on a screen.
    expect(screen.getByTestId('deployment-secret-slack_channel')).toHaveTextContent('Slack is not connected');
    expect(screen.queryByTestId('deployment-secret-permission.slack.chat.write')).toBeNull();
    fireEvent.click(screen.getByTestId('deployment-secret-connect-slack_channel'));
    await waitFor(() => expect(connect).toHaveBeenCalled());
    const { requester, scopes } = connect.mock.calls[0][3]!;
    expect(scopes).toEqual(['chat:write']);

    // Allowed at Slack, then lost on the way back: the screen says so.
    dataManager.emit(OAuthEventType.OAUTH_FLOW_COMPLETE, { provider: 'slack', status: OAuthStatus.ERROR, requester });
    await waitFor(() =>
      expect(notify.error).toHaveBeenCalledWith(expect.objectContaining({ message: 'The sign-in did not finish.' })),
    );
  });
});

describe('the Secrets tab', () => {
  it('lists what the hub holds and revokes a connection', async () => {
    const deployment = new Deployment(DEPLOYMENT as never);
    const a = agent();
    vi.spyOn(a, 'readiness').mockResolvedValue(readiness([]));
    const inventory = vi.spyOn(deployment, 'secretsInventory').mockResolvedValue({
      secrets: [{ name: 'STRIPE_KEY', written: 1_790_000_000, placed: { ts: 1_790_000_100, event: 'placed' } }],
      authorizations: [{ provider: 'google', permissions: ['permission.google.drive.read'] }],
    });
    const revoke = vi.spyOn(deployment, 'revoke').mockResolvedValue();

    render(<AgentPlaceSecrets project={a} deployment={deployment} mainAgent={null} />);

    expect(await screen.findByTestId('agent-place-secret-STRIPE_KEY')).toHaveTextContent('placed');
    expect(screen.queryByTestId('deployment-secrets-gate')).toBeNull();
    fireEvent.click(screen.getByTestId('agent-place-revoke-google'));
    await waitFor(() => expect(revoke).toHaveBeenCalledWith('google'));
    expect(inventory).toHaveBeenCalledTimes(2);
  });

  // The hub has no project readiness: it answers that path with the project itself, which crashed the page.
  // flowpad:capsule tag
  // version: 1
  // data:
  //   tags:
  //     breadcrumb.test.deployment_settings_on_hub_page.rules: FAILING? read this tag's rules before
  //       calling project.readiness from a shared view
  // flowpad:endcapsule tag
  it('on the hub page reads the required credentials from the agent and never asks readiness', async () => {
    vi.spyOn(hubRuntime, 'isHubOnly').mockReturnValue(true);
    const deployment = new Deployment(DEPLOYMENT as never);
    const a = agent();
    const asked = vi.spyOn(a, 'readiness').mockResolvedValue({ name: 'proj' } as never);
    vi.spyOn(deployment, 'secretsInventory').mockResolvedValue({ secrets: [], authorizations: [] });
    const stripe = { ...item('stripe').requirement, vars: ['STRIPE_KEY'] };

    render(
      <AgentPlaceSecrets
        project={a}
        deployment={deployment}
        mainAgent={new Agent({ requirements: [stripe] } as never)}
      />,
    );

    fireEvent.click(await screen.findByTestId('agent-place-override-open-stripe'));
    expect(screen.getByTestId('agent-place-override-value-STRIPE_KEY')).toBeInTheDocument();
    expect(screen.queryByTestId('agent-place-secret-rotate-stripe')).toBeNull();
    expect(asked).not.toHaveBeenCalled();
  });

  it('a key Flowpad makes can be renewed, and one set by hand in its place changed or deleted', async () => {
    const deployment = new Deployment(DEPLOYMENT as never);
    const a = agent();
    const made = item('gcp', { vars: ['GCP_KEY'] });
    made.requirement.hub_made = true;
    vi.spyOn(a, 'readiness').mockResolvedValue({ ...readiness([made]), ready: true });
    vi.spyOn(deployment, 'secretsInventory').mockResolvedValue({
      secrets: [{ name: 'GCP_KEY', written: 1, placed: null }],
      authorizations: [],
    } as never);
    const reset = vi.spyOn(deployment, 'resetToProject').mockResolvedValue();

    render(<AgentPlaceSecrets project={a} deployment={deployment} mainAgent={null} />);

    expect(await screen.findByTestId('agent-place-secret-renew-gcp')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('agent-place-override-open-gcp'));
    expect(screen.getByTestId('agent-place-override-value-GCP_KEY')).toBeInTheDocument();
    expect(screen.getByTestId('agent-place-reset-gcp')).toHaveTextContent('Delete');
    fireEvent.click(screen.getByTestId('agent-place-reset-gcp'));
    await waitFor(() => expect(reset).toHaveBeenCalledWith('GCP_KEY'));
  });
});

describe('the new deployment dialog', () => {
  // The refusal names the placement planned for the machine and environment as they were: changing either
  // one drops it, or Launch would go on to deploy the old placement.
  it.each([
    [
      'the machine',
      () =>
        Promise.resolve(
          void (fireEvent.click(screen.getByTestId('new-deployment-back')),
          fireEvent.click(screen.getByTestId('new-deployment-back')),
          fireEvent.click(screen.getByTestId('new-deployment-size-md')),
          fireEvent.click(screen.getByTestId('new-deployment-next'))),
        ),
    ],
    [
      'the environment',
      async () => {
        Element.prototype.hasPointerCapture = vi.fn(() => false);
        Element.prototype.releasePointerCapture = vi.fn();
        Element.prototype.scrollIntoView = vi.fn();
        await userEvent.click(screen.getByTestId('new-deployment-environment'));
        await userEvent.click(screen.getByRole('option', { name: /Another name/ }));
      },
    ],
  ])('a Launch refused as not ready lists what is missing, until %s changes', async (_what, change) => {
    const a = agent();
    const refusal = {
      response: {
        status: 409,
        data: {
          data: {
            code: 'not_ready',
            readiness: readiness([item('stripe', { vars: ['STRIPE_KEY'], missing: ['STRIPE_KEY'] })]),
            deployment: DEPLOYMENT,
          },
        },
      },
    };
    const deploy = vi.spyOn(a, 'deploy').mockRejectedValue(refusal);
    const onLaunched = vi.fn();

    renderInQuery(<NewDeploymentDialog project={a} open onOpenChange={vi.fn()} onLaunched={onLaunched} />);
    fireEvent.click(screen.getByTestId('new-deployment-size-sm'));
    fireEvent.click(screen.getByTestId('new-deployment-next'));
    fireEvent.click(screen.getByTestId('new-deployment-launch'));

    expect(await screen.findByTestId('deployment-secret-stripe')).toHaveTextContent('not set');
    expect(deploy).toHaveBeenCalledWith({
      environment: 'production',
      provider: 'e2b',
      tokenAllocation: null,
      machineSize: 'sm',
      idlePauseSeconds: 900,
      sourceKind: 'commit',
      sourceRef: null,
      mainAgentId: null,
    });
    expect(onLaunched).not.toHaveBeenCalled();

    expect(screen.getByTestId('new-deployment-launch')).toHaveTextContent('Publish anyway');
    fireEvent.click(screen.getByTestId('new-deployment-launch'));
    await waitFor(() => expect(deploy).toHaveBeenCalledTimes(2));
    expect(deploy.mock.calls[1][0]).toMatchObject({ acceptMissing: true, deploymentId: DEPLOYMENT.id });

    await waitFor(() => expect(screen.getByTestId('new-deployment-launch')).toBeEnabled());
    await change();
    expect(screen.queryByTestId('deployment-secrets-gate')).toBeNull();
  });
});

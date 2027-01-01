/**
 * A deployment's funding, as the hub answers it: who pays (its own allocation, or its owner's default),
 * the size it runs and the model that is, and — when the next turn cannot be paid for — the hub's reason in red,
 * never a silent empty state and never a notification.
 */
import '@testing-library/jest-dom/vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({ error: vi.fn(), success: vi.fn(), open: vi.fn() }));
vi.mock('@src/notifications', () => ({ notify: { error: h.error, success: h.success, info: vi.fn() } }));
vi.mock('@src/navigation/useDockNavigation', async () => (await import('../utils/dock-nav-mocks')).inert);
vi.mock('@src/components/llm-endpoints/llm-endpoints-pointer', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  openLlmEndpoint: h.open,
}));
// The editor seeds from the allocation's endpoint chain: answered at once, so Save is live.
vi.mock('@src/components/llm-endpoints/use-llm-endpoints', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useLlmEndpointChain: () => ({
    data: { entry: { id: 'llm_endpoint-55555555-5555-4555-8555-555555555555' }, hops: [], paths: [] },
    error: null,
  }),
}));
vi.mock('@src/components/assets/editor/agent-profile/TokenAllocationField', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  TokenAllocationField: () => <div data-testid="allocation-field" />,
  tokenAllocationComplete: () => true,
}));

import { Agent, Project, Deployment, type DeploymentFunding } from '@sdk';

import {
  DeploymentFundingCard,
  FundedBy,
  useFundingProblem,
} from '@src/components/assets/editor/agent-profile/deployment/DeploymentFunding';

const project = new Project({ id: '66666666-6666-4666-8666-666666666666', name: 'proj' } as never);
const agent = new Agent({ id: '33333333-3333-4333-8333-333333333333', name: 'Procurement agent' } as never);

function deployment(funding: DeploymentFunding): Deployment {
  const d = new Deployment({
    id: '44444444-4444-4444-8444-444444444444',
    name: 'Procurement (gcp_vm)',
    target: { provider: 'gcp_vm', scope: 'production' },
  } as never);
  d.funding = () => Promise.resolve(funding);
  return d;
}

function wrap(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

const ALLOCATION: DeploymentFunding = {
  kind: 'allocation',
  endpoint_typeid: 'llm_endpoint-55555555-5555-4555-8555-555555555555',
  name: 'Procurement (gcp_vm) tokens',
  size: 'lg',
  model: 'google/gemini-3.1-pro-preview',
  exhausted: '',
};

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('deployment funding', () => {
  it('names the allocation and the model its size runs', async () => {
    wrap(<DeploymentFundingCard project={project} agent={agent} deployment={deployment(ALLOCATION)} />);
    expect(await screen.findByTestId('deployment-funding-source')).toHaveTextContent('Procurement (gcp_vm) tokens');
    expect(screen.getByTestId('deployment-funding-model')).toHaveTextContent('google/gemini-3.1-pro-preview');
    expect(screen.queryByTestId('deployment-funding-problem')).toBeNull();
  });

  it('a turn it cannot pay for says why, with no notification', async () => {
    const refused = { ...ALLOCATION, exhausted: "model size 'lg': no endpoint on the chain declares a 'lg' model" };
    wrap(<DeploymentFundingCard project={project} agent={agent} deployment={deployment(refused)} />);
    expect(await screen.findByTestId('deployment-funding-problem')).toHaveTextContent("declares a 'lg' model");
    expect(h.error).not.toHaveBeenCalled();
  });

  it('the page says a used-up budget in words, and any other refusal as the hub gave it', async () => {
    const Banner = (refused: { exhausted: string; budget_used_up: boolean }) => {
      const [row] = useState(() => deployment({ ...ALLOCATION, ...refused }));
      return <p data-testid="banner">{useFundingProblem(row)?.text}</p>;
    };
    wrap(<Banner exhausted="limit 'cost_usd_total' on Procurement tokens" budget_used_up />);
    await waitFor(() => expect(screen.getByTestId('banner')).toHaveTextContent(/^The budget is used up\./));
    cleanup();
    wrap(<Banner exhausted="no 'lg' model" budget_used_up={false} />);
    await waitFor(() =>
      expect(screen.getByTestId('banner')).toHaveTextContent("It cannot answer new messages: no 'lg' model"),
    );
  });

  it('changing the allocation names this deployment, so the hub never plans a new one', async () => {
    const post = vi.spyOn(project as unknown as { post: () => Promise<unknown> }, 'post').mockResolvedValue({});
    try {
      wrap(<DeploymentFundingCard project={project} agent={agent} deployment={deployment(ALLOCATION)} />);
      fireEvent.click(await screen.findByTestId('deployment-change-allocation'));
      fireEvent.click(screen.getByTestId('deployment-allocation-save'));
      await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
      expect(post).toHaveBeenCalledWith(
        'plan_deployment',
        expect.objectContaining({ deployment_id: '44444444-4444-4444-8444-444444444444' }),
      );
    } finally {
      post.mockRestore();
    }
  });

  it('the list cell says who pays, and an owner default says so', async () => {
    wrap(
      <FundedBy
        deployment={deployment({ kind: 'default', endpoint_typeid: 'x', name: 'eran default', exhausted: '' })}
      />,
    );
    expect(await screen.findByTestId('funded-by-44444444-4444-4444-8444-444444444444')).toHaveTextContent(
      'eran default (owner default)',
    );
  });
});

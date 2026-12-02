/**
 * `PayingProviderSetup` — starting an organization on an endpoint the person already has.
 *
 * The dropdown offers "Existing endpoint" next to the providers. It lists only the endpoints this person may
 * allocate from (the hub asks the same question again when the form is sent), needs no key, and sends the chosen id.
 */
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({
  setupFrom: vi.fn(),
  endpoints: [] as unknown[],
}));

vi.mock('@src/components/organization/budgets/use-budgets', () => ({
  useSetPayingProvider: () => ({ mutateAsync: vi.fn(), isPending: false }),
  useSwitchPayingProvider: () => ({ mutateAsync: vi.fn(), isPending: false }),
  useSetupOrgFromEndpoint: () => ({ mutateAsync: h.setupFrom, isPending: false }),
  useInvalidateBudgets: () => vi.fn(),
}));
vi.mock('@src/components/llm-endpoints/use-llm-endpoints', () => ({
  useLlmEndpoint: () => null,
  useLlmEndpointChain: () => ({ data: undefined }),
  useLlmEndpoints: () => ({ endpoints: h.endpoints }),
}));
vi.mock('@src/notifications', () => ({ notify: { success: vi.fn(), error: vi.fn() } }));

import { PayingProviderSetup } from '@src/components/organization/budgets/PayingProviderSetup';

Element.prototype.hasPointerCapture = () => false;
Element.prototype.setPointerCapture = () => {};
Element.prototype.releasePointerCapture = () => {};
Element.prototype.scrollIntoView = () => {};

const ORG_ID = '550e8400-e29b-41d4-a716-446655440000';
const org = {
  endpoint_id: null,
  is_root: false,
  provider: null,
  credential_hint: '',
  can_set_credential: true,
  can_set_up_budget: true,
};

function endpoint(id: string, name: string, opts: { allocate: boolean; expanded?: boolean; kind?: string }) {
  return {
    id,
    name,
    kind: opts.kind ?? 'root',
    provider: 'openai',
    isExpanded: () => opts.expanded ?? true,
    isAllowedAction: (action: string) => action === 'allocate' && opts.allocate,
  };
}

async function chooseExisting() {
  await userEvent.click(screen.getByTestId('org-root-provider'));
  await userEvent.click(await screen.findByTestId('org-root-provider-existing'));
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  h.endpoints = [];
});

describe('PayingProviderSetup — existing endpoint', () => {
  it('offers only the endpoints the person may allocate from', async () => {
    h.endpoints = [
      endpoint('a-1', 'Mine', { allocate: true }),
      endpoint('b-2', 'Read only', { allocate: false }),
      endpoint('c-3', 'Not expanded', { allocate: true, expanded: false }),
    ];
    render(<PayingProviderSetup orgId={ORG_ID} org={org} />);
    await chooseExisting();
    await userEvent.click(screen.getByTestId('org-root-source'));

    expect(await screen.findByTestId('org-root-source-a-1')).toBeTruthy();
    expect(screen.queryByTestId('org-root-source-b-2')).toBeNull();
    expect(screen.queryByTestId('org-root-source-c-3')).toBeNull();
  });

  it('sends the chosen endpoint and asks for no key', async () => {
    h.endpoints = [endpoint('a-1', 'Mine', { allocate: true })];
    h.setupFrom.mockResolvedValue({ endpoint_id: 'llm_endpoint-x', created: true, rebased: 0 });
    render(<PayingProviderSetup orgId={ORG_ID} org={org} />);
    await chooseExisting();
    expect(screen.queryByTestId('credential-input')).toBeNull();
    expect(screen.getByTestId<HTMLButtonElement>('org-root-activate').disabled).toBe(true);

    await userEvent.click(screen.getByTestId('org-root-source'));
    await userEvent.click(await screen.findByTestId('org-root-source-a-1'));
    await userEvent.click(screen.getByTestId('org-root-activate'));

    await waitFor(() => expect(h.setupFrom).toHaveBeenCalledWith({ orgId: ORG_ID, sourceEndpointId: 'a-1' }));
  });

  it('says so when there is nothing to draw on, and cannot be activated', async () => {
    render(<PayingProviderSetup orgId={ORG_ID} org={org} />);
    await chooseExisting();
    expect(screen.getByTestId('org-root-no-source')).toBeTruthy();
    expect(screen.getByTestId<HTMLButtonElement>('org-root-activate').disabled).toBe(true);
  });

  it('goes back to the key form when a provider is chosen again', async () => {
    render(<PayingProviderSetup orgId={ORG_ID} org={org} />);
    await chooseExisting();
    await userEvent.click(screen.getByTestId('org-root-provider'));
    await userEvent.click(await screen.findByTestId('org-root-provider-anthropic'));

    expect(screen.getByTestId('org-root-setup')).toBeTruthy();
    expect(screen.queryByTestId('org-root-from-endpoint')).toBeNull();
  });
});

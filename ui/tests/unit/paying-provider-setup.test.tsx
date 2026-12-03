/**
 * `PayingProviderSetup` — bringing your own provider key at the organization level.
 *
 * The whole point of this component: an admin creating a new organization and allocating money
 * never has to visit the expert LLM Endpoints page first. Submitting here is two hub calls in
 * sequence (create the root, then store the key on the id that returns) — and a failure in the
 * SECOND call must be distinguishable from a failure in the first, because the first one already
 * landed and re-submitting it would be wrong.
 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({
  mutateAsync: vi.fn(),
  switchAsync: vi.fn(),
  setCredential: vi.fn(),
  getChain: vi.fn(),
  invalidate: vi.fn(() => Promise.resolve()),
  del: vi.fn(() => Promise.resolve()),
  aliases: {} as Record<string, string>,
  chain: undefined as unknown,
}));

vi.mock('@src/components/organization/budgets/use-budgets', () => ({
  useSetPayingProvider: () => ({ mutateAsync: h.mutateAsync, isPending: false }),
  useSwitchPayingProvider: () => ({ mutateAsync: h.switchAsync, isPending: false }),
  useInvalidateBudgets: () => h.invalidate,
}));
// The note under the key field reads the row's own redirects; this suite has no query client.
vi.mock('@src/components/llm-endpoints/use-llm-endpoints', () => ({
  useLlmEndpoint: () => ({ filters: { aliases: h.aliases } }),
  useLlmEndpointChain: () => ({ data: h.chain }),
}));
vi.mock('@sdk', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return {
    ...actual,
    llmEndpointsService: {
      ...(actual.llmEndpointsService as object),
      setCredential: h.setCredential,
      getChain: h.getChain,
    },
    dataManager: { ...(actual.dataManager as object), delete: h.del },
  };
});

vi.mock('@src/notifications', () => ({ notify: { success: vi.fn(), error: vi.fn() } }));

import { PayingProviderSetup } from '@src/components/organization/budgets/PayingProviderSetup';

// Radix Select opens through pointer capture and keeps the active item in view; jsdom
// implements neither, so without these the provider dropdown never opens. Same stubs as
// `vibe-worker-select.test.tsx` — the unit tier's setup carries none of them.
Element.prototype.hasPointerCapture = () => false;
Element.prototype.setPointerCapture = () => {};
Element.prototype.releasePointerCapture = () => {};
Element.prototype.scrollIntoView = () => {};

const ORG_ID = '550e8400-e29b-41d4-a716-446655440000';
const ENDPOINT_TYPEID = 'llm_endpoint-550e8400-e29b-41d4-a716-446655440099';
const ENDPOINT_BARE = '550e8400-e29b-41d4-a716-446655440099';
// Real length and real prefixes: the field refuses a key whose SHAPE is wrong for the provider,
// so a toy string like 'sk-or-secret' is now (correctly) rejected before it is ever sent.
const ANTHROPIC_KEY = `sk-ant-api03-${'b'.repeat(40)}`;
const OPENROUTER_KEY = `sk-or-v1-${'a'.repeat(40)}`;

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  h.aliases = {};
  h.chain = undefined;
});

describe('PayingProviderSetup — no budget yet', () => {
  const org = {
    endpoint_id: null,
    is_root: false,
    provider: null,
    credential_hint: '',
    can_set_credential: true,
    can_set_up_budget: true,
  };

  it('defaults to the first provider and lets another be picked from the dropdown', async () => {
    const user = userEvent.setup();
    render(<PayingProviderSetup orgId={ORG_ID} org={org} />);

    expect(screen.getByTestId('org-root-provider').textContent).toContain('OpenRouter');
    await user.click(screen.getByTestId('org-root-provider'));
    await user.click(await screen.findByTestId('org-root-provider-anthropic'));
    expect(screen.getByTestId('org-root-provider').textContent).toContain('Anthropic');
  });

  it('does nothing when Activate is pressed with no key typed', () => {
    render(<PayingProviderSetup orgId={ORG_ID} org={org} />);
    expect(screen.getByTestId('org-root-activate')).toHaveProperty('disabled', true);
    expect(h.mutateAsync).not.toHaveBeenCalled();
  });

  it('creates the root then stores the key, in that order, with the chosen provider', async () => {
    h.mutateAsync.mockResolvedValue({ endpoint_id: ENDPOINT_TYPEID, created: true, rebased: 0 });
    h.setCredential.mockResolvedValue({
      ok: true,
      credential_hint: '****abcd',
      can_set_credential: true,
      can_set_up_budget: true,
    });
    const user = userEvent.setup();
    render(<PayingProviderSetup orgId={ORG_ID} org={org} />);

    await user.click(screen.getByTestId('org-root-provider'));
    await user.click(await screen.findByTestId('org-root-provider-anthropic'));
    fireEvent.change(screen.getByTestId('credential-input'), { target: { value: ANTHROPIC_KEY } });
    fireEvent.click(screen.getByTestId('org-root-activate'));

    await waitFor(() => expect(h.setCredential).toHaveBeenCalled());
    expect(h.mutateAsync).toHaveBeenCalledWith({
      orgId: ORG_ID,
      provider: 'anthropic',
      baseUrl: 'https://api.anthropic.com',
    });
    expect(h.setCredential).toHaveBeenCalledWith(ENDPOINT_BARE, ANTHROPIC_KEY);
    // The order matters: the key can only be stored once the id creating it returns.
    const rootCallOrder = h.mutateAsync.mock.invocationCallOrder[0];
    const credentialCallOrder = h.setCredential.mock.invocationCallOrder[0];
    expect(rootCallOrder).toBeLessThan(credentialCallOrder);
  });

  it('takes a Vertex API key with a typed project, and says it reaches Gemini only', async () => {
    h.mutateAsync.mockResolvedValue({ endpoint_id: ENDPOINT_TYPEID, created: true, rebased: 0 });
    h.setCredential.mockResolvedValue({
      ok: true,
      credential_hint: '****abcd',
      can_set_credential: true,
      can_set_up_budget: true,
    });
    const user = userEvent.setup();
    render(<PayingProviderSetup orgId={ORG_ID} org={org} />);
    await user.click(screen.getByTestId('org-root-provider'));
    await user.click(await screen.findByTestId('org-root-provider-vertex'));
    const apiKey = `AQ.${'A'.repeat(50)}`;
    fireEvent.change(screen.getByTestId('credential-input'), { target: { value: apiKey } });

    expect(screen.getByTestId('org-root-vertex-api-key-hint').textContent).toMatch(/Gemini models only/);
    // No project yet: the URL cannot be built, so Activate waits.
    expect(screen.getByTestId('org-root-activate')).toHaveProperty('disabled', true);
    fireEvent.change(screen.getByTestId('org-root-vertex-project'), { target: { value: 'acme-prod' } });
    fireEvent.click(screen.getByTestId('org-root-activate'));

    await waitFor(() => expect(h.setCredential).toHaveBeenCalledWith(ENDPOINT_BARE, apiKey));
    expect(h.mutateAsync).toHaveBeenCalledWith({
      orgId: ORG_ID,
      provider: 'vertex',
      baseUrl: 'https://aiplatform.googleapis.com/v1/projects/acme-prod/locations/global',
    });
  });

  it('trims the key before sending it', async () => {
    h.mutateAsync.mockResolvedValue({ endpoint_id: ENDPOINT_TYPEID, created: true, rebased: 0 });
    h.setCredential.mockResolvedValue({
      ok: true,
      credential_hint: '****abcd',
      can_set_credential: true,
      can_set_up_budget: true,
    });
    render(<PayingProviderSetup orgId={ORG_ID} org={org} />);

    fireEvent.change(screen.getByTestId('credential-input'), { target: { value: `  ${OPENROUTER_KEY}  ` } });
    fireEvent.click(screen.getByTestId('org-root-activate'));

    await waitFor(() => expect(h.setCredential).toHaveBeenCalledWith(ENDPOINT_BARE, OPENROUTER_KEY));
  });

  it('reports it distinctly when the root is created but the key fails to store', async () => {
    h.mutateAsync.mockResolvedValue({ endpoint_id: ENDPOINT_TYPEID, created: true, rebased: 0 });
    h.setCredential.mockRejectedValue(new Error('network blip'));
    render(<PayingProviderSetup orgId={ORG_ID} org={org} />);

    fireEvent.change(screen.getByTestId('credential-input'), { target: { value: OPENROUTER_KEY } });
    fireEvent.click(screen.getByTestId('org-root-activate'));

    await waitFor(() => expect(h.setCredential).toHaveBeenCalled());
    // The mutation resolved (the root exists); only the key call rejected. Nothing here re-throws
    // that as "could not create the organization".
    expect(h.mutateAsync).toHaveBeenCalledTimes(1);
  });

  it('reports plainly when creating the root itself fails, and never calls setCredential', async () => {
    h.mutateAsync.mockRejectedValue(new Error('this organization already draws its budget from a shared pool'));
    render(<PayingProviderSetup orgId={ORG_ID} org={org} />);

    fireEvent.change(screen.getByTestId('credential-input'), { target: { value: OPENROUTER_KEY } });
    fireEvent.click(screen.getByTestId('org-root-activate'));

    await waitFor(() => expect(h.mutateAsync).toHaveBeenCalled());
    expect(h.setCredential).not.toHaveBeenCalled();
  });
});

/**
 * The budgets action answers with a PREFIXED typeid; the credential calls build
 * `new TypeId('llm_endpoint', id)` and want the BARE uuid. Passing the prefixed form through made
 * that constructor throw inside the service call before any HTTP — a dead Save button, no network
 * request, and `Invalid (0)` from Test's own catch.
 */
describe("PayingProviderSetup — Vertex on Flowpad's own Google identity (no key)", () => {
  const org = {
    endpoint_id: null,
    is_root: false,
    provider: null,
    credential_hint: '',
    can_set_credential: true,
    can_set_up_budget: true,
    hub_identity_available: true,
  };

  async function chooseVertexWithoutKey(user: ReturnType<typeof userEvent.setup>) {
    render(<PayingProviderSetup orgId={ORG_ID} org={org} />);
    await user.click(screen.getByTestId('org-root-provider'));
    await user.click(await screen.findByTestId('org-root-provider-vertex'));
    await user.click(screen.getByTestId('org-root-hub-identity-toggle'));
  }

  it('offers nothing new when the hub says the choice is not available to this person', async () => {
    const user = userEvent.setup();
    render(<PayingProviderSetup orgId={ORG_ID} org={{ ...org, hub_identity_available: false }} />);
    await user.click(screen.getByTestId('org-root-provider'));
    await user.click(await screen.findByTestId('org-root-provider-vertex'));
    expect(screen.queryByTestId('org-root-hub-identity-toggle')).toBeNull();
    expect(screen.getByTestId('credential-input')).toBeTruthy();
  });

  it('offers nothing when the hub does not send the field at all (an older hub)', async () => {
    const user = userEvent.setup();
    const older: Partial<typeof org> = { ...org };
    delete older.hub_identity_available;
    render(<PayingProviderSetup orgId={ORG_ID} org={older as typeof org} />);
    await user.click(screen.getByTestId('org-root-provider'));
    await user.click(await screen.findByTestId('org-root-provider-vertex'));
    expect(screen.queryByTestId('org-root-hub-identity-toggle')).toBeNull();
  });

  it('offers the choice to a person the hub says may use it, and to nobody else', async () => {
    const user = userEvent.setup();
    const { rerender } = render(<PayingProviderSetup orgId={ORG_ID} org={org} />);
    await user.click(screen.getByTestId('org-root-provider'));
    await user.click(await screen.findByTestId('org-root-provider-vertex'));
    expect(screen.getByTestId('org-root-hub-identity-toggle')).toBeTruthy();
    rerender(<PayingProviderSetup orgId={ORG_ID} org={{ ...org, hub_identity_available: false }} />);
    expect(screen.queryByTestId('org-root-hub-identity-toggle')).toBeNull();
  });

  it('offers the choice only for Vertex', async () => {
    const user = userEvent.setup();
    render(<PayingProviderSetup orgId={ORG_ID} org={org} />);
    await user.click(screen.getByTestId('org-root-provider'));
    await user.click(await screen.findByTestId('org-root-provider-anthropic'));
    expect(screen.queryByTestId('org-root-hub-identity-toggle')).toBeNull();
  });

  it('creates the root with no key, never stores one, and says so when the hub granted it', async () => {
    h.mutateAsync.mockResolvedValue({ endpoint_id: ENDPOINT_TYPEID, created: true, rebased: 0 });
    h.getChain.mockResolvedValue({ hops: [{ id: ENDPOINT_BARE, has_credential: true }] });
    const user = userEvent.setup();
    await chooseVertexWithoutKey(user);
    expect(screen.getByTestId('org-root-hub-identity')).toBeTruthy();
    expect(screen.queryByTestId('credential-input')).toBeNull();
    fireEvent.click(screen.getByTestId('org-root-activate'));

    await waitFor(() => expect(h.getChain).toHaveBeenCalledWith(ENDPOINT_BARE));
    expect(h.mutateAsync).toHaveBeenCalledWith(expect.objectContaining({ orgId: ORG_ID, provider: 'vertex' }));
    expect(h.setCredential).not.toHaveBeenCalled();
    const { notify } = await import('@src/notifications');
    await waitFor(() => expect(notify.success).toHaveBeenCalled());
    expect(notify.error).not.toHaveBeenCalled();
  });

  it('says it was not granted when the root reports no credential, and stores no key', async () => {
    h.mutateAsync.mockResolvedValue({ endpoint_id: ENDPOINT_TYPEID, created: true, rebased: 0 });
    h.getChain.mockResolvedValue({ hops: [{ id: ENDPOINT_BARE, has_credential: false }] });
    const user = userEvent.setup();
    await chooseVertexWithoutKey(user);
    fireEvent.click(screen.getByTestId('org-root-activate'));

    const { notify } = await import('@src/notifications');
    await waitFor(() => expect(notify.error).toHaveBeenCalled());
    expect(notify.success).not.toHaveBeenCalled();
    expect(h.setCredential).not.toHaveBeenCalled();
  });

  it('says the organization was created, not that activation failed, when the status read fails', async () => {
    h.mutateAsync.mockResolvedValue({ endpoint_id: ENDPOINT_TYPEID, created: true, rebased: 0 });
    h.getChain.mockRejectedValue(new Error('hub blip'));
    const user = userEvent.setup();
    await chooseVertexWithoutKey(user);
    fireEvent.click(screen.getByTestId('org-root-activate'));

    const { notify } = await import('@src/notifications');
    await waitFor(() => expect(notify.error).toHaveBeenCalled());
    const title = vi.mocked(notify.error).mock.calls[0][0].title;
    expect(title).toMatch(/created, but its status could not be read/);
    expect(title).not.toMatch(/Could not activate/);
    expect(h.invalidate).toHaveBeenCalled();
    expect(h.setCredential).not.toHaveBeenCalled();
  });

  it('tells a person who was not granted to ask an admin or add a key, and stores nothing', async () => {
    h.mutateAsync.mockResolvedValue({ endpoint_id: ENDPOINT_TYPEID, created: true, rebased: 0 });
    h.getChain.mockResolvedValue({ hops: [{ id: ENDPOINT_BARE, has_credential: false }] });
    const user = userEvent.setup();
    await chooseVertexWithoutKey(user);
    fireEvent.click(screen.getByTestId('org-root-activate'));

    const { notify } = await import('@src/notifications');
    await waitFor(() => expect(notify.error).toHaveBeenCalled());
    expect(vi.mocked(notify.error).mock.calls[0][0].message).toMatch(/Ask an admin to grant it/);
    expect(h.setCredential).not.toHaveBeenCalled();
  });

  it('goes back to the key form when the choice is undone', async () => {
    const user = userEvent.setup();
    await chooseVertexWithoutKey(user);
    await user.click(screen.getByTestId('org-root-hub-identity-toggle'));
    expect(screen.getByTestId('credential-input')).toBeTruthy();
    expect(screen.getByTestId('org-root-activate')).toHaveProperty('disabled', true);
  });
});

describe('PayingProviderSetup — the hub sends a prefixed typeid, the credential calls want a bare id', () => {
  it('hands CredentialField the bare uuid for an org that already has a root', () => {
    render(
      <PayingProviderSetup
        orgId={ORG_ID}
        org={{
          endpoint_id: ENDPOINT_TYPEID,
          is_root: true,
          provider: 'openai',
          credential_hint: '',
          can_set_credential: true,
          can_set_up_budget: true,
        }}
      />,
    );

    fireEvent.change(screen.getByTestId('credential-input'), { target: { value: `sk-proj-${'c'.repeat(40)}` } });
    fireEvent.click(screen.getByTestId('credential-save'));

    expect(h.setCredential).toHaveBeenCalledWith(ENDPOINT_BARE, `sk-proj-${'c'.repeat(40)}`);
  });
});

describe('PayingProviderSetup — already a root', () => {
  /**
   * The provider control is SHOWN and disabled, not hidden. The hub refuses to change
   * `provider`/`base_url` once the endpoint exists, so an open dropdown would be a form that lies —
   * but hiding it answers "which provider is this org on?" with nothing. Disabled says both, and
   * matches what the expert dialog does on edit.
   */
  it('shows the provider, locked, alongside the masked hint', () => {
    render(
      <PayingProviderSetup
        orgId={ORG_ID}
        org={{
          endpoint_id: ENDPOINT_TYPEID,
          is_root: true,
          provider: 'openai',
          credential_hint: '****z9z9',
          can_set_credential: true,
          can_set_up_budget: true,
        }}
      />,
    );

    expect(screen.getByTestId('org-root-key')).toBeTruthy();
    const picker = screen.getByTestId<HTMLButtonElement>('org-root-provider');
    expect(picker.textContent).toContain('OpenAI');
    expect(picker.disabled).toBe(true);
    expect(screen.getByTestId<HTMLInputElement>('credential-input').placeholder).toMatch(/replace/i);
  });

  it('shows the stored hint that arrives AFTER the field mounted (budget just created)', () => {
    const root = {
      endpoint_id: ENDPOINT_TYPEID,
      is_root: true,
      provider: 'vertex',
      credential_hint: '',
      can_set_credential: true,
      can_set_up_budget: true,
    };
    const { rerender } = render(<PayingProviderSetup orgId={ORG_ID} org={root} />);
    expect(screen.queryByTestId('credential-hint')).toBeNull();

    // The create flow stores the key and refetches: the same mounted field gets the new hint.
    rerender(
      <PayingProviderSetup
        orgId={ORG_ID}
        org={{ ...root, credential_hint: 'service account llm@acme-prod.iam.gserviceaccount.com' }}
      />,
    );
    expect(screen.getByTestId('credential-hint').textContent).toContain('llm@acme-prod');
  });

  it('cannot be opened when locked — a disabled trigger reveals no options', async () => {
    const user = userEvent.setup();
    render(
      <PayingProviderSetup
        orgId={ORG_ID}
        org={{
          endpoint_id: ENDPOINT_TYPEID,
          is_root: true,
          provider: 'openai',
          credential_hint: '****z9z9',
          can_set_credential: true,
          can_set_up_budget: true,
        }}
      />,
    );

    await user.click(screen.getByTestId('org-root-provider'));
    expect(screen.queryByTestId('org-root-provider-anthropic')).toBeNull();
  });

  it('offers no provider chip when the org has a root but no key stored yet', () => {
    render(
      <PayingProviderSetup
        orgId={ORG_ID}
        org={{
          endpoint_id: ENDPOINT_TYPEID,
          is_root: true,
          provider: null,
          credential_hint: '',
          can_set_credential: true,
          can_set_up_budget: true,
        }}
      />,
    );
    expect(screen.getByTestId('org-root-key')).toBeTruthy();
    expect(screen.getByTestId<HTMLInputElement>('credential-input').placeholder).toMatch(/paste/i);
  });
});

/**
 * `provider` and `base_url` are in the hub's `_immutable_update`, so moving an organization to a
 * different provider means deleting its root and building another. Deleting the stored KEY does
 * not do that — it clears the credential and leaves the endpoint — which is why a key delete looks
 * like it changes nothing about the locked dropdown. This is the control that actually does it.
 */
describe("PayingProviderSetup — a root on Flowpad's own Google identity", () => {
  const root = {
    endpoint_id: ENDPOINT_TYPEID,
    is_root: true,
    provider: 'vertex',
    credential_hint: '',
    can_set_credential: true,
    can_set_up_budget: true,
  };
  const chainWith = (hop: Record<string, unknown>) => ({
    hops: [{ id: ENDPOINT_BARE, is_root: true, ...hop }],
  });

  it('says no key is needed, and offers no key field to save into', () => {
    h.chain = chainWith({ has_credential: true });
    render(<PayingProviderSetup orgId={ORG_ID} org={root} />);

    expect(screen.getByTestId('org-root-hub-identity')).toBeTruthy();
    expect(screen.queryByTestId('credential-field')).toBeNull();
    expect(screen.getByTestId('org-root-replace')).toBeTruthy();
  });

  it('keeps the key field for a Vertex root that reports no credential', () => {
    h.chain = chainWith({ has_credential: false });
    render(<PayingProviderSetup orgId={ORG_ID} org={root} />);

    expect(screen.queryByTestId('org-root-hub-identity')).toBeNull();
    expect(screen.getByTestId('credential-field')).toBeTruthy();
  });

  it('keeps the key field while the chain has not loaded', () => {
    render(<PayingProviderSetup orgId={ORG_ID} org={root} />);
    expect(screen.queryByTestId('org-root-hub-identity')).toBeNull();
    expect(screen.getByTestId('credential-field')).toBeTruthy();
  });

  it('keeps the key field once a key is stored', () => {
    h.chain = chainWith({ has_credential: true });
    render(<PayingProviderSetup orgId={ORG_ID} org={{ ...root, credential_hint: 'service account x@y.iam' }} />);
    expect(screen.queryByTestId('org-root-hub-identity')).toBeNull();
    expect(screen.getByTestId('credential-field')).toBeTruthy();
  });

  it('never says it for another provider', () => {
    h.chain = chainWith({ has_credential: true });
    render(<PayingProviderSetup orgId={ORG_ID} org={{ ...root, provider: 'openai' }} />);
    expect(screen.queryByTestId('org-root-hub-identity')).toBeNull();
  });
});

describe('PayingProviderSetup — moving to a different provider', () => {
  const root = {
    endpoint_id: ENDPOINT_TYPEID,
    is_root: true,
    provider: 'openrouter',
    credential_hint: '****wxyz',
    can_set_credential: true,
    can_set_up_budget: true,
  };

  it('switches the SAME root in place, then stores the new key on it — nothing is deleted', async () => {
    h.switchAsync.mockResolvedValue({
      endpoint_id: ENDPOINT_TYPEID,
      switched: true,
      provider: 'anthropic',
      needs_model_change: [],
    });
    h.setCredential.mockResolvedValue({});
    render(<PayingProviderSetup orgId={ORG_ID} org={root} />);

    fireEvent.click(screen.getByTestId('org-root-replace'));
    await userEvent.click(screen.getByTestId('org-root-provider'));
    await userEvent.click(await screen.findByTestId('org-root-provider-anthropic'));
    await userEvent.type(screen.getByTestId('credential-input'), ANTHROPIC_KEY);
    fireEvent.click(screen.getByTestId('org-root-switch'));

    await waitFor(() => expect(h.switchAsync).toHaveBeenCalled());
    expect(h.switchAsync.mock.calls[0][0]).toEqual(expect.objectContaining({ orgId: ORG_ID, provider: 'anthropic' }));
    await waitFor(() => expect(h.setCredential).toHaveBeenCalledWith(ENDPOINT_BARE, ANTHROPIC_KEY));
    expect(h.mutateAsync).not.toHaveBeenCalled(); // not the create call
    expect(h.del).not.toHaveBeenCalled(); // the tree below is not removed
    expect(screen.queryByTestId('org-root-needs-model')).toBeNull();
  });

  it('tells the admin which teams need a new model when the new provider does not offer theirs', async () => {
    h.switchAsync.mockResolvedValue({
      endpoint_id: ENDPOINT_TYPEID,
      switched: true,
      provider: 'vertex',
      needs_model_change: [
        {
          endpoint_id: 'llm_endpoint-1',
          name: 'Engineering budget',
          scope_name: 'Engineering',
          models: ['anthropic/claude-haiku-5.5'],
        },
      ],
    });
    h.setCredential.mockResolvedValue({});
    render(<PayingProviderSetup orgId={ORG_ID} org={root} />);

    fireEvent.click(screen.getByTestId('org-root-replace'));
    await userEvent.click(screen.getByTestId('org-root-provider'));
    await userEvent.click(await screen.findByTestId('org-root-provider-anthropic'));
    await userEvent.type(screen.getByTestId('credential-input'), ANTHROPIC_KEY);
    fireEvent.click(screen.getByTestId('org-root-switch'));

    const popup = await screen.findByText(/Choose a model for these teams/);
    expect(popup).toBeTruthy();
    expect(document.body.textContent).toContain('Engineering (anthropic/claude-haiku-5.5)');
  });

  it('can be cancelled without touching anything', () => {
    render(<PayingProviderSetup orgId={ORG_ID} org={root} />);
    fireEvent.click(screen.getByTestId('org-root-replace'));
    fireEvent.click(screen.getByTestId('org-root-switch-cancel'));
    expect(h.switchAsync).not.toHaveBeenCalled();
    expect(screen.getByTestId('org-root-key')).toBeTruthy();
  });

  it('offers the way out even while a key is still stored', () => {
    render(<PayingProviderSetup orgId={ORG_ID} org={root} />);
    expect(screen.getByTestId('org-root-replace')).toBeTruthy();
  });
});

describe('PayingProviderSetup — an existing shared-pool chain', () => {
  it('explains that bringing a key is unavailable, and offers no form', () => {
    render(
      <PayingProviderSetup
        orgId={ORG_ID}
        org={{
          endpoint_id: ENDPOINT_TYPEID,
          is_root: false,
          provider: null,
          credential_hint: '',
          can_set_credential: true,
          can_set_up_budget: true,
        }}
      />,
    );

    expect(screen.getByTestId('org-root-legacy-chain')).toBeTruthy();
    expect(screen.queryByTestId('org-root-setup')).toBeNull();
    expect(screen.queryByTestId('org-root-key')).toBeNull();
  });
});

describe("PayingProviderSetup — the provider's suggested redirects", () => {
  const root = {
    endpoint_id: ENDPOINT_TYPEID,
    is_root: true,
    provider: 'vertex',
    credential_hint: 'service account llm@acme-prod.iam.gserviceaccount.com',
    can_set_credential: true,
    can_set_up_budget: true,
  };

  it('says what was suggested once the key is stored, naming the families it redirects', () => {
    h.aliases = { 'anthropic/claude-opus-*': 'google/gemini-3.1-pro-preview', 'claude-*': 'google/gemini-3.5-flash' };
    render(<PayingProviderSetup orgId={ORG_ID} org={root} />);

    const note = screen.getByTestId('org-root-redirects').textContent ?? '';
    expect(note).toMatch(/Suggested for this provider/);
    expect(note).toContain('claude');
    expect(note).toContain('gemini');
    expect(note).toMatch(/Advanced/);
  });

  it('shows nothing when the row carries no cross-family redirect, or before a key is stored', () => {
    render(<PayingProviderSetup orgId={ORG_ID} org={root} />);
    expect(screen.queryByTestId('org-root-redirects')).toBeNull();
    cleanup();

    h.aliases = { 'claude-*': 'google/gemini-3.5-flash' };
    render(<PayingProviderSetup orgId={ORG_ID} org={{ ...root, credential_hint: '' }} />);
    expect(screen.queryByTestId('org-root-redirects')).toBeNull();
  });
});

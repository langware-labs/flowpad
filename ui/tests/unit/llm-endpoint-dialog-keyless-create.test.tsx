/**
 * The expert "New endpoint" dialog and Flowpad's own Google identity. A person the hub offers the identity URL to may
 * start a Vertex root with no key: the dialog then sends that URL as the root's base URL and stores no key. For
 * everyone else nothing changes: no toggle, the key field, the ordinary base URL.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const URL_OFFERED = 'https://aiplatform.googleapis.com/v1/projects/langware/locations/global';

const h = vi.hoisted(() => ({
  save: vi.fn(),
  setCredential: vi.fn(() => Promise.resolve({ ok: true, credential_hint: '****1234' })),
  identityUrl: vi.fn(),
  onOpenChange: vi.fn(),
}));

vi.mock('@sdk', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return {
    ...actual,
    dataManager: { ...(actual.dataManager as object), save: h.save },
    budgetsService: { ...(actual.budgetsService as object), hubIdentityBaseUrl: h.identityUrl },
    llmEndpointsService: {
      ...(actual.llmEndpointsService as object),
      setCredential: h.setCredential,
      getModelConfig: vi.fn(() =>
        Promise.resolve({ endpoint_typeid: 'x', tiers: {}, default_model: 'md', effective_default_model: 'm' }),
      ),
    },
  };
});
vi.mock('@src/notifications', () => ({ notify: { success: vi.fn(), error: vi.fn() } }));

import { LlmEndpointDialog } from '@src/components/llm-endpoints/LlmEndpointDialog';

function renderDialog() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <LlmEndpointDialog open onOpenChange={h.onOpenChange} all={[]} />
    </QueryClientProvider>,
  );
}

describe('LlmEndpointDialog: keyless Vertex create', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    h.save.mockImplementation((typeId: { id: string }) => Promise.resolve({ id: typeId.id }));
  });
  afterEach(() => cleanup());

  it('an allowed person can start a Vertex root with no key: the identity URL is sent and no key is stored', async () => {
    h.identityUrl.mockResolvedValue(URL_OFFERED);
    renderDialog();
    await userEvent.type(screen.getByTestId('llm-name'), 'Team Vertex');
    await userEvent.click(screen.getByTestId('provider-vertex'));
    await userEvent.click(await screen.findByTestId('hub-identity-toggle'));

    expect(screen.getByTestId('hub-identity-note')).toBeTruthy();
    expect(screen.queryByTestId('credential-input')).toBeNull();
    expect(screen.getByTestId<HTMLInputElement>('llm-base-url').value).toBe(URL_OFFERED);

    await userEvent.click(screen.getByTestId('llm-submit'));
    await waitFor(() => expect(h.save).toHaveBeenCalledOnce());
    expect(h.save.mock.calls[0][2]).toMatchObject({ provider: 'vertex', base_url: URL_OFFERED });
    expect(h.setCredential).not.toHaveBeenCalled();
  });

  it('"I have a key after all" brings the key field and the ordinary base URL back', async () => {
    h.identityUrl.mockResolvedValue(URL_OFFERED);
    renderDialog();
    await userEvent.type(screen.getByTestId('llm-name'), 'Team Vertex');
    await userEvent.click(screen.getByTestId('provider-vertex'));
    const toggle = await screen.findByTestId('hub-identity-toggle');
    await userEvent.click(toggle);
    await userEvent.click(toggle);

    expect(screen.queryByTestId('hub-identity-note')).toBeNull();
    expect(screen.getByTestId('credential-input')).toBeTruthy();
    expect(screen.getByTestId<HTMLInputElement>('llm-base-url').value).not.toBe(URL_OFFERED);
  });

  it('a person the hub does not offer the identity to sees no toggle and the key field', async () => {
    h.identityUrl.mockResolvedValue(null);
    renderDialog();
    await userEvent.click(screen.getByTestId('provider-vertex'));
    await waitFor(() => expect(h.identityUrl).toHaveBeenCalled());
    expect(screen.queryByTestId('hub-identity-toggle')).toBeNull();
    expect(screen.getByTestId('credential-input')).toBeTruthy();
  });

  it('other providers never offer the toggle, even to an allowed person', async () => {
    h.identityUrl.mockResolvedValue(URL_OFFERED);
    renderDialog();
    await userEvent.click(screen.getByTestId('provider-openai'));
    expect(screen.queryByTestId('hub-identity-toggle')).toBeNull();
  });

  it('a hub that cannot answer leaves the dialog as it always was', async () => {
    h.identityUrl.mockRejectedValue(new Error('older hub'));
    renderDialog();
    await userEvent.click(screen.getByTestId('provider-vertex'));
    await waitFor(() => expect(h.identityUrl).toHaveBeenCalled());
    expect(screen.queryByTestId('hub-identity-toggle')).toBeNull();
    expect(screen.getByTestId('credential-input')).toBeTruthy();
  });
});

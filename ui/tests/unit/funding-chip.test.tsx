/**
 * `FundingChip` — who is paying for the next agent run, in the footer.
 *
 * The assertions here are all about ONE rule: the chip renders the resolver's answer and
 * nothing it derived itself. That is the bug it exists to prevent — a box pinned to an
 * OpenRouter key while a Max subscription sat signed in and idle, with nothing on screen
 * saying so, because every surface re-derived "what funds this" from `Capability.auth_mode`
 * (the preference the user STATED) instead of from `resolved` (the verdict the resolver
 * REACHED). Those two disagree exactly when it matters.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { LLMSourceAuthority, LLMSourceOrigin } from '@sdk';

import type { LLMEndpointOffer, LLMFundingStatus, LLMSource } from '@sdk';

const h = vi.hoisted(() => ({
  status: vi.fn<() => Promise<LLMFundingStatus | null>>(),
  select: vi.fn(),
  setReferenceKind: vi.fn(),
  loading: vi.fn(() => false),
  glow: vi.fn(),
}));

vi.mock('@sdk', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return {
    ...actual,
    llmSourcesService: { status: h.status, select: h.select },
    capabilityManager: { setReferenceKind: h.setReferenceKind, load: vi.fn() },
  };
});

vi.mock('@src/components/llm-sources/use-llm-sources', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return { ...actual, useLlmSources: () => ({ status: h.status(), isLoading: h.loading() }) };
});

vi.mock('@src/lib/animate-glow', () => ({ animateGlow: h.glow }));

vi.mock('@src/contexts/HarnessCapabilitiesContext', () => ({
  useDefaultWorkerType: () => 'claude_code',
}));

vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openPage: vi.fn() } }),
}));

import { useWizardStore } from '@src/components/token-source/token-source-store';
import { FundingChip } from '@src/components/funding-chip/FundingChip';

const KIND = 'harness.claude.cli';
const DEVICE = 'llm_endpoint-device-1';
const KEY = 'llm_endpoint-key-1';
const HUB = 'llm_endpoint-hub-1';

function endpoint(id: string, kind: string, over: Partial<LLMEndpointOffer> = {}): LLMEndpointOffer {
  return {
    id,
    name: id,
    provider: kind === 'device' ? '' : 'openrouter',
    enabled: true,
    credential_hint: '',
    invoke_path: '',
    kind,
    secret_name: '',
    tiers: {},
    invocable: kind !== 'device',
    base_url: '',
    filters: {} as LLMEndpointOffer['filters'],
    limits: {} as LLMEndpointOffer['limits'],
    is_mine: null,
    ...over,
  };
}

function source(typeid: string, over: Partial<LLMSource> = {}): LLMSource {
  return {
    endpoint_typeid: typeid,
    name: typeid,
    detail: '',
    eligible: true,
    reason: '',
    auto: true,
    authority: LLMSourceAuthority.Cached,
    rank: 0,
    origin: LLMSourceOrigin.Default,
    ...over,
  };
}

function statusWith(resolvedTypeid: string | null, over: Partial<LLMFundingStatus> = {}): LLMFundingStatus {
  const resolved = resolvedTypeid ? source(resolvedTypeid, { origin: LLMSourceOrigin.User }) : null;
  return {
    available: [],
    endpoint_typeid: null,
    invoke_url: null,
    name: null,
    provider: null,
    hub_logged_in: true,
    hub_user_typeid: 'user-1',
    sources: {
      [KIND]: [
        source(DEVICE, { name: 'claude device login', rank: 0, detail: 'signed in' }),
        source(KEY, { name: 'openrouter key', rank: 10 }),
        source(HUB, { name: 'Team pool', rank: 20 }),
      ],
    },
    resolved: { [KIND]: resolved },
    blocked: { [KIND]: '' },
    endpoints: {
      [DEVICE]: endpoint(DEVICE, 'device'),
      [KEY]: endpoint(KEY, 'api_key'),
      [HUB]: endpoint(HUB, 'hub', { is_mine: true }),
    },
    active_for: [],
    ...over,
  };
}

const chip = () => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <FundingChip />
  </QueryClientProvider>
);
const renderChip = () => render(chip());

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('FundingChip', () => {
  it('names the harness AND the funding kind, from the resolver s answer', async () => {
    h.status.mockReturnValue(statusWith(KEY) as never);
    renderChip();
    await waitFor(() =>
      expect(screen.getByTestId('funding-chip-trigger').getAttribute('title')).toBe(
        'Claude · Funded by a stored API key',
      ),
    );
  });

  it('reads the kind off the RESOLVED endpoint, not off the highest-ranked offer', async () => {
    // The device login is rank 0 and `auto`, so anything deriving the answer from the offer
    // list would say "subscription". `resolved` says the key, and the key is what pays.
    h.status.mockReturnValue(statusWith(KEY) as never);
    renderChip();
    await waitFor(() =>
      expect(screen.getByTestId('funding-chip-trigger').getAttribute('title')).toContain('stored API key'),
    );
  });

  it('says nothing funds the harness, in the backend s own words', async () => {
    h.status.mockReturnValue(
      statusWith(null, { blocked: { [KIND]: 'claude is set to use a budget that no longer exists' } }) as never,
    );
    renderChip();
    await waitFor(() =>
      expect(screen.getByTestId('funding-chip-trigger').getAttribute('title')).toBe(
        'Claude · claude is set to use a budget that no longer exists',
      ),
    );
  });

  it('flashes a red background only when no LLM source funds the harness', async () => {
    h.status.mockReturnValue(statusWith(null) as never);
    renderChip();
    const chip = await screen.findByTestId('funding-chip-trigger');
    expect(chip.getAttribute('data-unfunded')).toBe('true');
    expect(chip.className).toContain('animate-unfunded-flash');

    cleanup();
    h.status.mockReturnValue(statusWith(KEY) as never);
    renderChip();
    const funded = await screen.findByTestId('funding-chip-trigger');
    expect(funded.getAttribute('data-unfunded')).toBeNull();
    expect(funded.className).not.toContain('animate-unfunded-flash');
  });

  it('shows the default harness AND the one word for what funds it, the modal row s word', async () => {
    h.status.mockReturnValue(statusWith(KEY) as never);
    renderChip();
    await waitFor(() => expect(screen.getByTestId('funding-chip-word').textContent).toBe('API key'));
    // The harness mark is still there beside the word.
    expect(screen.getByTestId('funding-chip-trigger').textContent).toBe('API key');

    cleanup();
    h.status.mockReturnValue(statusWith(DEVICE) as never);
    renderChip();
    await waitFor(() => expect(screen.getByTestId('funding-chip-word').textContent).toBe('Plan'));

    cleanup();
    h.status.mockReturnValue(statusWith(null) as never);
    renderChip();
    await waitFor(() => expect(screen.getByTestId('funding-chip-word').textContent).toBe('No source'));
  });

  it('glows for five seconds when what pays changes, not on the first answer', () => {
    h.status.mockReturnValue(statusWith(null) as never);
    const { rerender } = renderChip();
    rerender(chip());
    expect(h.glow).not.toHaveBeenCalled();
    h.status.mockReturnValue(statusWith(HUB) as never);
    rerender(chip());
    expect(h.glow).toHaveBeenCalledTimes(1);
    expect(h.glow).toHaveBeenCalledWith(screen.getByTestId('funding-chip-trigger'), 5000);
  });

  it('opens the token source wizard for Claude', () => {
    h.status.mockReturnValue(statusWith(HUB) as never);
    renderChip();
    screen.getByTestId('funding-chip-trigger').click();
    expect(useWizardStore.getState().payload).toEqual({ kind: KIND });
  });

  it('holds its place while the box has not answered yet, without claiming a kind', async () => {
    // The two nulls are different. A slow read must not make the chip pop in late and shove
    // the version chip sideways, but it must also not name a funding kind nobody has stated.
    h.loading.mockReturnValue(true);
    h.status.mockReturnValue(null as never);
    renderChip();
    await waitFor(() => expect(screen.getByTestId('funding-chip-pending')).toBeTruthy());
    expect(screen.queryByTestId('funding-chip-trigger')).toBeNull();
  });

  it('renders nothing at all where there is no box to ask', async () => {
    h.status.mockReturnValue(null as never);
    const { container } = renderChip();
    await waitFor(() => expect(container.querySelector('[data-testid="funding-chip-trigger"]')).toBeNull());
  });
});

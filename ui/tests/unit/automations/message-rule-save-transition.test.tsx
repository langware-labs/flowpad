/**
 * After saving a new message rule, React Router v7 updates the URL before its
 * startTransition commits the swap from `creating=message` to `trigger=<id>`.
 * While the unsaved form is still mounted during that transition, Try and Save
 * must stay locked so clicking Try cannot fire a duplicate create instead of
 * waiting for the saved rule's page to mount and call `decideOnRecent`.
 */
import { i18n } from '@lingui/core';
import { I18nProvider } from '@lingui/react';
import { Agent, Trigger } from '@sdk';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import '@src/i18n-init';

const nav = vi.hoisted(() => ({ openDock: vi.fn() }));
const dock = vi.hoisted(() => ({
  current: null as null | { pointer?: string; options?: Record<string, string> },
}));

vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({
    navigation: nav,
    currentDock: dock.current && {
      ...dock.current,
      withOption: (key: string, value: string | null) => ({
        ...dock.current,
        options: { ...dock.current?.options, [key]: value },
      }),
    },
  }),
  useCurrentDock: () => dock.current,
}));
vi.mock('@src/hooks/useContext', () => ({ useContext: () => ({ project: { id: 'p1' } }) }));
vi.mock('@src/components/stream-inbox-view/AttachedChannelsBar', () => ({ useAttachedChannels: () => ({ rows: [] }) }));
vi.mock('@src/notifications', () => ({ notify: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@src/hooks/entity-hooks', () => ({
  useEntitiesQuery: () => ({ data: [{ id: 'a1', name: 'Chief of Staff', channel: 'gmail' }] }),
  useEntity: () => ({ data: null }),
}));
vi.mock('@src/components/tags/MessageTags', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@src/components/tags/MessageTags')>()),
  useTagDefinitions: () => [],
}));

import { AutomationsView } from '@src/components/automations/AutomationsView';

async function fillNewRule() {
  await screen.findByRole('option', { name: 'Chief of Staff' });
  fireEvent.change(screen.getByTestId('message-rule-catch-text'), {
    target: { value: 'asks for a refund or disputes a charge' },
  });
  fireEvent.change(screen.getByTestId('message-rule-agent'), {
    target: { value: 'agent-a1' },
  });
  fireEvent.change(screen.getByTestId('message-rule-prompt'), {
    target: { value: 'Draft the reply in the conversation.' },
  });
}

function makeQueryClient() {
  return new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
}

// flowpad:capsule tag
// version: 1
// data:
//   tags:
//     breadcrumb.test.message_rule_save.rules: FAILING? read this tag's rules before
//       editing
// flowpad:endcapsule tag
describe('MessageRulePage — Save→Try transition lock', () => {
  beforeEach(() => {
    dock.current = { pointer: 'automations', options: { creating: 'message', source: 'ds-1' } };
    nav.openDock.mockReset();
    vi.spyOn(Trigger, 'overview').mockResolvedValue({ rows: [], warnings: [] } as never);
    vi.spyOn(Agent, 'runnableHere').mockResolvedValue([{ id: 'a1', name: 'Chief of Staff' }] as never);
    vi.spyOn(Trigger, 'check').mockResolvedValue({ findings: [] } as never);
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('keeps Try and Save disabled and prevents duplicate create during the post-save route transition', async () => {
    let resolveCreate!: (value: Trigger) => void;
    const createSpy = vi.spyOn(Trigger, 'createAutomation').mockImplementation(
      () => new Promise<Trigger>((resolve) => { resolveCreate = resolve; }),
    );
    const savedRule = {
      id: 'rule-1',
      name: 'Refunds',
      trigger_type: 'tag',
      tag_pattern: 'stream_inbox.*.message.projected',
      tag_scope: ['data_source:ds-1'],
      gate: { sentence: 'asks for a refund or disputes a charge' },
      then: { run_agent: { agent: 'agent-a1', prompt: 'Draft the reply in the conversation.' } },
      enabled: true,
      isMessageRule: true,
    } as unknown as Trigger;
    vi.spyOn(Trigger, 'load').mockResolvedValue(savedRule);
    const decideRecentSpy = vi.spyOn(Trigger, 'decideOnRecent').mockResolvedValue([
      {
        state: { message_id: 'm1', sender_name: 'Alice', text: 'Refund please' },
        verdict: { met: true, confidence: 0.95, reason: 'refund request' },
      },
    ] as never);

    const qc = makeQueryClient();
    const { rerender } = render(
      <I18nProvider i18n={i18n}>
        <QueryClientProvider client={qc}>
          <AutomationsView />
        </QueryClientProvider>
      </I18nProvider>,
    );

    await fillNewRule();
    fireEvent.click(screen.getByTestId('automation-save'));

    // While create is in flight, both Save and Try are locked.
    await waitFor(() => {
      expect((screen.getByTestId('automation-save') as HTMLButtonElement).disabled).toBe(true);
      expect((screen.getByTestId('message-rule-try-run') as HTMLButtonElement).disabled).toBe(true);
    });

    // Resolve create: openDock fires, but React Router's startTransition has not committed yet
    // so the isNew MessageRulePage remains mounted with triggerId === null.
    resolveCreate(savedRule);
    await waitFor(() => expect(nav.openDock).toHaveBeenCalledTimes(1));

    expect(screen.getByTestId('message-rule-page').getAttribute('data-automation-id')).toBe('new');
    expect((screen.getByTestId('message-rule-try-run') as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByTestId('automation-save') as HTMLButtonElement).disabled).toBe(true);

    // Even a click dispatched during the stale transition window must not create a second rule.
    fireEvent.click(screen.getByTestId('message-rule-try-run'));
    expect(createSpy).toHaveBeenCalledTimes(1);

    // Once React Router commits `?trigger=rule-1`, the saved rule mounts and Try calls decideOnRecent.
    dock.current = { pointer: 'automations', options: { trigger: 'rule-1' } };
    rerender(
      <I18nProvider i18n={i18n}>
        <QueryClientProvider client={qc}>
          <AutomationsView />
        </QueryClientProvider>
      </I18nProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId('message-rule-page').getAttribute('data-automation-id')).toBe('rule-1');
    });
    expect((screen.getByTestId('message-rule-try-run') as HTMLButtonElement).disabled).toBe(false);

    fireEvent.click(screen.getByTestId('message-rule-try-run'));
    await waitFor(() => expect(decideRecentSpy).toHaveBeenCalledWith('rule-1', { limit: 20 }));
    expect(createSpy).toHaveBeenCalledTimes(1);
  });

  it('re-enables Save and Try if creating the new rule fails so the user can retry', async () => {
    const createSpy = vi.spyOn(Trigger, 'createAutomation').mockRejectedValueOnce(new Error('network down'));

    render(
      <I18nProvider i18n={i18n}>
        <QueryClientProvider client={makeQueryClient()}>
          <AutomationsView />
        </QueryClientProvider>
      </I18nProvider>,
    );

    await fillNewRule();
    fireEvent.click(screen.getByTestId('automation-save'));

    await waitFor(() => expect(createSpy).toHaveBeenCalledTimes(1));
    await waitFor(() => {
      expect((screen.getByTestId('automation-save') as HTMLButtonElement).disabled).toBe(false);
      expect((screen.getByTestId('message-rule-try-run') as HTMLButtonElement).disabled).toBe(false);
    });
  });
});

/**
 * X2 regression lock: the Stream Inbox hydrates every row's first+latest FlowMessage
 * through ONE batched ``$IN`` query (warming the shared cache) instead of one
 * ``getByTypeId`` GET per row (N+1).
 *
 * The test drives the REAL ``StreamInboxView`` + real entity-hooks over a spied
 * ``dataManager``: ``watchQuery`` serves the conversation list and records the
 * batch query; ``getByTypeIdFromCache`` serves the pre-warmed FlowMessages so
 * the rows resolve from cache; ``getByTypeId`` (the per-row GET) is counted and
 * must never fire for a FlowMessage.
 *
 * FAIL-before: before the fix no FlowMessage ``$IN`` query was issued, so the
 * single-batch assertion fails (rows fell back to N per-row GETs).
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Conversation, FlowMessage, QueryRequest, dataManager } from '@sdk';
import { TooltipProvider } from '@src/components/ui/tooltip';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import '@src/i18n-init';
import { i18n } from '@lingui/core';
import { I18nProvider } from '@lingui/react';

vi.mock('@sdk/react/hooks', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useAuth: () => ({
    cloudUser: { id: 'me-id', email: 'me@example.com' },
    currentUser: null,
  }),
  useCloudStatus: () => ({ connection: { status: 'connected' }, login: {} }),
  // The rows' automation marks (`useConversationAutomationMarks`): none here — the count under
  // test is the FlowMessage batch, which goes through `dataManager.watchQuery`, not this hook.
  useEntitiesQuery: () => ({ data: [], isLoading: false }),
}));

// The conversation query is scoped to the local user's typeid and not issued until
// that id is known, so the view needs one to render any rows.
vi.mock('@src/hooks/useContext', () => ({
  useContext: () => ({ localUser: { id: 'e1e1e1e1-1111-4111-8111-111111111111', email: 'me@example.com' } }),
}));

const { openDock } = vi.hoisted(() => ({ openDock: vi.fn() }));
vi.mock('@src/navigation/useDockNavigation', async () => {
  const { DockPointer } = await import('@src/navigation/DockPointer');
  const currentDock = DockPointer.forStreamInbox().withOption('expanded', 'c1111111-1111-4111-8111-111111111111');
  const navigation = {
    openDock,
    get here() {
      return openDock.mock.lastCall?.[0] ?? currentDock;
    },
  };
  return { useDockNavigation: () => ({ navigation, currentDock }) };
});

vi.mock('@src/components/stream-inbox-view/stream-inbox-api', () => ({
  updateMessage: vi.fn(async () => {}),
  bulkUpdateMessages: vi.fn(async () => {}),
  fetchStreamInboxGroups: vi.fn(({ expanded }: { expanded: string[] }) => {
    const [child, parent, ...others] = Array.from({ length: N }, (_, i) => conversationId(i));
    return Promise.resolve({
      groups: [
        { id: parent, count: 1, children: expanded.includes(parent) ? [child] : [], matches: false },
        ...others.map((id) => ({ id, count: 0, children: [], matches: true })),
      ],
      older: null,
      newer: null,
      has_older: false,
      source_before: null,
    });
  }),
}));

vi.mock('@src/components/stream-inbox-view/MembershipInvitations', () => ({
  MembershipInvitations: () => null,
  InvitesChannelChip: () => null,
}));

vi.mock('@src/components/new-conversation-dialog/NewConversationDialog', () => ({
  NewConversationDialog: () => null,
}));

// Keep @sdk real (Conversation/FlowMessage/dataManager) but neutralise the
// network actions StreamInboxView fires on mount.
vi.mock('@sdk', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@sdk')>();
  return {
    ...actual,
    fetchConversations: vi.fn(async () => []),
    listCommunityTickets: vi.fn(async () => ({ tickets: [] })),
  };
});

import { StreamInboxView } from '@src/components/stream-inbox-view/StreamInboxView';

const N = 5; // conversations → 2N (=10) first+latest FlowMessage pointer ids
const conversationId = (i: number) => `c${i}111111-1111-4111-8111-111111111111`;

function makeConversations() {
  const convs: Conversation[] = [];
  const messages: FlowMessage[] = [];
  for (let i = 0; i < N; i++) {
    const firstId = `1${i}111111-1111-4111-8111-111111111111`;
    const lastId = `2${i}222222-2222-4222-8222-222222222222`;
    const ts1 = `2026-06-1${i}T10:00:00Z`;
    const ts2 = `2026-06-1${i}T12:00:00Z`;
    convs.push(
      new Conversation({
        id: conversationId(i),
        title: `Conversation ${i}`,
        remote: true,
        created_by: 'someone-else',
        updated_date: ts2,
        message_ids: JSON.stringify([
          { typeid: `flow_message-${firstId}`, ts: ts1 },
          { typeid: `flow_message-${lastId}`, ts: ts2 },
        ]),
      }),
    );
    // ``saved`` is derived from ``created_by`` — set it so the entity reads as
    // persisted (mirrors a hydrated cache entity).
    const mk = (id: string, text: string) =>
      new FlowMessage({
        id,
        text,
        sender_name: `User ${i}`,
        is_read: true,
        conversation_id: `c${i}`,
        created_by: 'someone-else',
      });
    messages.push(mk(firstId, `first ${i}`), mk(lastId, `latest ${i}`));
  }
  return { convs, messages };
}

describe('Stream Inbox batch FlowMessage hydration (X2)', () => {
  afterEach(() => vi.restoreAllMocks());

  it('issues ONE FlowMessage $IN query for N rows and no per-row GETs', async () => {
    const { convs, messages } = makeConversations();

    // Pre-warmed cache: rows resolve their FlowMessages from here (the batch
    // query's job in production). getByTypeId (per-row GET) must stay at 0.
    const cache = new Map<string, FlowMessage>();
    for (const m of messages) cache.set(m.typeId.toString(), m);

    vi.spyOn(dataManager, 'getByTypeIdFromCache').mockImplementation(
      (tid) => (cache.get(tid.toString()) as never) ?? null,
    );
    const subscribeSpy = vi
      .spyOn(dataManager, 'subscribe')
      .mockImplementation(() => () => {});
    const getByTypeIdSpy = vi
      .spyOn(dataManager, 'getByTypeId')
      .mockImplementation(async (tid) => (cache.get(tid.toString()) as never) ?? null);

    const watchRequests: QueryRequest[] = [];
    vi.spyOn(dataManager, 'watchQuery').mockImplementation(async (request) => {
      watchRequests.push(request);
      if (request.type === Conversation.type) {
        request.callback?.(convs as never[]);
      } else if (request.type === FlowMessage.type) {
        request.callback?.(messages as never[]);
      } else {
        request.callback?.([]);
      }
      return () => {};
    });
    vi.spyOn(dataManager, 'query').mockImplementation(async (request) =>
      (request.type === Conversation.type ? (convs as never[]) : []),
    );

    render(
      <I18nProvider i18n={i18n}>
        <QueryClientProvider client={new QueryClient()}>
          <TooltipProvider>
            <StreamInboxView />
          </TooltipProvider>
        </QueryClientProvider>
      </I18nProvider>,
    );

    // Wait until the rows have rendered from the conversation list.
    await waitFor(() => {
      expect(screen.getAllByTestId('stream-inbox-conversation-row').length).toBe(N);
    });

    const fmWatches = watchRequests.filter((r) => r.type === FlowMessage.type);
    // Exactly ONE batched FlowMessage query — not N.
    expect(fmWatches.length).toBe(1);

    const wire = fmWatches[0].query?.toJSON() as
      | { filter: { match: { op: string; operands: unknown[] } } }
      | undefined;
    expect(wire?.filter.match.op).toBe('$IN');
    const operands = wire?.filter.match.operands ?? [];
    expect(operands[0]).toBe('id');
    // The id list carries every first+latest pointer id (2N), intact (not a
    // mangled nested tree).
    expect(Array.isArray(operands[1])).toBe(true);
    expect((operands[1] as string[]).length).toBe(2 * N);

    // No per-row FlowMessage GET happened — rows read from the warmed cache.
    const fmGets = getByTypeIdSpy.mock.calls.filter(
      ([tid]) => tid.type === FlowMessage.type,
    );
    expect(fmGets.length).toBe(0);

    // Sanity: the subscribe spy was used (rows subscribe client-side, no network).
    expect(subscribeSpy).toHaveBeenCalled();

    // An expanded group follows server order, even when its display-only parent
    // is older than other matches. Select-all only ticks matches.
    const [parent, child] = screen.getAllByTestId('stream-inbox-conversation-row');
    expect(parent.dataset.conversationId).toBe(convs[1].id);
    expect(child.dataset.streamInboxChild).toBe('last');
    fireEvent.click(screen.getByTestId('stream-inbox-select-all'));
    expect(parent.dataset.selected).toBe('false');
    expect(child.dataset.selected).toBe('true');

    // Neither URL has committed yet. The second toggle composes with the first.
    const chip = screen.getByRole('button', { name: 'Hide 1 child conversation' });
    fireEvent.click(chip);
    fireEvent.click(chip);
    expect(openDock.mock.calls.map(([dock]) => dock.options?.expanded)).toEqual([undefined, convs[1].id]);
  });

  it('a hub row (no pointer log, only its newest message) joins the same one batch', async () => {
    const { convs: logged, messages } = makeConversations();
    // The hub keeps no `message_ids`; each row names its newest message instead.
    const convs = logged.map(
      (c, i) =>
        new Conversation({
          id: c.id,
          title: c.title,
          remote: true,
          created_by: 'someone-else',
          updated_date: c.updated_date,
          latest_message_id: `2${i}222222-2222-4222-8222-222222222222`,
          latest_message_at: `2026-06-1${i}T12:00:00Z`,
        }),
    );
    const latest = messages.filter((m) => m.text?.startsWith('latest'));
    const cache = new Map<string, FlowMessage>(latest.map((m) => [m.typeId.toString(), m]));
    vi.spyOn(dataManager, 'getByTypeIdFromCache').mockImplementation(
      (tid) => (cache.get(tid.toString()) as never) ?? null,
    );
    vi.spyOn(dataManager, 'subscribe').mockImplementation(() => () => {});
    const getByTypeIdSpy = vi
      .spyOn(dataManager, 'getByTypeId')
      .mockImplementation(async (tid) => (cache.get(tid.toString()) as never) ?? null);
    const watchRequests: QueryRequest[] = [];
    vi.spyOn(dataManager, 'watchQuery').mockImplementation(async (request) => {
      watchRequests.push(request);
      if (request.type === Conversation.type) request.callback?.(convs as never[]);
      else if (request.type === FlowMessage.type) request.callback?.(latest as never[]);
      else request.callback?.([]);
      return () => {};
    });
    vi.spyOn(dataManager, 'query').mockImplementation(async (request) =>
      (request.type === Conversation.type ? (convs as never[]) : []),
    );

    render(
      <I18nProvider i18n={i18n}>
        <QueryClientProvider client={new QueryClient()}>
          <TooltipProvider>
            <StreamInboxView />
          </TooltipProvider>
        </QueryClientProvider>
      </I18nProvider>,
    );

    await waitFor(() => {
      expect(screen.getAllByTestId('stream-inbox-conversation-row').length).toBe(N);
    });
    await waitFor(() => expect(screen.getByText('latest 0')).toBeTruthy());

    const fmWatches = watchRequests.filter((r) => r.type === FlowMessage.type);
    expect(fmWatches.length).toBe(1);
    const wire = fmWatches[0].query?.toJSON() as { filter: { match: { op: string; operands: unknown[] } } };
    expect(wire.filter.match.op).toBe('$IN');
    expect((wire.filter.match.operands[1] as string[]).length).toBe(N);
    expect(getByTypeIdSpy.mock.calls.filter(([tid]) => tid.type === FlowMessage.type).length).toBe(0);
  });
});

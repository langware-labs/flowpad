/**
 * The real conversation screen (`ConversationPanel`) over a recorded backend: what a person sees when they open
 * a conversation of a given type. The caller names the conversation and its messages; every request that is not
 * one of those answers empty, and `requests` holds all of them.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, waitFor } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { Conversation, FlowMessage } from '@sdk';
import { ConversationPanel } from '@src/components/conversation/ConversationPanel';
import { expect } from 'vitest';
import { runAppIn } from './locked-app';
import { recordRequests, seedBootstrap, type RecordedRequest, type Responder } from '../utils/dock-loader-harness';

export const ME = '11111111-1111-4111-8111-111111111111';
export const OTHER = '22222222-2222-4222-8222-222222222222';

/** A row id. */
export const uuid = (n: number) => `c0000000-0000-4000-8000-${String(n).padStart(12, '0')}`;

export type Row = Record<string, unknown> & { id: string };

let minute = 0;
/** A message row, each a minute after the one before it. */
export function message(id: string, text: string, over: Record<string, unknown> = {}): Row {
  const at = new Date(Date.UTC(2026, 0, 1, 9, minute++)).toISOString();
  return { id, type: FlowMessage.type, text, sender_id: OTHER, sender_name: 'Dana', created_date: at, sent_at: at, ...over };
}

export interface OpenedConversation {
  requests: RecordedRequest[];
  /** The bodies of every call to `action` (the last part of its path), in order. */
  asked: (action: string) => unknown[];
}

/** Open `conversation` with `messages`. `respond` answers what only this type asks (a diagnosis, a lock). */
export function openConversation(
  conversation: Row,
  messages: Row[],
  {
    respond,
    viewer = ME,
    query = '',
    selected = null,
  }: { respond?: Responder; viewer?: string; query?: string; selected?: string | null } = {},
): OpenedConversation {
  seedBootstrap({ user: { id: viewer, name: 'Me' } });
  appPage = null;
  const rows = messages.map((m) => ({ ...m, conversation_id: conversation.id }));
  const row = {
    type: Conversation.type,
    message_ids: JSON.stringify(rows.map((m) => ({ typeid: `${FlowMessage.type}-${m.id}`, ts: m.created_date }))),
    ...conversation,
  };
  let kept: unknown = null;
  const own: Responder = (req) => {
    if (req.path.endsWith('/nano-app/data')) {
      if (req.method === 'POST') kept = (req.body as { saved: unknown }).saved;
      return { input: null, saved: kept };
    }
    if (req.method !== 'GET') return undefined;
    if (req.path.endsWith(`/conversation/${conversation.id}`)) return row;
    if (req.path.endsWith(`/conversation/${conversation.id}/flow_message`)) return rows;
    const byId = rows.find((m) => req.path.endsWith(`/flow_message/${m.id}`));
    return byId;
  };
  const empty: Responder = (req) => (req.method === 'GET' ? [] : {});
  const requests = recordRequests([...(respond ? [respond] : []), own, empty]);
  const router = createMemoryRouter(
    [{ path: '/:layout/:viewType/*', element: <ConversationPanel conversationId={conversation.id} selectedMessageId={selected} /> }],
    { initialEntries: [`/dock/conversation/${conversation.id}${query}`] },
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return {
    requests,
    asked: (action) => requests.filter((r) => r.method === 'POST' && r.path.endsWith(`/${action}`)).map((r) => r.body),
  };
}

/** The app this conversation is shown through runs, and what it draws beside the chat is on the screen too. */
export async function withItsApp(): Promise<void> {
  appPage = await runAppIn('conversation-app-panel');
}
let appPage: Document | null = null;

/** Everything a person can read on the screen. */
const readable = () => `${document.body.textContent ?? ''}${appPage?.body?.textContent ?? ''}`;
const buttons = () => [...document.querySelectorAll<HTMLElement>('button, [role="button"]')];
const named = (name: string) => buttons().find((b) => (b.textContent?.trim() || b.getAttribute('aria-label')) === name);

/** The screen shows every one of `texts` (waits for them to arrive). */
export async function shows(...texts: string[]): Promise<void> {
  await waitFor(() => texts.forEach((text) => expect(readable()).toContain(text)));
}
/** How many times `text` can be read. */
export const timesShown = (text: string) => readable().split(text).length - 1;
/** The screen offers every one of these buttons. */
export async function offers(...names: string[]): Promise<void> {
  await waitFor(() => names.forEach((name) => expect(named(name), `a "${name}" button`).toBeTruthy()));
}
export const isOffered = (name: string) => !!named(name);
export async function press(name: string): Promise<void> {
  await offers(name);
  fireEvent.click(named(name)!);
}

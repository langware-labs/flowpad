/**
 * An open ticket comes to rest. Each side reports its feed up to the page; the page must not answer that
 * report with a change that makes the side report again. While it did, the page re-rendered hundreds of
 * times a second for as long as the ticket was open, and every tab switch -- a low-priority navigation --
 * waited behind it and never drew.
 *
 * Live backend: a real conversation with a real message, drawn by the real TicketPage. Mounted with
 * `createRoot` as the app is, not through `act`: `act` drains every queued update before it returns, so a
 * page that never settles would hang the test thread instead of failing it.
 */
import { Profiler } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { Conversation } from '@sdk';
import { TicketPage } from '@src/components/conversation/TicketPage';
import { apiTestSetup } from '../utils/test-utils';

let conversation: Conversation;
let root: Root | null = null;

// flowpad:capsule tag
// version: 1
// data:
//   tags:
//     breadcrumb.test.ticket_page_settles.rules: FAILING? the ticket page re-renders
//       in a loop - read this tag's rules before touching groupedItems' deps in ConversationView
// flowpad:endcapsule tag
describe('an open ticket', () => {
  beforeAll(async () => {
    await apiTestSetup();
    conversation = new Conversation({ title: `ticket-settles ${Date.now()}` });
    await conversation.save();
    await conversation.addMessage('the customer asks');
  }, 60_000);

  afterAll(() => root?.unmount());

  it('stops re-rendering once it has drawn', async () => {
    (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = false;
    let commits = 0;
    const host = document.body.appendChild(document.createElement('div'));
    root = createRoot(host);
    root.render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <Profiler id="ticket" onRender={() => commits++}>
            <TicketPage conversationId={conversation.id} />
          </Profiler>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await new Promise((resolve) => setTimeout(resolve, 3000));
    const settled = commits;
    await new Promise((resolve) => setTimeout(resolve, 500));
    expect(commits - settled).toBeLessThan(10);
  }, 30_000);
});

import { FlowMessage } from '@sdk';
import { subscribeToEntityOps } from '@sdk/FlowSync/entity-ops';
import { PAGE_ACCESS_KIND, pageAccess, type PageAccessRequest } from '@sdk/apps/page-access';
import { connectionManager } from '@sdk/websocket';
import { useSyncExternalStore } from 'react';

/**
 * The pages waiting for an answer, as the server has them now (`page_access.pages`). Read when the first page that can
 * ask is shown, and again only when a page's message says something changed or the connection opens (the first time too:
 * a change before that was told to nobody here): showing a page again asks the server for nothing.
 */
let waiting: PageAccessRequest[] = [];
let begun = false;
let closing: ReturnType<typeof setTimeout> | undefined;
const listeners = new Set<() => void>();

function show(pages: PageAccessRequest[]) {
  const now = Date.now();
  waiting = pages.filter((page) => page.status === 'open' && new Date(page.closes_at ?? 0).getTime() > now);
  // A request nobody answers closes by itself, and nothing is sent about it.
  clearTimeout(closing);
  if (waiting.length) {
    const first = Math.min(...waiting.map((page) => new Date(page.closes_at!).getTime()));
    closing = setTimeout(() => show(waiting), first - now);
  }
  listeners.forEach((changed) => changed());
}

async function read() {
  try {
    show((await pageAccess.list()) ?? []);
  } catch {
    // The server is not there: the connection coming back reads it again.
  }
}

/** Answer a request, and show what the server has after it. */
export async function decidePage(id: string, decision: 'approve' | 'reject') {
  try {
    await pageAccess.decide(id, decision);
  } finally {
    await read();
  }
}

function subscribe(changed: () => void) {
  if (!begun) {
    begun = true;
    subscribeToEntityOps(FlowMessage.type, (_id, _op, row) => {
      if ((row as Partial<FlowMessage> | undefined)?.value?.spec_kind === PAGE_ACCESS_KIND) void read();
    });
    connectionManager.on('on_open', () => void read());
    void read();
  }
  listeners.add(changed);
  return () => void listeners.delete(changed);
}

/** What the page at `origin` is waiting for, if it is. */
export const useAskedPage = (origin: string) =>
  useSyncExternalStore(subscribe, () => waiting.find((page) => page.origin === origin));

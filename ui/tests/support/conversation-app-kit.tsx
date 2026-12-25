/**
 * What every conversation app must pass, as `flow_sdk/sources/testing/conformance.py` is for a driver:
 * `conformsAsConversationApp(name, …)` runs the app's own file, as Flowpad runs it, over a conversation of its type.
 */
import { cleanup, render, waitFor } from '@testing-library/react';
import { createRef } from 'react';
import { describe, expect, it } from 'vitest';
import type { AppActionEvent, AppShown } from '@sdk/apps/conversation-app';
import { Conversation, type IConversation } from '@sdk/entities/conversation';
import { FlowMessage } from '@sdk/entities/flow-message';
import { ConversationAppFrame, type ConversationAppHandle } from '@src/components/conversation-app/ConversationAppFrame';
import { attachedEntities } from '@src/components/conversation/useAttachments';
import { ME, type Row } from './conversation-screen';
import { runAppIn } from './locked-app';

export interface AppUnderTest {
  /** The app's file. */
  html: string;
  /** Comes with Flowpad, so its buttons may name what `actions.ts` does. */
  shipped?: boolean;
  texts?: Record<string, string>;
  conversation?: Partial<IConversation> & Record<string, unknown>;
  /** What Flowpad answers when the app asks for something by name. */
  onCall?: (name: string, args: Record<string, unknown>) => Promise<unknown>;
}

export interface OpenedApp {
  page: Document;
  /** What it shows now, as Flowpad accepted it. */
  shown: () => AppShown;
  /** The conversation has these messages now. */
  hears: (messages: Row[]) => void;
  press: (event: AppActionEvent) => void;
  replies: string[];
  calls: { name: string; args: Record<string, unknown> }[];
  failures: string[];
  stopped: string[];
}

const noCall = () => Promise.resolve(null);

export async function openApp(app: AppUnderTest, messages: Row[], slot: 'panel' | 'page' = 'panel'): Promise<OpenedApp> {
  const { html, shipped = true, texts = {}, onCall = noCall } = app;
  const active = { key: 'under-test', shipped, load: () => Promise.resolve(html), texts: () => texts };
  const conversation = new Conversation({ id: '33333333-3333-4333-8333-333333333333', title: 'A talk', ...app.conversation } as never);
  const viewer = { selfIds: [ME], nameOf: (m: FlowMessage) => m.sender_name ?? '', entitiesOf: attachedEntities };
  const said: AppShown[] = [];
  let answered = 0;
  const opened = { replies: [], calls: [], failures: [], stopped: [] } as Pick<OpenedApp, 'replies' | 'calls' | 'failures' | 'stopped'>;
  const handle = createRef<ConversationAppHandle>();
  const view = (rows: Row[]) => (
    <ConversationAppFrame
      ref={handle}
      app={active}
      html={html}
      slot={slot}
      conversation={conversation}
      messages={rows.map((row) => new FlowMessage(row as never))}
      viewer={viewer}
      onShown={(shown) => said.push(shown)}
      onReply={(text) => opened.replies.push(text)}
      onOpenPage={() => {}}
      onCall={(name, args) => {
        opened.calls.push({ name, args });
        return onCall(name, args).finally(() => (answered += 1));
      }}
      onActionFailed={(why) => opened.failures.push(why)}
      onStopped={(why) => opened.stopped.push(why)}
    />
  );
  const { rerender } = render(view(messages));
  const page = await runAppIn(`conversation-app-${slot}`);
  await waitFor(() => expect(said.length + opened.stopped.length, 'the app said what it shows').toBeGreaterThan(0));
  // What it reads is answered, and drawn.
  await waitFor(() => expect(answered).toBe(opened.calls.length));
  return {
    ...opened,
    page,
    shown: () => said[said.length - 1],
    hears: (rows) => rerender(view(rows)),
    press: (event) => handle.current!.press(event),
  };
}

const NASTY = '<img src=x onerror="document.body.dataset.ran=1"><b>bold</b>';

/** `messages`: a conversation of this type, with the parts the app draws. */
export function conformsAsConversationApp(name: string, app: AppUnderTest, messages: () => Row[]): void {
  describe(`${name} is a conversation app`, () => {
    it('shows the same whether the messages come at once or one by one', async () => {
      const rows = messages();
      const atOnce = await openApp(app, rows);
      const [shown, drawn] = [atOnce.shown(), atOnce.page.body.textContent];
      cleanup();
      const oneByOne = await openApp(app, []);
      rows.forEach((_, i) => oneByOne.hears(rows.slice(0, i + 1)));
      await waitFor(() => expect([oneByOne.shown(), oneByOne.page.body.textContent]).toEqual([shown, drawn]));
      expect([...atOnce.stopped, ...oneByOne.stopped]).toEqual([]);
    });

    it('opens on a conversation with nothing in it, and on its full page', async () => {
      expect((await openApp(app, [])).stopped).toEqual([]);
      cleanup();
      expect((await openApp(app, messages(), 'page')).stopped).toEqual([]);
    });

    it('draws what people wrote as text, never as a page', async () => {
      const nasty = (value: unknown): unknown => {
        if (typeof value === 'string') return `${value} ${NASTY}`;
        if (Array.isArray(value)) return value.map(nasty);
        return value && typeof value === 'object' ? withNasty(value as Row) : value;
      };
      const KEEP = /^(id|type|kind|status|state|tone|pointer|.*_id|.*_ids|.*_date|.*_at|attachment|shared_context.*|sender)$/;
      const withNasty = (row: Row): Row =>
        Object.fromEntries(Object.entries(row).map(([k, v]) => [k, KEEP.test(k) ? v : nasty(v)])) as Row;
      const { page, stopped } = await openApp(app, messages().map(withNasty));
      expect(stopped).toEqual([]);
      expect(page.querySelector('img[src="x"]')).toBeNull();
      expect(page.body.dataset.ran).toBeUndefined();
    });

    it('proposes nothing and does nothing until a button is pressed', async () => {
      const { replies, calls } = await openApp(app, messages());
      expect(replies).toEqual([]);
      expect(calls.filter(({ name }) => !/\.(value|state|held)$/.test(name)), 'only reads').toEqual([]);
    });
  });
}

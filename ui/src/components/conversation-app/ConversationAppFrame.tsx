import { forwardRef, useEffect, useImperativeHandle, useMemo, useRef, useState } from 'react';
import {
  APP_ACTION,
  APP_ACTION_FAILED,
  APP_CALL,
  APP_CALL_DONE,
  APP_MESSAGES,
  APP_REPLY,
  APP_SHOW,
  type AppActionEvent,
} from '@sdk/apps/conversation-app';
import type { Conversation } from '@sdk/entities/conversation';
import type { FlowMessage } from '@sdk/entities/flow-message';
import type { NanoSlot } from '@sdk/apps/nano-protocol';
import { NanoFrame, type NanoFrameHandle, type NanoFrameProps } from '@src/components/nano-app/NanoFrame';
import { errorMessage } from '@src/lib/error-message';
import type { ActiveApp } from './active-app';
import look from './app-look.css?raw';
import { AppFeed, type Viewer } from './feed';
import { shippedWords } from './shipped-words';
import { proposedText } from './ProposedReply';
import { readShown, type Shown } from './shown';

export interface ConversationAppHandle {
  /** The person pressed one of the app's own buttons. */
  press: (event: AppActionEvent) => void;
}

export interface ConversationAppFrameProps {
  app: ActiveApp;
  html: string;
  slot: NanoSlot;
  fit?: NanoFrameProps['fit'];
  conversation: Conversation;
  messages: readonly FlowMessage[];
  /** The message the person clicked; without one they are on the newest. */
  selected?: string | null;
  viewer: Viewer;
  onShown?: (shown: Shown) => void;
  onReply: (text: string) => void;
  onOpenPage: () => void;
  /** Do what the app asks by name, or throw why not. */
  onCall: (name: string, args: Record<string, unknown>) => Promise<unknown>;
  /** An app's handler of a press failed. */
  onActionFailed: (why: string) => void;
  /** It kept something for its next visit. */
  onSaved?: () => void;
  /** The app's script failed: it may not answer again. */
  onStopped: (why: string) => void;
}

/** What an app kept for its next visit to this conversation, on this computer. */
const savedKey = (app: ActiveApp, conversation: Conversation) => `conversation-app:${app.key}:${conversation.id}`;
const readSaved = (key: string): unknown => {
  try {
    return JSON.parse(localStorage.getItem(key) ?? 'null');
  } catch {
    return null;
  }
};

/**
 * One conversation app in its frame: a locked nano-app fed the conversation's messages. It passes on what the app
 * says once it is checked (`shown.ts`), and decides nothing about where that is drawn.
 */
export const ConversationAppFrame = forwardRef<ConversationAppHandle, ConversationAppFrameProps>(
  function ConversationAppFrame(props, handle) {
    const { app, html, slot, fit, conversation, messages, selected, viewer, onShown, onReply, onOpenPage, onCall, onActionFailed, onSaved, onStopped } = props;
    const frame = useRef<NanoFrameHandle>(null);
    const [feed] = useState(() => new AppFeed());
    // How many times the app's document loaded; 0: it has not, and hears nothing yet.
    const [loads, setLoads] = useState(0);

    useImperativeHandle(handle, () => ({ press: (event) => frame.current?.send(APP_ACTION, event) }), []);

    const { title, kind, ended_at: endedAt, channel_spec: channelSpec } = conversation;
    useEffect(() => {
      const batch = loads ? feed.next(conversation, messages, viewer, selected) : null;
      if (batch) frame.current?.send(APP_MESSAGES, batch);
      // The row is changed in place: the fields an app reads of it stand for it.
    }, [loads, feed, conversation, messages, selected, viewer, title, kind, endedAt, channelSpec]);

    const onOutput = (name: string, data: unknown) => {
      const said = (data ?? {}) as Record<string, unknown> & { name?: string; error?: string };
      if (name === APP_SHOW) {
        const shown = readShown(data, {
          messages: feed.ids,
          shipped: !app.webApp,
          channelActions: conversation.channel_spec?.actions ?? [],
        });
        if (shown) onShown?.(shown);
      } else if (name === APP_REPLY) {
        const text = proposedText(said.text);
        if (text) onReply(text);
      } else if (name === APP_ACTION_FAILED) onActionFailed(String(said.error ?? ''));
      else if (name === APP_CALL)
        void onCall(String(said.name ?? ''), (said.args ?? {}) as Record<string, unknown>).then(
          (value) => frame.current?.send(APP_CALL_DONE, { call: said.call, value }),
          (error) => frame.current?.send(APP_CALL_DONE, { call: said.call, error: errorMessage(error, '') }),
        );
    };

    const page = `<style>${look}</style>${html}`;
    const key = savedKey(app, conversation);
    const opened = useMemo(
      () => ({ input: { kind: 'conversation.app', value: { texts: app.webApp ? {} : shippedWords() } }, saved: readSaved(key) }),
      [app, key],
    );
    return (
      <NanoFrame
        ref={frame}
        source={{ mode: 'locked', html: page }}
        slot={slot}
        fit={fit}
        title={app.key}
        opened={opened}
        testId={`conversation-app-${slot}`}
        className={fit === 'content' ? 'rounded-md border border-border' : 'min-h-0 flex-1'}
        onReady={() => {
          feed.reset();
          setLoads((n) => n + 1);
        }}
        onOpen={(asked) => asked === 'page' && onOpenPage()}
        onSave={(saved) => {
          localStorage.setItem(key, JSON.stringify(saved ?? null));
          onSaved?.();
        }}
        onOutput={onOutput}
        onError={onStopped}
      />
    );
  },
);

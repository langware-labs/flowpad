import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { Trans } from '@lingui/react/macro';
import type { WebApp } from '@sdk';
import type { AppAction, AppShown } from '@sdk/apps/conversation-app';
import type { Conversation } from '@sdk/entities/conversation';
import type { FlowMessage } from '@sdk/entities/flow-message';
import { deepEqual } from '@sdk/utils/deep-equal';
import { ProposedReply } from '@src/components/nano-app/ProposedReply';
import { useEntity } from '@src/hooks/entity-hooks';
import { useNavigationActions } from '@src/navigation/useDockNavigation';
import { runAction } from './actions';
import { activeAppOf, pageOf } from './active-app';
import { ConversationAppFrame, type ConversationAppHandle } from './ConversationAppFrame';
import type { Viewer } from './feed';
import { useFocusedFor } from './focused-for';

/** The app's tab, for the host that draws it. */
export interface AppPanel {
  /** Which app: what a person's "keep it closed" is remembered by. */
  app: string;
  title: string;
  badge?: number;
}

/** Where a conversation's app is drawn beside it. */
export interface AppDrawer {
  /** The body of the app's tab; null until it is drawn. */
  element: HTMLElement | null;
  /** The tab appeared, changed or left (null). Must be stable. */
  onPanel: (panel: AppPanel | null) => void;
}

interface ConversationAppInput {
  conversation: Conversation | null | undefined;
  messages: readonly FlowMessage[];
  /** The message the person clicked; without one they are on the newest. */
  selected?: string | null;
  viewer: Viewer;
  /** Absent where the conversation has no place beside it: the app still runs, for its buttons and its fold. */
  drawer?: AppDrawer;
  /** The address asks for the app's full page. */
  page: boolean;
  onPage: (open: boolean) => void;
  showMessage: (id: string) => void;
}

export interface ConversationAppView {
  /** What the app shows now; null: nothing (no app, not loaded yet, or it stopped), so the chat is drawn plainly. */
  shown: AppShown | null;
  /** Do what one of its buttons says. Throws what Flowpad refused; what the app itself fails at is `failure`. */
  press: (action: AppAction, text: string, messageId?: string) => Promise<void>;
  failure: string | null;
  /** The app's frame, in its drawer. */
  frame: ReactNode;
  /** An answer it proposed, over the composer. */
  reply: ReactNode;
  /** Its full page, in place of the chat; null when the address does not ask for it. */
  page: ReactNode;
  /** Open its full page; null when it offers none for this conversation. */
  openPage: (() => void) | null;
  /** The web app it is; null for one that comes with Flowpad, and with no app. */
  webApp: string | null;
}

const NOTHING = { html: null, shown: null, stopped: false, failure: null, proposed: null };

/** The app this conversation is shown through, running (`active-app.ts` says which one). */
export function useConversationApp(input: ConversationAppInput): ConversationAppView {
  const { conversation, messages, selected, viewer, drawer, page, onPage, showMessage } = input;
  const navigation = useNavigationActions();
  const found = activeAppOf(conversation, messages);
  const focusedFor = useFocusedFor(found?.key === 'conversation-app-access');
  const { data: webApp = null } = useEntity<WebApp>(found?.webApp ?? null, { watch: true });
  // One that is not on this computer (not installed yet, or removed) draws nothing: the conversation is a plain one.
  const here = found && (!found.webApp || !!(webApp?.page || webApp?.folder)) ? found : null;
  const key = here?.key ?? null;
  // eslint-disable-next-line react-hooks/exhaustive-deps -- `here` is made anew each render; its key is which app it is
  const app = useMemo(() => here, [key]);
  const [attempt, setAttempt] = useState(0);
  // What the full page kept is news to the app beside the chat: once the page is closed it opens again with it.
  const pageSaved = useRef(false);
  const [reads, setReads] = useState(0);
  useEffect(() => {
    if (page || !pageSaved.current) return;
    pageSaved.current = false;
    setReads((n) => n + 1);
  }, [page]);
  const [state, setState] = useState<{
    html: string | null;
    shown: AppShown | null;
    stopped: boolean;
    failure: string | null;
    proposed: string | null;
  }>(NOTHING);
  const say = (next: Partial<typeof state>) => setState((held) => ({ ...held, ...next }));
  const stop = (why: unknown) => {
    console.error(`[conversation app ${key}]`, why);
    say({ stopped: true });
  };

  useEffect(() => {
    setState(NOTHING);
    if (!app) return;
    let current = true;
    pageOf(app, webApp).then(
      (html) => current && say({ html }),
      (error) => current && stop(error),
    );
    return () => void (current = false);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `say` and `stop` only write the state; `webApp` is `app`'s row
  }, [app, attempt]);

  // A stopped app shows nothing of its own, so the chat is whole again; its tab stays, to say so.
  const shown = state.stopped ? null : state.shown;
  const panelTitle = state.stopped ? (state.shown?.panel?.title ?? 'App') : shown?.panel?.title;
  const badge = shown?.panel?.badge;
  const onPanel = drawer?.onPanel;
  useEffect(() => {
    onPanel?.(key && panelTitle ? { app: key, title: panelTitle, badge } : null);
  }, [onPanel, key, panelTitle, badge]);

  const run = (name: string, args: Record<string, unknown>, pressed: boolean) => {
    const context = {
      conversation: conversation!,
      showMessage,
      navigation,
      focusedFor,
      message: (id: unknown) => {
        const message = messages.find((m) => m.id === id);
        if (!message) throw new Error('No such message in this conversation');
        return message;
      },
    };
    return runAction({ shipped: !!app && !app.webApp, pressed }, context, name, args);
  };
  const frame = useRef<ConversationAppHandle>(null);
  const press = async (action: AppAction, text: string, messageId?: string) => {
    say({ failure: null });
    if (action.act) await run(action.act.name, { ...action.act.args, text }, true);
    frame.current?.press({ id: action.id, messageId, text });
  };

  // An app says all it shows each time, also when nothing moved: only what is new draws the chat again.
  const onShown = (shown: AppShown) =>
    setState((held) => (!held.stopped && deepEqual(held.shown, shown) ? held : { ...held, shown, stopped: false }));
  const frameIn = (slot: 'panel' | 'page') =>
    app && conversation && state.html !== null ? (
      <ConversationAppFrame
        ref={slot === 'panel' ? frame : undefined}
        key={`${app.key}:${attempt}:${slot === 'panel' ? reads : ''}`}
        app={app}
        html={state.html}
        slot={slot}
        conversation={conversation}
        messages={messages}
        selected={selected}
        viewer={viewer}
        // The app beside the chat is the one that speaks for it; its page is only looked at.
        onShown={slot === 'panel' ? onShown : undefined}
        onReply={(proposed) => say({ proposed })}
        onOpenPage={() => onPage(true)}
        onCall={(name, args) => run(name, args, false)}
        onActionFailed={(failure) => say({ failure })}
        onSaved={slot === 'page' ? () => void (pageSaved.current = true) : undefined}
        onStopped={stop}
      />
    ) : null;

  const body = app && (
    <div className="flex h-full min-h-0 flex-1 flex-col">
      {state.stopped && (
        <div role="alert" className="m-2 flex items-center gap-2 rounded border border-red-500/60 bg-red-500/10 px-2 py-1 text-xs">
          <span className="min-w-0 flex-1">
            <Trans>This panel stopped working. The conversation still works.</Trans>
          </span>
          <button type="button" className="rounded border border-border px-2 py-0.5" onClick={() => setAttempt((n) => n + 1)}>
            <Trans>Reload</Trans>
          </button>
        </div>
      )}
      {frameIn('panel')}
    </div>
  );
  return {
    shown,
    openPage: shown?.page ? () => onPage(true) : null,
    webApp: found?.webApp?.toString() ?? null,
    press,
    failure: state.failure,
    frame: !drawer ? <div hidden>{body}</div> : drawer.element && createPortal(body, drawer.element),
    reply: state.proposed && conversation?.id && (
      <ProposedReply text={state.proposed} conversationId={conversation.id} onDone={() => say({ proposed: null })} />
    ),
    page:
      page && app ? (
        <div className="flex min-h-0 flex-1 flex-col" data-testid="conversation-app-full">
          <button
            type="button"
            className="self-start px-4 py-2 text-xs text-muted-foreground hover:text-foreground"
            onClick={() => onPage(false)}
          >
            <Trans>← Back to the conversation</Trans>
          </button>
          {frameIn('page')}
        </div>
      ) : null,
  };
}

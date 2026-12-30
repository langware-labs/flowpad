import { useEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { Trans } from '@lingui/react/macro';
import { useRunningApp, type RunningApp, type RunningAppInput } from './useRunningApp';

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

interface ConversationAppInput extends Omit<RunningAppInput, 'onOpenPage'> {
  /** Absent where the conversation has no place beside it: the app still runs, for its buttons and its fold. */
  drawer?: AppDrawer;
  /** The address asks for the app's full page. */
  page: boolean;
  onPage: (open: boolean) => void;
}

export interface ConversationAppView extends Pick<RunningApp, 'shown' | 'press' | 'failure' | 'reply' | 'webApp'> {
  /** What it draws under a message it put a view on (`shown.actions`). */
  viewUnder: (messageId: string) => ReactNode;
  /** The app's frame, in its drawer. */
  frame: ReactNode;
  /** Its full page, in place of the chat; null when the address does not ask for it. */
  page: ReactNode;
  /** Open its full page; null when it offers none for this conversation. */
  openPage: (() => void) | null;
}

/** A conversation's app in the conversation's own screen: beside the chat, in place of it, and under its messages. */
export function useConversationApp({ drawer, page, onPage, ...input }: ConversationAppInput): ConversationAppView {
  const app = useRunningApp({ ...input, onOpenPage: () => onPage(true) });
  const { key, shown, said, stopped } = app;
  // What the full page kept is news to the app beside the chat: once the page is closed it opens again with it.
  const pageSaved = useRef(false);
  const [opening, setOpening] = useState(0);
  useEffect(() => {
    if (page || !pageSaved.current) return;
    pageSaved.current = false;
    setOpening((n) => n + 1);
  }, [page]);

  // A stopped app's tab stays, to say so.
  const panelTitle = said?.panel?.title ?? (stopped ? 'App' : undefined);
  const badge = shown?.panel?.badge;
  const onPanel = drawer?.onPanel;
  useEffect(() => {
    onPanel?.(key && panelTitle ? { app: key, title: panelTitle, badge } : null);
  }, [onPanel, key, panelTitle, badge]);

  const body = key && (
    <div className="flex h-full min-h-0 flex-1 flex-col">
      {stopped && (
        <div role="alert" className="m-2 flex items-center gap-2 rounded border border-red-500/60 bg-red-500/10 px-2 py-1 text-xs">
          <span className="min-w-0 flex-1">
            <Trans>This panel stopped working. The conversation still works.</Trans>
          </span>
          <button type="button" className="rounded border border-border px-2 py-0.5" onClick={app.restart}>
            <Trans>Reload</Trans>
          </button>
        </div>
      )}
      {/* The app beside the chat is the one that speaks for it; its page and its views are only looked at. */}
      {app.frame('panel', { speaks: true, opening })}
    </div>
  );
  return {
    ...app,
    openPage: shown?.page ? () => onPage(true) : null,
    viewUnder: (selected) => (shown?.actions[selected]?.view ? app.frame('block', { selected, fit: 'content' }) : null),
    frame: !drawer ? <div hidden>{body}</div> : drawer.element && createPortal(body, drawer.element),
    page:
      page && key ? (
        <div className="flex min-h-0 flex-1 flex-col" data-testid="conversation-app-full">
          <button
            type="button"
            className="self-start px-4 py-2 text-xs text-muted-foreground hover:text-foreground"
            onClick={() => onPage(false)}
          >
            <Trans>← Back to the conversation</Trans>
          </button>
          {app.frame('page', { onSaved: () => void (pageSaved.current = true) })}
        </div>
      ) : null,
  };
}

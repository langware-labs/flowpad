import { isHubOnly } from '@src/navigation/hub-runtime';
import { useEffect, useMemo, useState } from 'react';
import { Trans } from '@lingui/react/macro';
import { ChevronLeft, ChevronRight, ChevronsLeft } from 'lucide-react';
import { Conversation, QueryRequest } from '@sdk';
import { Button } from '@src/components/ui/button';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { loadOlderConversations, type StreamInboxGroupPage } from './stream-inbox-api';
import {
  type ConversationScope,
  newerBoundaryRequest,
  newerPageBefore,
  scopeKey,
  STREAM_INBOX_PAGE_SIZE,
  type StreamInboxViewMode,
} from './channel-owner';

/** An entity date as the ISO string a keyset compares on. */
function isoOf(value: string | Date | null | undefined): string | null {
  if (!value) return null;
  const date = value instanceof Date ? value : new Date(value);
  return Number.isNaN(date.getTime()) ? null : date.toISOString();
}

const idle = new QueryRequest({ type: Conversation.type, name: 'stream-inbox:pager-idle' });

/**
 * Now + the latest page, and back from there. The page is the dock URL's `before` (null = now), so
 * every button only navigates: Older is the oldest row shown, Newer is worked out ahead by a small
 * query over the rows just above this page, Now drops `before`.
 */
export function StreamInboxPager({
  scope,
  view,
  rows,
  among,
  page,
  mobile,
  hasSources,
}: {
  mobile?: boolean;
  hasSources?: boolean;
  scope: ConversationScope;
  view: StreamInboxViewMode;
  /** The conversation ids the list pages through instead of the view's rows: the starred ones, or a search's hits. */
  among?: readonly string[];
  /** The page shown, newest first. */
  rows: Conversation[];
  /** Private grouping uses its own group cursors, independent of the displayed parent timestamps. */
  page?: StreamInboxGroupPage;
}) {
  const { navigation, currentDock } = useDockNavigation();
  const before = currentDock?.pageBefore ?? null;
  const newest = page ? null : isoOf(rows[0]?.recency);
  const oldest = page ? page.older : isoOf(rows[rows.length - 1]?.recency);

  const newerRequest = useMemo(
    () => (before && newest ? newerBoundaryRequest(scope, view, newest, among) : null),
    [before, newest, scope, view, among],
  );
  const { data: above = [], hasMore: moreAbove = false } = useEntitiesQuery<Conversation>(newerRequest ?? idle, {
    enabled: newerRequest !== null,
  });
  // Not a full page above, or nothing past it: the newer page is now.
  const newerBefore = page ? page.newer : newerPageBefore(above, moreAbove);

  // An older page the store cannot fill asks the sources, once per page: one page each, older than
  // what is shown (or than the page's bound when nothing is). What arrives joins this live page.
  // Archived, Starred and a search's hits page the rows held here; the sources are never asked for more of them.
  const hub = isHubOnly();
  const storeOnly = view === 'archived' || !!among || (mobile && (!hasSources || hub));
  const short = page ? !page.has_older : rows.length < STREAM_INBOX_PAGE_SIZE;
  const askBefore = page ? page.source_before : oldest ?? before;
  // Asking the sources for more is the desktop's (its channels); the hub page pages its own rows.
  const askKey = before && short && !storeOnly && askBefore && !hub ? `${scopeKey(scope)}|${view}|${askBefore}` : null;
  const [asked, setAsked] = useState<{ key: string; status: 'loading' | 'more' | 'exhausted' } | null>(null);
  useEffect(() => {
    if (!askKey || !askBefore) return;
    let stale = false;
    setAsked({ key: askKey, status: 'loading' });
    void loadOlderConversations(askBefore, scope).then(
      (result) => !stale && setAsked({ key: askKey, status: result.exhausted ? 'exhausted' : 'more' }),
      () => !stale && setAsked({ key: askKey, status: 'more' }),
    );
    return () => {
      stale = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- keyed on askKey
  }, [askKey]);
  const status = askKey && asked?.key === askKey ? asked.status : null;

  // Older stays offered while there is a row to step back from, until the sources say nothing is left.
  // A store-only view's short page is its last one.
  const lastPage = storeOnly && short;
  const hasOlder = !!oldest && !lastPage && status !== 'exhausted' && status !== 'loading';
  if (!currentDock || (!before && (!oldest || (mobile && lastPage)))) return null;

  const go = (next: string | null) => navigation.openDock(currentDock.withPageBefore(next));
  return (
    <div
      className={
        mobile
          ? 'flex flex-wrap items-center justify-center gap-2 py-3 [&_button]:min-h-11'
          : 'flex items-center justify-center gap-2 py-3'
      }
      data-testid="stream-inbox-pager"
    >
      {before && (
        <>
          <Button variant="ghost" size="sm" onClick={() => go(null)} data-testid="stream-inbox-page-now">
            <ChevronsLeft className="me-1 h-3.5 w-3.5 rtl:rotate-180" />
            <Trans>Now</Trans>
          </Button>
          <Button variant="outline" size="sm" onClick={() => go(newerBefore)} data-testid="stream-inbox-page-newer">
            <ChevronLeft className="me-1 h-3.5 w-3.5 rtl:rotate-180" />
            <Trans>Newer</Trans>
          </Button>
        </>
      )}
      {status === 'loading' && (
        <span className="text-xs text-muted-foreground" data-testid="stream-inbox-page-loading">
          <Trans>Fetching older messages…</Trans>
        </span>
      )}
      {status === 'exhausted' && rows.length === 0 && (
        <span className="text-xs text-muted-foreground" data-testid="stream-inbox-page-exhausted">
          <Trans>No older conversations</Trans>
        </span>
      )}
      <Button
        variant="outline"
        size="sm"
        disabled={!hasOlder}
        onClick={() => go(oldest)}
        data-testid="stream-inbox-page-older"
      >
        <Trans>Older</Trans>
        <ChevronRight className="ms-1 h-3.5 w-3.5 rtl:rotate-180" />
      </Button>
    </div>
  );
}

import { useCallback, useEffect, useState } from 'react';
import { BrowserTab, QueryRequest, type BrowserStatus, type Project } from '@sdk';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import { useProjectLocation } from '@src/hooks/use-project-location';

/** As often as the footer's browser chip asks: a window closed a moment ago shows on the row. */
const POLL_MS = 5000;

/** One request for every row that asks at once: a list of channels asks once, not once per row. */
let shared: { project: Project; at: number; pending: Promise<BrowserStatus | null> } | null = null;

function statusOf(project: Project, fresh: boolean, session: string): Promise<BrowserStatus | null> {
  // A session's answer also holds the browser only it was given (one no list shows): its own, never shared.
  if (session) return project.browserStatus(session).catch(() => null);
  const now = Date.now();
  if (!fresh && shared && shared.project === project && now - shared.at < POLL_MS) return shared.pending;
  const pending = project.browserStatus().catch(() => null);
  shared = { project, at: now, pending };
  return pending;
}

/** This computer's browsers and the one selected on it, live — the footer chip's poll (`BrowserChip`), without
 *  a session: a channel reads through the computer's choice, not the open tab's. `session` (a process id): the browser
 *  that session has is in the answer too, listed or not. `refresh` asks again now. */
export function useChannelBrowsers(session = ''): {
  status: BrowserStatus | null;
  project: Project | null;
  refresh: () => void;
} {
  const { project } = useProjectLocation();
  const [status, setStatus] = useState<BrowserStatus | null>(null);
  const load = useCallback(
    (fresh = false) => {
      if (project)
        void statusOf(project, fresh, session).then((next) =>
          // The same answer again keeps the old object: a poll that finds nothing new re-renders nothing.
          setStatus((prev) => (JSON.stringify(prev) === JSON.stringify(next) ? prev : next)),
        );
    },
    [project, session],
  );
  useEffect(() => {
    load();
    // A hidden tab shows nothing: skip its polls, catch up when it is shown again.
    const tick = () => !document.hidden && load();
    const id = window.setInterval(tick, POLL_MS);
    document.addEventListener('visibilitychange', tick);
    return () => {
      window.clearInterval(id);
      document.removeEventListener('visibilitychange', tick);
    };
  }, [load]);
  const refresh = useCallback(() => load(true), [load]);
  return { status, project: project ?? null, refresh };
}

/** Every tab a browser holds for an owner (`BrowserTab` rows) — one query, global like the browsers. */
const browserTabsQuery = new QueryRequest({ type: BrowserTab.type, scope: [], name: 'browser-tabs:list' });

/** The tab `owner` (a TypeId string) holds in `browser`; null when it has none yet. */
export function useBrowserTab(browser: string, owner: string): BrowserTab | null {
  const { data = [] } = useEntitiesQuery(browserTabsQuery);
  return (data as BrowserTab[]).find((tab) => tab.browser === browser && tab.owner === owner) ?? null;
}

/** The tab row with this id (a session's `browser_tab`); null for none. A session may hold several tabs, only one
 *  of them current. */
export function useBrowserTabById(id: string | null | undefined): BrowserTab | null {
  const { data = [] } = useEntitiesQuery(browserTabsQuery);
  return id ? ((data as BrowserTab[]).find((tab) => tab.id === id) ?? null) : null;
}

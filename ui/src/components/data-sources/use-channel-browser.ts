import { useCallback, useEffect, useState } from 'react';
import type { BrowserStatus, Project } from '@sdk';
import { useProjectLocation } from '@src/hooks/use-project-location';

/** As often as the footer's browser chip asks: a window closed a moment ago shows on the row. */
const POLL_MS = 5000;

/** One request for every row that asks at once: a list of channels asks once, not once per row. */
let shared: { project: Project; at: number; pending: Promise<BrowserStatus | null> } | null = null;

function statusOf(project: Project, fresh: boolean): Promise<BrowserStatus | null> {
  const now = Date.now();
  if (!fresh && shared && shared.project === project && now - shared.at < POLL_MS) return shared.pending;
  const pending = project.browserStatus().catch(() => null);
  shared = { project, at: now, pending };
  return pending;
}

/** This computer's browsers and the one selected on it, live — the footer chip's poll (`BrowserChip`), without
 *  a session: a channel reads through the computer's choice, not the open tab's. `refresh` asks again now. */
export function useChannelBrowsers(): { status: BrowserStatus | null; project: Project | null; refresh: () => void } {
  const { project } = useProjectLocation();
  const [status, setStatus] = useState<BrowserStatus | null>(null);
  const load = useCallback(
    (fresh = false) => {
      if (project)
        void statusOf(project, fresh).then((next) =>
          // The same answer again keeps the old object: a poll that finds nothing new re-renders nothing.
          setStatus((prev) => (JSON.stringify(prev) === JSON.stringify(next) ? prev : next)),
        );
    },
    [project],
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

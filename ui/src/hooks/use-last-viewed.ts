import { useEffect, useState } from 'react';

const STORAGE_KEY = 'doc-last-viewed';
const KEEP = 500;
/** Back this soon (a remount, a look at another tab) is still the same view. */
const SAME_VIEW_MS = 60_000;

/** `at`: last on screen. `before`: the end of the view before that one, or this one's start if it is the first. */
type Views = Record<string, { at: number; before: number }>;

function read(): Views {
  try {
    return (JSON.parse(localStorage.getItem(STORAGE_KEY) ?? 'null') as Views | null) ?? {};
  } catch {
    return {};
  }
}

/** The end of the view before this one; now, on a first view. */
function viewBefore(path: string): number {
  const last = read()[path];
  const now = Date.now();
  if (!last) return now;
  return now - last.at < SAME_VIEW_MS ? last.before : last.at;
}

function save(path: string, before: number): void {
  const next = Object.entries({ ...read(), [path]: { at: Date.now(), before } })
    .sort(([, a], [, b]) => b.at - a.at)
    .slice(0, KEEP);
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(Object.fromEntries(next)));
  } catch {
    /* a full or unavailable quota costs only the label */
  }
}

/** When the document at `path` was viewed before now (on its first view: when it was opened). Records this view. */
export function useLastViewed(path: string | undefined): number | null {
  const [viewed, setViewed] = useState<number | null>(null);
  useEffect(() => {
    if (!path) return;
    const before = viewBefore(path);
    save(path, before);
    setViewed(before);
    return () => save(path, before);
  }, [path]);
  return viewed;
}

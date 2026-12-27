import { useEffect, useState, type ReactNode } from 'react';
import { KindValue } from '@src/components/value-viewer/KindValue';
import { valueAt } from '@src/components/value-viewer/value-file';

/** A page's request to use Flowpad, on a message written before App access held them. */
const PAGE_ACCESS_REQUEST = 'page.access_request';

/**
 * A message drawn by the value it carries: its `card.value.json` (`CARD_FILE`), shown in place by that
 * kind's viewer (the generic one else). `fallback` — the message's text — shows while the file is read
 * and when it cannot be. A page's request for access stays its text: a project can bring its own viewer for a
 * kind, and nothing but Flowpad may draw what the person approves (`conversation-app-access`).
 */
export function MessageValueCard({
  localPath,
  fallback,
  foreign,
}: {
  localPath: string;
  fallback?: ReactNode;
  /** Another person sent it (`KindValue`). */
  foreign: boolean;
}) {
  const [shown, setShown] = useState<Awaited<ReturnType<typeof valueAt>>>(null);
  useEffect(() => {
    let current = true;
    setShown(null);
    void valueAt(localPath).then((card) => current && setShown(card));
    return () => {
      current = false;
    };
  }, [localPath]);
  if (!shown || shown.kind === PAGE_ACCESS_REQUEST) return <>{fallback}</>;
  return <KindValue kind={shown.kind} value={shown.value} foreign={foreign} testId="message-value-card" />;
}

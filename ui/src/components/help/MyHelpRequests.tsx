import { useEffect, useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { helpRequests, type HelpRequestRow } from '@sdk';
import { useAfterPrimaryContent } from '@sdk/react/primary-content';
import { CircleCheck, CircleDot, Clock, LifeBuoy, User, X } from 'lucide-react';
import { COMPACT } from '@src/components/conversation/CategoryChips';
import { RowActions } from '@src/components/conversation/RowActions';
import { AMBER_CHIP, EMERALD_CHIP, MUTED_CHIP, VIOLET_CHIP } from '@src/components/conversation/conversation-category';
import { Badge } from '@src/components/ui/badge';
import { NavBadge } from '@src/components/ui/nav-badge';
import { cn } from '@src/lib/utils';
import { isHubOnly } from '@src/navigation/hub-runtime';

/** How many requests a list shows: the newest. */
const SHOWN = 8;

/** My help requests, newest first — read again whenever `refresh` changes. The hub sends a request at once, so there
 *  every one is already a task (`useMyVibeTasks`) and there is nothing more to list. */
export function useHelpRequests(refresh: unknown): HelpRequestRow[] {
  const started = useAfterPrimaryContent();
  const [rows, setRows] = useState<HelpRequestRow[]>([]);
  useEffect(() => {
    if (!started || isHubOnly()) return;
    let live = true;
    void helpRequests()
      .catch((): HelpRequestRow[] => [])
      .then((next) => live && setRows(next));
    return () => {
      live = false;
    };
  }, [refresh, started]);
  return rows;
}

/** One line per request: what was asked, of whom, and where it stands. `onClose`: one click closes a
 *  ticket that reached the hub — the rows are the caller's open desk tickets. */
export function HelpRequestList({
  rows,
  onOpen,
  onClose,
}: {
  rows: HelpRequestRow[];
  onOpen: (row: HelpRequestRow) => void;
  onClose: (row: HelpRequestRow) => void;
}) {
  const { t } = useLingui();
  // The same tones a ticket wears in the StreamInbox: waiting amber, live green, settled grey.
  const statusOf = (row: HelpRequestRow) => {
    if (!row.delivered) return { label: t`Not sent yet`, icon: Clock, tone: AMBER_CHIP };
    if (row.status === 'resolved') return { label: t`Resolved`, icon: CircleCheck, tone: MUTED_CHIP };
    if (row.status === 'closed') return { label: t`Closed`, icon: CircleCheck, tone: MUTED_CHIP };
    return { label: t`Open`, icon: CircleDot, tone: EMERALD_CHIP };
  };
  return (
    <>
      {rows.slice(0, SHOWN).map((row) => {
        const status = statusOf(row);
        const Recipient = row.kind === 'desk' ? LifeBuoy : User;
        return (
          <div key={row.conversation_id} className="group relative flex w-full items-center rounded hover:bg-accent">
            <button
              type="button"
              onClick={() => onOpen(row)}
              className={cn(
                'flex min-w-0 flex-1 items-center gap-2 px-2 py-1.5 text-start text-sm',
                row.delivered && 'pe-8',
              )}
              data-testid={`help-request-${row.conversation_id}`}
            >
              <span className="min-w-0 flex-1">
                <span className="block truncate">{row.title || t`Untitled request`}</span>
                <span className="mt-0.5 flex items-center gap-1">
                  {row.recipient_label && (
                    <Badge variant="outline" className={cn(COMPACT, 'min-w-0', VIOLET_CHIP)} data-chip-type="recipient">
                      <Recipient className="h-2.5 w-2.5 shrink-0" />
                      <span className="truncate">{row.recipient_label}</span>
                    </Badge>
                  )}
                  <Badge
                    variant="outline"
                    className={cn(COMPACT, 'shrink-0', status.tone)}
                    data-chip-type="status"
                    data-status={row.delivered ? row.status : 'unsent'}
                  >
                    <status.icon className="h-2.5 w-2.5" />
                    {status.label}
                  </Badge>
                </span>
              </span>
              <NavBadge count={row.unread} className="static shrink-0" />
            </button>
            {row.delivered && (
              <RowActions
                specs={[
                  {
                    key: 'close',
                    kind: 'icon',
                    icon: X,
                    label: t`Close ticket`,
                    onClick: () => onClose(row),
                    testId: `help-request-close-${row.conversation_id}`,
                  },
                ]}
              />
            )}
          </div>
        );
      })}
    </>
  );
}

import { useMemo, useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { ArrowLeft, CircleHelp, Ellipsis, MessageSquare, Plus, Star } from 'lucide-react';
import { sessionStatusConfig } from '@src/components/agentic-progress/shared/status-indicator';
import { isFavorite, processFor, useChatHistory } from '@src/components/chats-navigator/useChatHistory';
import { useRailEntries } from '@src/components/collapsed-sidebar/collapsed-sidebar';
import { sortNeedsYou } from '@src/components/collapsed-sidebar/NeedsYouMenu';
import { WorkerIcon, pickHistoryTitle } from '@src/components/entity-execution-panel/history-row';
import { Sheet, SheetClose, SheetContent, SheetTitle } from '@src/components/ui/sheet';
import { useResumeInTerminal } from '@src/hooks/use-resume-in-terminal';
import { useProject } from '@src/hooks/useProject';
import { WORKER_LABELS, type WorkerHistoryEntry } from '@src/hooks/useWorkerHistory';
import { defaultScopeFilter } from '@src/lib/scope-filter';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { formatTimeAgoShort } from '@src/utils/format-time-ago';

export function MobileChats() {
  const { t } = useLingui();
  const { navigation, currentDock } = useDockNavigation();
  const { project } = useProject();
  const { resumeInTerminal } = useResumeInTerminal();
  const waiting = useRailEntries().find((entry) => entry.id === 'chats')?.needsYou ?? [];
  const filters = useMemo(
    () => ({ scope: currentDock?.scopeFilter ?? defaultScopeFilter(project?.id ?? null), search: '' }),
    [currentDock, project?.id],
  );
  const { buckets, isLoading } = useChatHistory(filters);
  const starred = currentDock?.options?.mobilePanel === 'starred';
  const rows = buckets.flatMap((b) => b.entries).filter((entry) => !starred || isFavorite(entry));
  const [chosen, choose] = useState<WorkerHistoryEntry | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const process = chosen && processFor(chosen);
  const open = (entry: WorkerHistoryEntry) =>
    resumeInTerminal(entry.worker_id, undefined, undefined, entry.worker_type);
  const show = (panel: 'chats' | 'starred') =>
    navigation.openDock((currentDock ?? DockPointer.root()).withOption('mobilePanel', panel));

  async function toggleStar() {
    if (!process || saving) return;
    const before = process.favorite_index;
    setSaving(true);
    try {
      process.favorite_index = before == null ? Date.now() : null;
      await process.save();
      choose(null);
    } catch {
      process.favorite_index = before;
      setError(t`Could not update this chat. Try again.`);
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="mobile-page" data-testid="mobile-chats">
      <header className="mobile-header">
        {starred && (
          <button className="mobile-action" aria-label={t`Back`} onClick={() => show('chats')}>
            <ArrowLeft className="rtl:-scale-x-100" />
          </button>
        )}
        <h1 className="mobile-title flex-1">{starred ? t`Starred chats` : t`Chats`}</h1>
        <button
          className="mobile-action rounded-full bg-primary text-primary-foreground"
          aria-label={t`New chat`}
          onClick={() => navigation.goHome()}
        >
          <Plus />
        </button>
      </header>
      <div className="mobile-list">
        {!starred && waiting.length > 0 && (
          <>
            <h2 className="mobile-subtitle py-2 font-semibold">{t`Needs you`}</h2>
            {sortNeedsYou(waiting).map((session) => (
              <button
                className="mobile-row w-full text-start"
                key={session.id}
                onClick={() => void navigation.openShellProcess(session.id)}
              >
                <CircleHelp className="shrink-0 text-amber-600 dark:text-amber-400" />
                <span className="min-w-0">
                  <span className="block truncate font-semibold">{session.displayName || session.name}</span>
                  <span className="mobile-subtitle">{sessionStatusConfig(session.status, session).label}</span>
                </span>
              </button>
            ))}
          </>
        )}
        {!starred && (
          <div className="flex min-h-11 items-center justify-between">
            <h2 className="mobile-subtitle font-semibold">{t`Recent`}</h2>
            <button
              className="flex min-h-11 items-center gap-1 text-sm font-medium text-brand-text"
              onClick={() => show('starred')}
            >
              <Star size={16} /> {t`Starred`}
            </button>
          </div>
        )}
        {rows.map((entry) => {
          const session = processFor(entry);
          const title = pickHistoryTitle(session, entry);
          return (
            <div key={entry.worker_id} className="mobile-row">
              <button
                className="flex min-h-11 min-w-0 flex-1 items-center gap-3 text-start"
                onClick={() => open(entry)}
              >
                <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-[var(--mobile-tint)]">
                  <WorkerIcon workerType={entry.worker_type} className="size-5" />
                </span>
                <span className="min-w-0">
                  <span className="block truncate font-semibold">{title}</span>
                  <span className="mobile-subtitle block truncate">
                    {[
                      WORKER_LABELS[entry.worker_type],
                      entry.project_name,
                      formatTimeAgoShort(entry.last_active_at || entry.last_active_time),
                    ]
                      .filter(Boolean)
                      .join(' · ')}
                  </span>
                </span>
              </button>
              {session && (
                <button
                  className="mobile-action"
                  aria-label={t`Chat options for ${title}`}
                  onClick={() => {
                    setError('');
                    choose(entry);
                  }}
                >
                  {session.favorite_index != null ? (
                    <Star size={19} className="fill-current text-amber-500" />
                  ) : (
                    <Ellipsis size={20} />
                  )}
                </button>
              )}
            </div>
          );
        })}
        {!rows.length && (
          <p className="mobile-subtitle py-6" role="status">
            {isLoading ? t`Loading chats…` : starred ? t`No starred chats.` : t`No chats yet. Start a new chat above.`}
          </p>
        )}
      </div>
      <Sheet
        open={!!chosen}
        onOpenChange={(visible) => {
          if (!visible && !saving) choose(null);
        }}
      >
        {chosen && (
          <SheetContent side="bottom" className="rounded-t-2xl pb-[calc(1rem+var(--sab))]" aria-describedby={undefined}>
            <SheetTitle className="truncate pe-6">{pickHistoryTitle(process, chosen)}</SheetTitle>
            <button
              className="flex min-h-12 w-full items-center gap-3"
              disabled={!process || saving}
              onClick={() => void toggleStar()}
            >
              <Star size={19} /> {process?.favorite_index != null ? t`Unstar chat` : t`Star chat`}
            </button>
            {error && (
              <p role="alert" className="text-sm text-destructive">
                {error}
              </p>
            )}
            <SheetClose asChild>
              <button
                className="flex min-h-12 w-full items-center gap-3"
                disabled={saving}
                onClick={() => open(chosen)}
              >
                <MessageSquare size={19} /> {t`Open chat`}
              </button>
            </SheetClose>
            <SheetClose className="mt-2 min-h-11 w-full rounded-xl bg-muted" disabled={saving}>{t`Cancel`}</SheetClose>
          </SheetContent>
        )}
      </Sheet>
    </section>
  );
}

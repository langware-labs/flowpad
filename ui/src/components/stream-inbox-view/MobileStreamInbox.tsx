import { useRef, useState, type ReactNode } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { Check, Ellipsis, MessageSquareReply, Search, SlidersHorizontal, SquarePen, X } from 'lucide-react';
import { Task } from '@sdk';
import { RecordType } from '@sdk/resource_management/fs_records';
import type { ActionSpec } from '@src/components/conversation/conversation-category';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { terminalProfile } from '@src/components/spotlight/profiles';
import { useMultiTypeSearch } from '@src/components/spotlight/useMultiTypeSearch';
import { Dialog, DialogClose, DialogContent, DialogTitle, DialogTrigger } from '@src/components/ui/dialog';
import { SegmentedControl } from '@src/components/ui/segmented-control';
import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import type { StreamInboxViewMode } from '@src/navigation/DockPointer';
import { navigateToResult } from '@src/navigation/record-type-nav';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

const option = 'flex min-h-11 w-full items-center gap-3 rounded-lg px-2 text-start text-sm font-medium active:bg-muted';

/** Keep the same actions on both layouts. The phone puts advanced controls in its filter sheet. */
export function StreamInboxToolbar({
  mobile,
  selecting,
  filters,
  mode,
  onView,
  unread,
  onCompose,
  search,
  onSearch,
  onClear,
  filtered,
  children,
}: {
  mobile: boolean;
  selecting: boolean;
  filters: ReactNode;
  mode: StreamInboxViewMode;
  onView: (value: StreamInboxViewMode) => void;
  unread: number;
  onCompose: () => void;
  search: string;
  onSearch?: (text: string) => void;
  onClear: () => void;
  filtered: boolean;
  children: ReactNode;
}) {
  const { t } = useLingui();
  const selection = selecting ? { inert: '' } : {};
  if (!mobile) return <div {...selection}>{children}</div>;
  const searching = !!search.trim();
  const views: [StreamInboxViewMode, string][] = [
    ['all', t`All`],
    ['unread', t`Unread`],
    ['starred', t`Starred`],
  ];
  return (
    <div {...selection}>
      <header className="mobile-header">
        <h1 className="mobile-title min-w-0 truncate">
          {searching
            ? t`Search`
            : mode === 'archived'
              ? t`Archived`
              : mode === 'invites'
                ? t`Invitations`
                : t`Stream Inbox`}
        </h1>
        {onSearch && !searching && (mode === 'all' || mode === 'unread') && unread > 0 && (
          <span
            className="rounded-lg bg-[var(--mobile-tint)] px-2 py-1 text-xs font-semibold text-[var(--mobile-brand)]"
            aria-label={t`${unread} unread`}
          >
            {unread}
          </span>
        )}
        <button
          type="button"
          className="ms-auto grid size-11 shrink-0 place-items-center rounded-full bg-primary text-primary-foreground"
          aria-label={t`New conversation`}
          data-testid="stream-inbox-new-conversation-button"
          onClick={onCompose}
        >
          <SquarePen size={20} />
        </button>
      </header>
      <div className="mx-[18px] mb-3 flex items-center rounded-2xl bg-[var(--mobile-wash)] ps-3 text-[var(--mobile-quiet)] focus-within:ring-2 focus-within:ring-primary">
        {onSearch ? (
          <>
            <Search size={18} />
            <input
              type="search"
              className="h-11 min-w-0 flex-1 bg-transparent ps-2 text-foreground focus:outline-none"
              value={search}
              placeholder={t`Search stream inbox`}
              aria-label={t`Search stream inbox`}
              data-testid="stream-inbox-search-input"
              onChange={(event) => onSearch(event.target.value)}
            />
          </>
        ) : (
          <span className="text-sm">
            <Trans>Filter stream inbox</Trans>
          </span>
        )}
        <Dialog>
          <DialogTrigger asChild>
            <button
              type="button"
              className={cn('mobile-action ms-auto', filtered && 'text-primary')}
              aria-label={t`Filter stream inbox`}
            >
              <SlidersHorizontal size={18} />
            </button>
          </DialogTrigger>
          <DialogContent aria-describedby={undefined} className="gap-1">
            <DialogTitle className="mb-2">
              <Trans>Filter stream inbox</Trans>
            </DialogTitle>
            {onSearch &&
              [...views, ['archived', t`Archived`] as const].map(([key, label]) => (
                <DialogClose key={key} className={option} onClick={() => onView(key)}>
                  {key === 'all' ? t`All messages` : label}
                  {mode === key && <Check className="ms-auto text-primary" size={18} />}
                </DialogClose>
              ))}
            <DialogClose className={cn(option, 'justify-center bg-muted')} onClick={onClear}>
              <Trans>Clear filters</Trans>
            </DialogClose>
            <details className="min-w-0 [&_button]:min-h-11">
              <summary className="cursor-pointer py-3 text-sm font-medium">
                <Trans>Channels, contacts and more</Trans>
              </summary>
              {filters}
              {children}
            </details>
          </DialogContent>
        </Dialog>
      </div>
      {onSearch && !searching && (
        <SegmentedControl
          options={views}
          value={mode}
          onChange={onView}
          testId="stream-inbox-view"
          ariaLabel={t`Stream inbox view`}
          className="mobile-segments mx-[18px] mb-2 [&_button[aria-checked=true]]:ring-0"
        />
      )}
    </div>
  );
}

export function MobileMessageActions({
  subject,
  actions,
  onReply,
  children,
}: {
  subject: string;
  actions: ActionSpec[];
  onReply?: () => void;
  children: ReactNode;
}) {
  const { t } = useLingui();
  return (
    <Dialog>
      <DialogTrigger asChild>
        <button type="button" aria-label={t`Message actions`} className="mobile-action text-muted-foreground">
          <Ellipsis size={20} />
        </button>
      </DialogTrigger>
      <DialogContent aria-describedby={undefined} className="gap-1">
        <DialogTitle dir="auto" className="mb-2 break-words pe-6">
          {subject}
        </DialogTitle>
        {onReply && (
          <DialogClose className={option} onClick={onReply}>
            <MessageSquareReply size={18} />
            <Trans>Reply</Trans>
          </DialogClose>
        )}
        {actions.map(({ key, label, onClick, icon: Icon, disabled, testId, active, tone }) => (
          <DialogClose
            key={key}
            className={cn(option, tone === 'destructive' && 'text-destructive')}
            disabled={disabled}
            aria-pressed={active}
            data-testid={testId}
            onClick={onClick}
          >
            {Icon && <Icon size={18} className={active ? 'fill-amber-500 text-amber-500' : ''} />}
            {key === 'archive' ? t`Archive` : key === 'favorite' && !active ? t`Star conversation` : label}
          </DialogClose>
        ))}
        {children}
        <DialogClose className={cn(option, 'justify-center bg-muted')}>
          <Trans>Cancel</Trans>
        </DialogClose>
      </DialogContent>
    </Dialog>
  );
}

// Only mounted on a machine-backed stream inbox with an active message query.
const chatTypes = terminalProfile.allowedEntityTypes ?? [];
const relatedTypes = [...chatTypes, RecordType.MARKDOWN, Task.type];

export function MobileRelatedResults({
  query,
  empty,
  onClear,
}: {
  query: string;
  empty: boolean;
  onClear: () => void;
}) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const { results, answeredQuery } = useMultiTypeSearch(query, relatedTypes);
  if (answeredQuery !== query.trim()) return null;
  if (empty && !results.length) {
    return (
      <div className="flex h-48 flex-col items-center justify-center gap-3 text-muted-foreground">
        <span className="text-sm">
          <Trans>No matches</Trans>
        </span>
        <button className="min-h-11 rounded-lg border px-3 text-sm" type="button" onClick={onClear}>
          <Trans>Clear search</Trans>
        </button>
      </div>
    );
  }
  return [
    { label: t`Chats`, types: chatTypes },
    { label: t`Files`, types: [RecordType.MARKDOWN] },
    { label: t`Tasks`, types: [Task.type] },
  ].map(({ label, types }) => {
    const matches = results.filter((hit) => types.includes(hit.record_type)).slice(0, 3);
    if (!matches.length) return null;
    return (
      <section key={label} className="mx-[18px] my-3">
        <h2 className="mobile-subtitle">{label}</h2>
        {matches.map((hit) => {
          const Icon = iconForType(hit.record_type);
          return (
            <button
              key={hit.record_id}
              type="button"
              className={option}
              onClick={() => void navigateToResult(hit, navigation)}
            >
              <Icon className="size-5 shrink-0 text-[var(--mobile-brand)]" />
              <span dir="auto" className="truncate">
                {hit.fts_title || hit.name}
              </span>
            </button>
          );
        })}
      </section>
    );
  });
}

export function useMobileStreamInboxAction(restore: (id: string) => Promise<void>) {
  const { t } = useLingui();
  const [error, setError] = useState('');
  const [archived, setArchived] = useState<string | null>(null);
  const busy = useRef(new Set<string>());
  async function run(id: string, update: () => Promise<unknown>, archive = false) {
    if (busy.current.has(id)) return;
    busy.current.add(id);
    setError('');
    try {
      await update();
      setArchived(archive ? id : null);
    } catch (cause) {
      setError(errorMessage(cause, t`Could not update conversation`));
    } finally {
      busy.current.delete(id);
    }
  }
  const feedback = (error || archived) && (
    <div className="mx-4 my-1 flex items-center gap-2 rounded-xl bg-muted px-3 text-sm">
      {error ? (
        <span role="alert" className="text-destructive">
          {error}
        </span>
      ) : (
        <span role="status">
          <Trans>Conversation archived</Trans>
        </span>
      )}
      {archived && (
        <button
          type="button"
          className="ms-auto min-h-11 text-primary"
          onClick={() => void run(archived, () => restore(archived))}
        >
          <Trans>Undo</Trans>
        </button>
      )}
      <button
        type="button"
        className="mobile-action"
        aria-label={t`Dismiss`}
        onClick={() => {
          setArchived(null);
          setError('');
        }}
      >
        <X size={16} />
      </button>
    </div>
  );
  return { run, feedback };
}

/** The rows before they arrive: the picture, and three lines of its text (percent of the row). */
const SKELETON_ROWS = [
  [44, 58, 86],
  [30, 48, 93],
  [37, 62, 80],
  [47, 44, 100],
  [33, 53, 88],
  [42, 64, 97],
];
export function MobileStreamInboxSkeleton() {
  return (
    <div role="status" data-testid="stream-inbox-skeleton">
      <span className="sr-only">
        <Trans>Loading…</Trans>
      </span>
      {SKELETON_ROWS.map(([name, subject, text]) => (
        <div
          key={name}
          className="ms-[18px] flex min-h-24 gap-3 border-b border-[var(--mobile-line)] py-4 pe-14"
          aria-hidden
        >
          <span className="size-11 shrink-0 animate-pulse rounded-full bg-[var(--mobile-card)]" />
          <span className="flex min-w-0 flex-1 flex-col justify-center gap-2.5">
            <span className="h-[13px] animate-pulse rounded bg-[var(--mobile-card)]" style={{ width: `${name}%` }} />
            <span className="h-3 animate-pulse rounded bg-[var(--mobile-card)]" style={{ width: `${subject}%` }} />
            <span className="h-[11px] animate-pulse rounded bg-[var(--mobile-card)]" style={{ width: `${text}%` }} />
          </span>
        </div>
      ))}
    </div>
  );
}

import type { ReactNode } from 'react';
import { Funnel, X } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { Spec, Trigger, TypeId } from '@sdk';
import type { ContextRelation } from '@sdk/types/context-relation';
import { WorkerIcon } from '@src/components/entity-execution-panel/history-row';
import { labelForType } from '@src/components/graph-view/icons/iconRegistry';
import { useThingIcon } from '@src/components/graph-view/ui/ShownEntityIcon';
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@src/components/ui/table';
import { cn } from '@src/lib/utils';
import { formatTimeAgo } from '@src/utils/format-time-ago';
import { RELATED_GROUPS, relatedGroupOf, typesOf, useRelatedFilter, type RelatedGroup, type RelatedPlace } from './related-filter';
import { useRelatedItems } from './use-related-items';

/** One row of the list: something linked in the context, or something the place itself adds (a task's files). */
export interface RelatedItem {
  key: string;
  group: RelatedGroup;
  icon: ReactNode;
  name: string;
  type: string;
  /** When it last changed; a dash when unknown. */
  updated?: string | Date | null;
  title?: string;
  open: () => void;
  action?: ReactNode;
}

interface RelatedListProps {
  /** What is linked (`useRelatedItems`), and which kinds show (`useRelatedFilter`). */
  related: Pick<ReturnType<typeof useRelatedItems>, 'rows' | 'failed' | 'open'>;
  filter: ReturnType<typeof useRelatedFilter>;
  /** Rows that are not in the context. */
  extra?: readonly RelatedItem[];
  /** The linked entity (`<type>-<id>`) that comes first, and its button. */
  pinned?: { typeid: string; action: ReactNode } | null;
  /** Beside the header, before the filter. */
  headerActions?: ReactNode;
  /** Under "Nothing related yet": how to add something here. */
  emptyHint?: ReactNode;
  /** A narrow panel: one line a row, all of it the link. `onClose`: the list is a panel of its own, and closes. */
  compact?: { onClose?: () => void };
}

interface RelatedItemsProps extends Omit<RelatedListProps, 'related' | 'filter'> {
  typeId: TypeId;
  /** The place that shows the list: the person's filter is kept per place. */
  place: RelatedPlace;
  /** The groups this place hides until the person chooses. */
  startsHidden?: readonly RelatedGroup[];
}

const when = (item: RelatedItem) => (item.updated ? new Date(item.updated).getTime() : 0);

/**
 * Everything an entity is linked to, as one table: who holds it in its context and what it holds, plus the place's
 * own rows, newest first. The filter says which kinds show. Any page about one entity can carry it.
 */
export function RelatedItems({ typeId, place, startsHidden = [], ...list }: RelatedItemsProps) {
  const filter = useRelatedFilter(place, startsHidden);
  const related = useRelatedItems(typeId, { exclude: typesOf(filter.hidden) });
  return <RelatedList related={related} filter={filter} {...list} />;
}

/** The list itself, for a place that reads the links on its own (a draft has no panel when it is linked to nothing). */
export function RelatedList({ related, filter, extra = [], pinned, headerActions, emptyHint, compact }: RelatedListProps) {
  const { t } = useLingui();
  const thingIcon = useThingIcon();
  const { rows, failed, open } = related;

  const groupLabel: Record<RelatedGroup, string> = {
    conversations: t`Conversations`,
    sessions: t`Sessions`,
    automations: t`Automations`,
    tasks: t`Tasks`,
    files: t`Files and documents`,
    messages: t`Messages`,
    project: t`Project`,
  };

  const typeWord = (type: string, group: RelatedGroup) => {
    if (group === 'sessions') return t`Session`;
    if (type === Trigger.type) return t`Automation`;
    return type === Spec.type ? t`Plan` : labelForType(type);
  };

  const fromContext = (row: ContextRelation): RelatedItem => {
    const group = relatedGroupOf(row.type);
    const Icon = thingIcon(row.type, { id: new TypeId(row.typeid).id });
    return {
      key: row.typeid,
      group,
      icon: row.worker_type ? (
        <WorkerIcon workerType={row.worker_type} className="h-4 w-4" />
      ) : (
        <Icon className="h-4 w-4 text-muted-foreground" />
      ),
      name: row.name,
      type: typeWord(row.type, group),
      updated: row.updated,
      open: () => void open(row),
      action: row.typeid === pinned?.typeid ? pinned.action : undefined,
    };
  };

  const items = [...(rows ?? []).map(fromContext), ...extra]
    .filter((item) => !filter.hidden.has(item.group))
    .sort((a, b) => Number(b.key === pinned?.typeid) - Number(a.key === pinned?.typeid) || when(b) - when(a));

  // Nothing shows before the links are here: they would push the place's own rows down under the pointer.
  const loading = rows === null && !failed;

  return (
    <div className="flex flex-col" data-testid="related-items" data-loading={loading}>
      <div className={cn('flex items-center gap-1.5', compact ? 'px-2 pt-1.5' : 'border-b px-6 py-1.5')}>
        <span className="text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
          <Trans>Related</Trans>
        </span>
        {headerActions}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              className={cn(
                'rounded p-0.5 hover:bg-muted hover:text-foreground data-[state=open]:bg-muted data-[state=open]:text-foreground',
                filter.changed ? 'text-primary' : 'text-muted-foreground',
              )}
              title={t`Choose what to show`}
              aria-label={t`Choose what to show`}
              data-testid="related-filter"
              data-changed={filter.changed}
            >
              <Funnel className="h-3.5 w-3.5" />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" className="w-52">
            {RELATED_GROUPS.map((group) => (
              <DropdownMenuCheckboxItem
                key={group}
                checked={!filter.hidden.has(group)}
                onCheckedChange={() => filter.toggle(group)}
                onSelect={(event) => event.preventDefault()} // several can be chosen in one go
                data-testid={`related-filter-${group}`}
              >
                {groupLabel[group]}
              </DropdownMenuCheckboxItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
        {compact?.onClose && (
          <button
            type="button"
            className="ms-auto rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground"
            onClick={compact.onClose}
            title={t`Close`}
            aria-label={t`Close`}
            data-testid="related-close"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        )}
      </div>

      <div className={compact ? 'p-1' : 'p-3'}>
        {failed && (
          <p className="px-2 py-1 text-xs text-muted-foreground">
            <Trans>Could not load what is linked to this.</Trans>
          </p>
        )}
        {items.length > 0 && !loading && compact ? (
          items.map((item) => (
            <button
              key={item.key}
              type="button"
              onClick={item.open}
              className="flex w-full min-w-0 items-center gap-2 rounded px-1.5 py-1 text-start text-xs hover:bg-muted"
              title={`${item.type}: ${item.title ?? item.name}`}
              data-testid="related-row"
              data-group={item.group}
            >
              <span className="flex shrink-0">{item.icon}</span>
              <span className="min-w-0 flex-1 truncate">{item.name}</span>
              <span className="shrink-0 text-muted-foreground">{formatTimeAgo(item.updated)}</span>
            </button>
          ))
        ) : items.length > 0 && !loading ? (
          <Table className="table-fixed">
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead className="h-8 text-xs">
                  <Trans>Name</Trans>
                </TableHead>
                <TableHead className="h-8 w-[130px] text-xs">
                  <Trans>Type</Trans>
                </TableHead>
                <TableHead className="h-8 w-[110px] text-xs">
                  <Trans>Updated</Trans>
                </TableHead>
                <TableHead className="h-8 w-[100px]" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.map((item) => (
                <TableRow key={item.key} className="group" data-testid="related-row" data-group={item.group}>
                  <TableCell>
                    <span className="flex min-w-0 items-center gap-2">
                      <span className="flex shrink-0">{item.icon}</span>
                      <button
                        type="button"
                        onClick={item.open}
                        className="min-w-0 flex-1 truncate text-start hover:underline"
                        title={item.title ?? item.name}
                      >
                        {item.name}
                      </button>
                    </span>
                  </TableCell>
                  <TableCell className="truncate text-muted-foreground">{item.type}</TableCell>
                  <TableCell className="text-muted-foreground">{formatTimeAgo(item.updated) ?? '—'}</TableCell>
                  <TableCell>
                    <span className="flex h-7 items-center justify-end">{item.action}</span>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : failed ? null : (
          <div
            className={cn(
              'flex flex-col items-center justify-center gap-1 text-muted-foreground',
              compact ? 'p-2 text-center text-xs' : 'min-h-24 text-sm',
            )}
          >
            {loading ? (
              <Trans>Loading…</Trans>
            ) : filter.changed ? (
              <>
                <Trans>Nothing of the kinds switched on.</Trans>
                <button type="button" onClick={filter.showAll} className="text-xs underline" data-testid="related-show-all">
                  <Trans>Show all</Trans>
                </button>
              </>
            ) : (
              <>
                <Trans>Nothing related yet</Trans>
                {emptyHint && <span className="text-xs">{emptyHint}</span>}
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

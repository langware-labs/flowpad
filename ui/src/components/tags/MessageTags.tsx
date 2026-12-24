import { forwardRef, Fragment, useEffect, useMemo, useRef, useState, type ButtonHTMLAttributes, type ComponentType, type ReactNode } from 'react';
import { ChevronDown, ChevronRight, Plus, Tag as TagIcon, X, Zap } from 'lucide-react';
import { Plural, Trans, useLingui } from '@lingui/react/macro';
import {
  Conversation,
  dataManager,
  FlowMessage,
  QueryRequest,
  Tag,
  tagIsWithin,
  tagTree,
  type AgenticProcess,
  type MessageAutomationEntry,
  type MessageTagAssignment,
} from '@sdk';
import { useMutation, useQuery } from '@tanstack/react-query';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import { useAutomations } from '@src/hooks/automations/useAutomations';
import { EntityChip, iconForEntity } from '@src/components/conversation/EntityChip';
import { badgeVariants } from '@src/components/ui/badge';
import { Button } from '@src/components/ui/button';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { HoverCard, HoverCardContent, HoverCardTrigger } from '@src/components/ui/hover-card';
import { ColorPicker } from '@src/components/ui/color-picker';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import { tagChipStyle } from './tag-chip';
import { TagBrowserButton } from './TagBrowserButton';
import { TagInput } from './TagInput';
import { TagOffIcon } from './TagOffIcon';
import { messageTagContext, messageTagEditor, messageTagReturn } from './message-tag-navigation';
import { useMessagePanel } from './use-message-panel';
import { AutomateCard, AutomateSessionChip } from '@src/components/conversation/AutomateMessage';
import { automateMessageIds, automateState } from '@src/hooks/conversation/useMessageAutomationSessions';
import { startAutomateSession } from '@src/components/conversation/useConversationSession';
import { usePrimaryWorkerType } from '@src/components/terminal/openers/useLastWorkerType';
import { MODE_ICONS } from '@src/components/view-mode/mode-vocabulary';
import { conversationMessagesRequest } from '@src/components/conversation/conversation-messages-query';
import { dataContext } from '@sdk';
import { formatTimeAgo } from '@src/components/project-activity-strip/project-activity-utils';

export const streamInboxTagsQuery = new QueryRequest({ type: Tag.type, scope: [], name: 'tags:definitions' });
export const classificationSettingsKey = ['tags', 'classification-settings'];
const VibeIcon = MODE_ICONS.vibe;

export function useTagDefinitions() {
  const live = useEntitiesQuery<Tag>(streamInboxTagsQuery);
  const shipped = useQuery({
    queryKey: ['tags', 'shipped-definitions'],
    queryFn: () => Tag.definitions(),
    retry: false,
  });
  return useMemo(() => {
    const rows = live.data ?? [];
    const named = new Set(rows.map((row) => row.name));
    return [...rows, ...(shipped.data ?? []).filter((tag) => tag.system && !named.has(tag.name))];
  }, [live.data, shipped.data]);
}

/** Each tag's colour by name, for the chips and icons that draw it. */
function useTagColors(): Map<string, string | null | undefined> {
  const definitions = useTagDefinitions();
  return useMemo(() => new Map(definitions.map((tag) => [tag.name ?? '', tag.color])), [definitions]);
}

/** The classification settings (enabled, root …), one cached read shared by the menu and the editor. */
export function useClassificationSettings() {
  const query = useQuery({
    queryKey: classificationSettingsKey,
    queryFn: () => FlowMessage.classificationSettings(),
    retry: false,
  });
  // The tree a message is classified into; the server's default until the settings arrive.
  return { settings: query.data, root: query.data?.root ?? 'stream_inbox' };
}

/** The message rules a tag starts: its own, and the ones a parent tag hands down (a rule on a tag also
 *  runs for every tag under it). Read from the automations list, shared with that screen's cache. */
export function useTagAutomations() {
  const { data = [] } = useAutomations({ poll: false });
  return useMemo(() => {
    const rules = data.filter((rule) => rule.when.event?.message_tags?.length);
    return (tag: string) =>
      rules.flatMap((rule) => {
        const from = rule.when.event!.message_tags!.find((ruleTag) => tagIsWithin(tag, ruleTag));
        return from ? [{ rule, from, inherited: from !== tag }] : [];
      });
  }, [data]);
}

/** The distinct enabled automations any of `tags` starts. */
function enabledRuleCount(rulesOf: ReturnType<typeof useTagAutomations>, tags: string[]): number {
  return new Set(tags.flatMap((tag) => rulesOf(tag).flatMap(({ rule }) => (rule.enabled ? [rule.id] : [])))).size;
}

/** How many enabled automations run on any of `tags` — the row chip's ⚡ count. */
export function useAutomationCount(tags: string[]): number {
  const rulesOf = useTagAutomations();
  return useMemo(() => enabledRuleCount(rulesOf, tags), [rulesOf, tags]);
}

/** ⚡, with the count when more than one. */
function ZapCount({ count, className }: { count: number; className?: string }) {
  return (
    <>
      <Zap className={`size-3 shrink-0 ${className ?? ''}`} />
      {count > 1 && <span>{count}</span>}
    </>
  );
}

/** One row of an automations list: a queue entry, or an automation on a message's tag that never ran
 *  (`not_run`, naming the message it can run on). */
export type AutomationRow = Omit<MessageAutomationEntry, 'status'> & {
  status: MessageAutomationEntry['status'] | 'not_run';
  message_id?: string;
};

/** The automations of a conversation's messages: the queued ones newest first, then each enabled automation
 *  on a message's tag that never ran there. Reads only while `enabled` (the Automations tab is open) — the
 *  shared, watched conversation-messages query. */
function useConversationAutomations(conversationId: string | null | undefined, enabled: boolean) {
  const request = useMemo(() => conversationMessagesRequest(conversationId ?? ''), [conversationId]);
  const { data } = useEntitiesQuery<FlowMessage>(request, { enabled: !!conversationId && enabled });
  const rulesOf = useTagAutomations();
  return useMemo(() => {
    const messages = data ?? [];
    const queued = messages
      .flatMap((message) => message.message_processing?.queue ?? [])
      .filter((entry) => entry.tag)
      .sort((a, b) => (b.queued_at ?? '').localeCompare(a.queued_at ?? ''));
    const notRun = messages.flatMap((message) => {
      const spent = new Set((message.message_processing?.queue ?? []).map((entry) => entry.trigger_id));
      return (message.tags ?? []).flatMap((tag) =>
        rulesOf(tag).flatMap(({ rule }) => {
          if (!rule.enabled || spent.has(rule.id)) return [];
          spent.add(rule.id);
          return [
            {
              id: `${message.id}:${rule.id}`,
              trigger_id: rule.id,
              automation_name: rule.name ?? '',
              tag,
              run_id: '',
              error: '',
              queued_at: '',
              status: 'not_run' as const,
              message_id: message.id,
            },
          ];
        }),
      );
    });
    // Runs a not-run row's automation on its message, once.
    const run = (row: AutomationRow) =>
      messages.find((message) => message.id === row.message_id)?.runAutomation(row.trigger_id) ?? Promise.resolve();
    return { rows: [...queued, ...notRun], run };
  }, [data, rulesOf]);
}

export { tagChipStyle };

/** The tags under `root` (`''`: all of them) as a tree: each node with its depth, intermediates included. */
export function treeRows(names: string[], root: string): Array<{ name: string; depth: number }> {
  const tree = tagTree(names.filter((name) => !root || tagIsWithin(name, root)));
  const rows: Array<{ name: string; depth: number }> = [];
  const walk = (parent: string, depth: number) => {
    for (const child of tree[parent] ?? []) {
      rows.push({ name: child, depth });
      walk(child, depth + 1);
    }
  };
  walk(root, 0);
  return rows;
}

type TagTreeRow = { name: string; depth: number };

/** The live (not deprecated) tags of the classification tree, as rows. */
export function useTagTreeRows(): TagTreeRow[] {
  const definitions = useTagDefinitions();
  const { root } = useClassificationSettings();
  return useMemo(
    () =>
      treeRows(
        definitions.filter((tag) => !tag.deprecated).map((tag) => tag.name ?? ''),
        root,
      ),
    [definitions, root],
  );
}

/**
 * The tag tree as a list. One component for every place that draws it: with `onToggle` each row is a tick (a
 * message's tags, the Stream Inbox's tag filter); with `onSelect` a row is picked by a click (the tag editor).
 */
/** A row is a tick (`onToggle`) or is picked by a click (`onSelect`) — one or the other, never a mix. */
type TagTreeMode =
  | {
      isOn: (name: string) => boolean;
      /** `on` is the tick's state before the click. */
      onToggle: (name: string, on: boolean) => void;
      optionTestId: string;
    }
  | {
      onSelect: (name: string) => void;
      selected: string | null;
      /** Scroll the list, never the page, to the selected row. */
      revealSelected?: boolean;
      rowTestId: (name: string) => string;
    };

export function TagTreeList({
  rows,
  trailing,
  root,
  muted,
  off,
  iconOf,
  after,
  className = 'max-h-64 overflow-auto',
  'data-testid': testId,
  ...mode
}: {
  rows: TagTreeRow[];
  trailing?: (name: string) => ReactNode;
  /** The tree's root, drawn as its first row: it is the tree, not a tag of it. */
  root?: string;
  /** A name no tag stands behind (the root, a level only its children define). */
  muted?: (name: string) => boolean;
  /** A row that is there to be read, not picked. */
  off?: (name: string) => false | 'plain' | 'faded';
  iconOf?: (name: string) => ComponentType<{ className?: string; color?: string }>;
  /** What sits under a row (the editor's add-a-tag form). */
  after?: (name: string) => ReactNode;
  className?: string;
  'data-testid'?: string;
} & TagTreeMode) {
  const colors = useTagColors();
  const list = useRef<HTMLUListElement>(null);
  const selectedRow = useRef<HTMLDivElement>(null);
  const reveal = 'onSelect' in mode && mode.revealSelected ? mode.selected : null;
  useEffect(() => {
    if (!reveal || !list.current || !selectedRow.current) return;
    const below = selectedRow.current.getBoundingClientRect().bottom - list.current.getBoundingClientRect().bottom;
    if (below > 0) list.current.scrollTop += below + list.current.clientHeight / 2;
  }, [reveal, rows]);
  const all = root ? [{ name: root, depth: 0 }, ...rows.map((row) => ({ ...row, depth: row.depth + 1 }))] : rows;
  return (
    <ul ref={list} className={className} data-testid={testId}>
      {all.map(({ name, depth }) => {
        const Icon = iconOf?.(name) ?? TagIcon;
        const isOff = off?.(name);
        const body = (
          <>
            <Icon className="size-3 shrink-0" color={colors.get(name) ?? undefined} />
            <span className={cn('min-w-0 truncate', muted?.(name) && 'italic text-muted-foreground')}>
              {name.split('.').at(-1)}
            </span>
            {trailing?.(name)}
          </>
        );
        const row = 'flex cursor-pointer items-center gap-2 rounded px-1 py-0.5 text-sm';
        const on = 'onToggle' in mode && mode.isOn(name);
        return (
          <li key={name} style={{ paddingInlineStart: 4 + depth * 16 }}>
            {'onToggle' in mode ? (
              <label className={cn(row, 'hover:bg-muted')}>
                <input
                  type="checkbox"
                  checked={on}
                  data-testid={`${mode.optionTestId}-${name}`}
                  onChange={() => mode.onToggle(name, on)}
                />
                {body}
              </label>
            ) : (
              <div
                ref={mode.selected === name ? selectedRow : undefined}
                role="button"
                tabIndex={isOff ? -1 : 0}
                aria-disabled={!!isOff || undefined}
                data-testid={mode.rowTestId(name)}
                onClick={() => !isOff && mode.onSelect(name)}
                onKeyDown={(e) => e.key === 'Enter' && !isOff && mode.onSelect(name)}
                className={cn(
                  row,
                  mode.selected === name ? 'bg-accent' : !isOff && 'hover:bg-muted',
                  isOff && 'cursor-default',
                  isOff === 'faded' && 'opacity-45',
                )}
              >
                {body}
              </div>
            )}
            {after?.(name)}
          </li>
        );
      })}
    </ul>
  );
}

/** The queue statuses a person can act on with Run again. */
const FAILED = ['failed', 'interrupted'];
/** The queue statuses still to come: what the ⚡ counts. */
const PENDING = ['queued', 'running'];
const NO_TAGS: string[] = [];

/** An entry that has run has a run to open; queued, cancelled and skipped ones do not. */
const hasRun = (entry: Pick<AutomationRow, 'run_id' | 'status'>) =>
  !!entry.run_id && !['queued', 'cancelled', 'skipped'].includes(entry.status);

/** Projection only: assignment and queue decisions are owned by the message actions. `automate` is the session
 *  asked to automate a message of a row's conversation; a bubble draws its own. */
export function MessageTags({
  message,
  compact = false,
  automate,
}: {
  message: FlowMessage;
  compact?: boolean;
  automate?: AgenticProcess;
}) {
  // Tags are a desktop feature: the hub has no Tag type and no classification settings to read.
  if (!dataContext.caps.localFiles) return null;
  return compact ? <TagCell message={message} automate={automate} /> : <MessageTagStrip message={message} />;
}

/** A Stream Inbox row's one tag cell: none → the crossed tag, one → its chip, more → the first + count.
 *  Every form opens the same quick menu. A row with no tags reads no definitions until it is opened. */
function TagCell({ message, automate }: { message: FlowMessage; automate?: AgenticProcess }) {
  // Read without a hook: the failed chip mounts on the few rows that have one, not on every row.
  const failed = (message.message_processing?.queue ?? []).find((entry) => FAILED.includes(entry.status));
  // The row speaks for its latest message. Once the automation is made, the tag's own ⚡ says so.
  const automating = automate && automateMessageIds(automate).includes(message.id) && automateState(automate) !== 'ready';
  // One QuickMenu whatever the count: ticking the first tag must not remount the open menu.
  return (
    <span
      data-testid="stream-inbox-message-tags"
      className="flex shrink-0 items-center"
      onClick={(e) => e.stopPropagation()}
    >
      {automating && (
        <span className="me-1 inline-flex">
          <AutomateSessionChip session={automate} />
        </span>
      )}
      {failed && <FailedAutomation message={message} name={failed.automation_name} />}
      <QuickMenu message={message}>
        <CellTrigger tags={message.tags ?? NO_TAGS} />
      </QuickMenu>
    </span>
  );
}

/** A row whose message has an automation that failed says so; the chip opens that message's queue. */
function FailedAutomation({ message, name }: { message: FlowMessage; name: string }) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const back = messageTagReturn(messageTagContext(message), 'queue');
  if (!back) return null;
  return (
    <button
      type="button"
      data-testid="stream-inbox-row-failed"
      title={t`${name} failed`}
      onClick={() => navigation.openDock(back)}
      className="me-1 inline-flex h-6 items-center gap-1 rounded-full border border-dashed border-destructive/60 px-2 text-[11px] text-destructive hover:bg-destructive/10"
    >
      <Zap className="size-3" />
      <Trans>failed</Trans>
    </button>
  );
}

/** No tags: the crossed tag. Else the first tag in its colour, plus how many more, then ⚡ (and the count
 *  when more than one) when automations run on its tags. The popover's trigger. */
const CellTrigger = forwardRef<HTMLButtonElement, { tags: string[] } & ButtonHTMLAttributes<HTMLButtonElement>>(
  function CellTrigger({ tags, ...props }, ref) {
    const { t } = useLingui();
    const automations = useAutomationCount(tags);
    const colors = useTagColors();
    const first = tags[0];
    if (!first) {
      return (
        <button
          ref={ref}
          type="button"
          {...props}
          data-testid="message-tags-menu"
          aria-label={t`No tags — add one`}
          title={t`No tags`}
          className="inline-flex h-6 items-center rounded-full border border-dashed border-foreground/60 px-2 text-foreground hover:bg-muted"
        >
          <TagOffIcon className="size-3" />
        </button>
      );
    }
    return (
      <button
        ref={ref}
        type="button"
        {...props}
        data-testid="message-tags-menu"
        data-message-tag={first}
        title={tags.join(', ')}
        style={tagChipStyle(colors.get(first))}
        className="inline-flex h-6 max-w-[10rem] items-center gap-1 rounded-full border border-border bg-muted/30 px-2.5 text-[11px] font-medium text-muted-foreground hover:bg-muted hover:text-foreground"
      >
        <TagIcon className="size-3 shrink-0" />
        <span className="truncate">{first.split('.').at(-1)}</span>
        {tags.length > 1 && <span className="shrink-0 opacity-70">+{tags.length - 1}</span>}
        {automations > 0 && (
          <span
            className="ms-0.5 inline-flex shrink-0 items-center gap-0.5 border-s border-border ps-1.5"
            title={t`${automations} automations run on these tags`}
            data-testid="message-tags-automations-count"
          >
            <ZapCount count={automations} />
          </span>
        )}
      </button>
    );
  },
);

/** One tag assigned to a message: opens its tag, names the automation that set it, removes it. */
function AssignedTag({ message, name, onRemove }: { message: FlowMessage; name: string; onRemove: () => void }) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const definitions = useTagDefinitions();
  const tag = definitions.find((item) => item.name === name);
  const context = messageTagContext(message);
  const assignment = message.message_processing?.assignments?.[name];
  const TriggerIcon = iconForEntity('trigger');
  const browse = <TagBrowserButton name={name} navigation={navigation} />;
  return (
    <span className="inline-flex shrink-0 items-center gap-0.5" data-message-tag={name}>
      <HoverCard openDelay={300}>
        <HoverCardTrigger asChild>
          <span>
            <EntityChip
              entity={{ type: Tag.type, id: tag?.id, name: name.split('.').at(-1) }}
              style={tagChipStyle(tag?.color)}
              onClick={() => navigation.openDock(messageTagEditor(message, name, { node: name }))}
            />
          </span>
        </HoverCardTrigger>
        <HoverCardContent className="w-auto max-w-80 p-3" data-testid={`tag-card-${name}`}>
          <TagCard name={name} tag={tag} assignment={assignment} browse={browse} />
        </HoverCardContent>
      </HoverCard>
      {/* HoverCard excludes its content from tab order and ignores touch. */}
      <span className="sr-only focus-within:not-sr-only pointer-coarse:not-sr-only">{browse}</span>
      {assignment?.source === 'automation' && assignment.trigger_id && (
        <button
          type="button"
          aria-label={t`Open source automation for ${name}`}
          data-testid={`tag-source-${name}`}
          onClick={() =>
            navigation.openDock(DockPointer.forAutomations({ trigger: assignment.trigger_id, ...context }))
          }
          className="rounded p-0.5 text-muted-foreground hover:bg-muted"
        >
          <TriggerIcon className="size-3" />
        </button>
      )}
      <button
        type="button"
        aria-label={t`Remove tag ${name}`}
        data-testid={`message-tag-remove-${name}`}
        onClick={onRemove}
        className="rounded p-0.5 text-muted-foreground hover:bg-muted"
      >
        <X className="size-3" />
      </button>
    </span>
  );
}

/** The hover card on an assigned tag: its full name, how and when it was applied, and its colour. */
function TagCard({
  name,
  tag,
  assignment,
  browse,
}: {
  name: string;
  tag: ReturnType<typeof useTagDefinitions>[number] | undefined;
  assignment?: MessageTagAssignment;
  browse: ReactNode;
}) {
  const { t } = useLingui();
  const { refetch } = useEntitiesQuery<Tag>(streamInboxTagsQuery);
  const recolor = useMutation({
    mutationFn: ({ row, color }: { row: Tag; color: string | null }) =>
      dataManager.save(row.typeId, [], { ...row.toJSON(), color }),
    onSuccess: () => void refetch(),
  });
  const TagIcon = iconForEntity('tag');
  const source = assignment?.source ?? 'manual';
  const appliedAt = assignment?.applied_at;
  const how =
    source === 'automation' ? t`by an automation` : source === 'classification' ? t`by the classifier` : t`manually`;
  return (
    <div className="flex flex-col gap-2 text-xs">
      <div className="flex items-center gap-1.5 break-all font-mono text-sm">
        <TagIcon className="size-3.5 shrink-0" style={{ color: tag?.color ?? undefined }} />
        {name}
        {browse}
      </div>
      <div className="text-muted-foreground">
        {appliedAt ? (
          <Trans>
            Applied {how} · {formatTimeAgo(appliedAt)}
          </Trans>
        ) : (
          <Trans>Applied {how}</Trans>
        )}
      </div>
      {tag instanceof Tag && !tag.system && (
        <ColorPicker size="sm" value={tag.color} onChange={(color) => recolor.mutate({ row: tag, color })} />
      )}
      {recolor.error && (
        <div className="rounded border border-destructive bg-destructive/10 px-2 py-1">
          {errorMessage(recolor.error, t`Could not change the color`)}
        </div>
      )}
    </div>
  );
}

/** Automation queue entries as rows: name, the tag that started it, how long ago, its status. Takes the
 *  entries, so a conversation's list and (later) one message's list are the same component. */
export function AutomationRunList({
  entries,
  context,
  tags = [],
  onRun,
}: {
  entries: AutomationRow[];
  /** Runs a `not_run` row once; absent → no Run button. */
  onRun?: (entry: AutomationRow) => Promise<void>;
  context: Record<string, string>;
  /** The message's tags: each is a group with its own "+", even with no automation yet. */
  tags?: string[];
}) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const colors = useTagColors();
  const [starting, setStarting] = useState<string | null>(null);
  const label: Partial<Record<AutomationRow['status'], string>> = {
    not_run: t`Not run`,
    succeeded: t`Done`,
    queued: t`Scheduled`,
    running: t`Running`,
    failed: t`Failed`,
  };
  // D1: a row opens its run; one that has not run yet opens the automation.
  const open = (entry: AutomationRow) =>
    navigation.openDock(
      hasRun(entry)
        ? DockPointer.forAutomations({ place: 'runs', run: entry.run_id, ...context })
        : DockPointer.forAutomations({ trigger: entry.trigger_id, ...context }),
    );
  return (
    <ul className="mt-2 max-h-64 overflow-auto pt-1" data-testid="conversation-automations">
      {[...new Set([...tags, ...entries.map((entry) => entry.tag)])].map((group) => (
        <Fragment key={group}>
          <li className="flex items-center gap-1 px-1 pt-1 text-[11px] text-muted-foreground" data-testid={`automation-tag-group-${group}`}>
            <TagIcon className="size-3" style={{ color: colors.get(group) ?? undefined }} />
            <span className="min-w-0 flex-1 truncate" title={group}>{group.split('.').at(-1)}</span>
            <button
              type="button"
              data-testid={`automation-tag-add-${group}`}
              title={t`New automation on ${group.split('.').at(-1)}`}
              onClick={() => navigation.openDock(DockPointer.forAutomations({ creating: 'message', tag: group, ...context }))}
              className="grid size-5 place-items-center rounded hover:bg-muted hover:text-foreground"
            >
              <Plus className="size-3.5" />
            </button>
          </li>
      {entries.filter((entry) => entry.tag === group).map((entry) => {
        const ago = entry.queued_at ? formatTimeAgo(entry.queued_at) : '';
        return (
          <li
            key={entry.id}
            className="flex items-center gap-2 rounded py-1.5 pe-1 ps-5 hover:bg-muted"
            data-testid={`conversation-automation-${entry.id}`}
            data-status={entry.status}
          >
            <button
              type="button"
              onClick={() => open(entry)}
              className="flex min-w-0 flex-1 items-center gap-2 text-start text-sm"
            >
              <Zap className="size-3 shrink-0 text-primary" />
              <span className="min-w-0 flex-1 truncate" title={ago ? t`Started by the ${entry.tag} tag · ${ago}` : undefined}>
                {entry.automation_name || t`Automation`}
              </span>
            </button>
            {entry.status === 'not_run' && onRun && (
              <Button
                size="sm"
                className="h-5 shrink-0 gap-1 px-1.5 text-[11px]"
                data-testid="automation-run"
                disabled={starting === entry.id}
                onClick={() => {
                  setStarting(entry.id);
                  void onRun(entry).finally(() => setStarting(null));
                }}
              >
                ▶ <Trans>Run</Trans>
              </Button>
            )}
            <span className="shrink-0 rounded-full border border-border px-1.5 text-[10px] text-muted-foreground">
              {label[entry.status] ?? entry.status}
            </span>
          </li>
        );
      })}
        </Fragment>
      ))}
    </ul>
  );
}

/** Add or remove one tag, with the failure said once. */
function useTagChange(message: FlowMessage) {
  const { t } = useLingui();
  const [error, setError] = useState<string | null>(null);
  const change = async (name: string, remove: boolean) => {
    setError(null);
    try {
      if (remove) await message.removeTag(name);
      else await message.addTag(name);
    } catch (e) {
      setError(errorMessage(e, t`Could not change tags`));
    }
  };
  return { error, change };
}

/** The quick menu around `children` (its trigger). Content mounts only while open. */
function QuickMenu({ message, children }: { message: FlowMessage; children: ReactNode }) {
  const { isOpen, setOpen, section, setSection } = useMessagePanel(message.id);
  const automating = section === 'automate';
  return (
    <Popover open={isOpen('picker')} onOpenChange={(open) => setOpen('picker', open)}>
      <PopoverTrigger asChild>{children}</PopoverTrigger>
      <PopoverContent
        // The menu opens with nothing focused; the card it turns into focuses its own field.
        onOpenAutoFocus={(e) => e.preventDefault()}
        align="end"
        collisionPadding={8}
        // Capped by the room on the LARGER side (24px: the gaps to the row and to the window's edge, on both sides).
        // Capped by the side it is on, a menu that grows always fits there, so it never moves to where there is room.
        className={cn(
          'max-h-[max(var(--radix-popover-content-available-height),var(--vvh)_-_var(--radix-popover-content-available-height)_-_var(--radix-popover-trigger-height)_-_24px)] p-3',
          automating ? 'w-96' : 'flex flex-col',
        )}
        data-testid="message-tags-picker"
      >
        {automating ? (
          <AutomateFromMenu message={message} onClose={() => setSection(null)} onStarted={() => setOpen('picker', false)} />
        ) : (
          <TagPicker message={message} onDone={() => setOpen('picker', false)} />
        )}
      </PopoverContent>
    </Popover>
  );
}

/** The wand: the same card a message has in its conversation, starting the same session. */
function AutomateFromMenu({ message, onClose, onStarted }: { message: FlowMessage; onClose: () => void; onStarted: () => void }) {
  const { t } = useLingui();
  const worker = usePrimaryWorkerType();
  return (
    <AutomateCard
      onAutomate={async (request) => {
        const conversation = message.conversation_id ? await Conversation.getById(message.conversation_id) : null;
        if (!conversation) throw new Error(t`This message is in no conversation`);
        await startAutomateSession({ conversation, messageId: message.id, worker, request });
      }}
      onClose={onClose}
      onStarted={onStarted}
    />
  );
}

/** What a click on a message's tag is for: automating messages like it. The tags are one line; the automations
 *  they start are a line that opens in place; everything about the tags themselves waits under Advanced. */
function TagPicker({ message, onDone }: { message: FlowMessage; onDone: () => void }) {
  const { t } = useLingui();
  const { navigation, currentDock, section, setSection } = useMessagePanel(message.id);
  const rulesOf = useTagAutomations();
  const { error, change } = useTagChange(message);
  const tags = message.tags ?? [];
  const context = messageTagContext(message, currentDock);
  // A tick shows at once; the message row catches up when the action answers.
  const [pending, setPending] = useState<Record<string, boolean>>({});
  const mutate = async (name: string, remove: boolean) => {
    setPending((all) => ({ ...all, [name]: !remove }));
    await change(name, remove);
    setPending((all) => Object.fromEntries(Object.entries(all).filter(([key]) => key !== name)));
  };
  const automationCount = enabledRuleCount(rulesOf, tags);
  const listOpen = section === 'automations';
  const automations = useConversationAutomations(message.conversation_id, listOpen);
  const advancedOpen = section === 'advanced';
  const ListChevron = listOpen ? ChevronDown : ChevronRight;
  const AdvancedChevron = advancedOpen ? ChevronDown : ChevronRight;
  return (
    <>
      <div className="mb-2 flex min-h-6 shrink-0 flex-wrap items-center gap-1" data-testid="message-picker-tags">
        {tags.length ? (
          tags.map((name) => (
            <AssignedTag key={name} message={message} name={name} onRemove={() => void mutate(name, true)} />
          ))
        ) : (
          <span className="inline-flex items-center gap-2 text-xs text-muted-foreground">
            <TagOffIcon className="size-3 text-foreground" />
            <Trans>No tags yet</Trans>
          </span>
        )}
      </div>
      {automationCount > 0 && (
        <div className={cn('mb-2', listOpen && 'flex min-h-0 flex-col')}>
          <button
            type="button"
            aria-expanded={listOpen}
            data-testid="message-tags-automations"
            onClick={() => setSection(listOpen ? null : 'automations')}
            className="flex w-full items-center gap-2 rounded px-1 py-1 text-sm hover:bg-muted"
          >
            <Zap className="size-3.5 shrink-0 text-primary" />
            <span className="min-w-0 flex-1 truncate text-start">
              <Plural value={automationCount} one="You have # automation" other="You have # automations" />
            </span>
            <ListChevron className="size-3.5 shrink-0 text-muted-foreground" />
          </button>
          {listOpen && (
            <AutomationRunList entries={automations.rows} onRun={automations.run} context={context} tags={tags} />
          )}
        </div>
      )}
      <div className="flex items-center gap-2">
        <Button
          size="sm"
          className="min-w-0 flex-1 gap-1.5"
          data-testid="message-tags-create-automation"
          onClick={() =>
            navigation.openDock(
              DockPointer.forAutomations({ creating: 'message', ...(tags[0] ? { tag: tags[0] } : {}), ...context }),
            )
          }
        >
          <Plus className="size-3.5" />
          <Trans>Create new automation</Trans>
        </Button>
        <button
          type="button"
          data-testid="message-tags-automate"
          aria-label={t`Automate messages like this`}
          title={t`Automate messages like this`}
          onClick={() => setSection('automate')}
          className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-violet-500/40 text-violet-500 hover:bg-violet-500/15"
        >
          <VibeIcon className="size-3.5" />
        </button>
      </div>
      <button
        type="button"
        aria-expanded={advancedOpen}
        data-testid="message-tags-advanced"
        onClick={() => setSection(advancedOpen ? null : 'advanced')}
        className="mt-2 flex items-center gap-1 self-start text-xs text-muted-foreground hover:text-foreground"
      >
        <AdvancedChevron className="size-3.5" />
        <Trans>Advanced</Trans>
      </button>
      {advancedOpen && (
        <TagPickerAdvanced
          message={message}
          rulesOf={rulesOf}
          isOn={(name) => pending[name] ?? tags.includes(name)}
          onTag={(name, remove) => void mutate(name, remove)}
          onDone={onDone}
        />
      )}
      {error && (
        <p role="alert" className="mt-2 rounded border border-destructive bg-destructive/10 px-2 py-1 text-xs text-foreground">
          {error}
        </p>
      )}
    </>
  );
}

/** The tags themselves: classify the message, add a tag, tick it in the tree, edit the tree. */
function TagPickerAdvanced({
  message,
  rulesOf,
  isOn,
  onTag,
  onDone,
}: {
  message: FlowMessage;
  rulesOf: ReturnType<typeof useTagAutomations>;
  isOn: (name: string) => boolean;
  onTag: (name: string, remove: boolean) => void;
  onDone: () => void;
}) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const tags = message.tags ?? [];
  const processing = message.message_processing;
  const [asking, setAsking] = useState(false);
  const classifyNow = async () => {
    setAsking(true);
    await message.classifyNow().catch(() => undefined);
    setAsking(false);
  };
  const rows = useTagTreeRows();
  const manageTags = (extra: Record<string, string> = {}) => messageTagEditor(message, tags[0] ?? '', extra);
  // The add field suggests this tree's tags, not every tag in use anywhere.
  const names = useMemo(() => rows.map((row) => row.name), [rows]);
  return (
    <>
      <div className="mt-2 flex items-center gap-2">
        <div className="min-w-0 flex-1">
          <TagInput tags={tags} hideTags suggestions={names} onAdd={(name) => onTag(name, false)} onRemove={(name) => onTag(name, true)} />
        </div>
        {/* Opens the tag tree's Try pane on this message and runs it at once (`run=1`). */}
        <Button
          size="sm"
          variant="outline"
          className="h-6 shrink-0 px-2"
          data-testid="message-tags-classify"
          onClick={() => navigation.openDock(manageTags({ run: '1' }))}
        >
          <Trans>Classify</Trans>
        </Button>
      </div>
      <TagTreeList
        rows={rows}
        className="mt-2 max-h-64 overflow-auto"
        data-testid="message-tags-tree"
        optionTestId="message-tag-option"
        isOn={isOn}
        onToggle={onTag}
        trailing={(name) => {
          const count = enabledRuleCount(rulesOf, [name]);
          return (
            count > 0 && (
              <span
                className="ms-auto inline-flex items-center gap-0.5 text-muted-foreground"
                title={t`Starts an automation`}
                data-testid={`message-tag-automation-${name}`}
              >
                <ZapCount count={count} className="text-[11px]" />
              </span>
            )
          );
        }}
      />
      {!tags.length && !message.outbound && ['skipped', 'failed'].includes(processing?.classification ?? 'skipped') && (
        <p role="status" className="mt-2 text-xs text-muted-foreground" data-testid="message-unclassified">
          {processing?.classification === 'failed'
            ? processing.classification_error || t`Classification failed. You can still assign tags.`
            : processing
              ? t`The classifier was off when this arrived.`
              : t`This message was not classified.`}{' '}
          <button
            type="button"
            className="underline"
            disabled={asking}
            data-testid="message-classify-now"
            onClick={() => void classifyNow()}
          >
            <Trans>Classify now</Trans>
          </button>
        </p>
      )}
      <div className="mt-2 flex items-center gap-2 border-t border-border pt-2">
        <span className="flex-1" />
        <button
          type="button"
          className="text-xs underline"
          data-testid="message-tags-manage"
          onClick={() => navigation.openDock(manageTags())}
        >
          <Trans>Edit tags…</Trans>
        </button>
        <button
          type="button"
          className="rounded px-2 py-1 text-xs hover:bg-muted"
          data-testid="message-tags-close"
          onClick={onDone}
        >
          <Trans>Done</Trans>
        </button>
      </div>
    </>
  );
}

/** A message bubble's tags: up to three chips (each opens its tag), the quick menu, the automation queue. */
function MessageTagStrip({ message }: { message: FlowMessage }) {
  const { t } = useLingui();
  const { navigation, isOpen, setOpen } = useMessagePanel(message.id);
  const { error, change } = useTagChange(message);
  const [rerunError, setRerunError] = useState<string | null>(null);
  const context = messageTagContext(message);
  const tags = message.tags ?? [];
  const queue = message.message_processing?.queue ?? [];
  const TriggerIcon = iconForEntity('trigger');
  // ⚡ shows only when it asks for something: an automation failed (yellow) or is still to run (counted).
  const failed = queue.find((entry) => FAILED.includes(entry.status));
  const pending = queue.filter((entry) => PENDING.includes(entry.status)).length;
  return (
    <span data-testid="message-tags" className="flex min-w-0 items-center gap-1 self-center">
      <span className="flex min-w-0 items-center gap-1 overflow-hidden">
        {tags.slice(0, 3).map((name) => (
          <AssignedTag key={name} message={message} name={name} onRemove={() => void change(name, true)} />
        ))}
      </span>
      <QuickMenu message={message}>
        <button
          type="button"
          data-testid="message-tags-menu"
          aria-label={t`Edit message tags`}
          className="shrink-0 rounded px-1 text-xs text-muted-foreground hover:bg-muted"
        >
          {tags.length > 3 ? (
            `+${tags.length - 3}`
          ) : tags.length ? (
            <TagIcon className="size-3" />
          ) : (
            <TagOffIcon className="size-3" />
          )}
        </button>
      </QuickMenu>
      {(failed || pending > 0 || isOpen('queue')) && (
        <Popover open={isOpen('queue')} onOpenChange={(open) => setOpen('queue', open)}>
          <PopoverTrigger asChild>
            <button
              type="button"
              data-testid="message-automation-queue"
              data-failed={failed ? '' : undefined}
              aria-label={t`Message automation queue`}
              title={failed ? t`${failed.automation_name} failed` : pending ? t`${pending} waiting` : undefined}
              className={cn(
                'inline-flex shrink-0 items-center gap-0.5 text-xs text-muted-foreground',
                failed && [badgeVariants({ variant: 'warning' }), 'rounded-full px-1.5 py-0 font-medium'],
              )}
            >
              <TriggerIcon className="size-3" />
              {pending > 0 && pending}
            </button>
          </PopoverTrigger>
          <PopoverContent align="end" className="w-96" data-testid="message-automation-queue-panel">
            <h3 className="mb-2 text-sm font-medium">
              <Trans>Automations</Trans>
            </h3>
            <button
              type="button"
              aria-label={t`Close automations`}
              data-testid="message-queue-close"
              className="absolute end-3 top-3 text-muted-foreground"
              onClick={() => setOpen('queue', false)}
            >
              <X className="size-3" />
            </button>
            <ol className="space-y-2">
              {queue.map((entry) => (
                <li
                  key={entry.id}
                  data-testid={`queue-entry-${entry.trigger_id}`}
                  data-status={entry.status}
                  className={cn(
                    'rounded border p-2 text-xs',
                    FAILED.includes(entry.status) ? 'border-yellow-500/60 bg-yellow-500/15' : 'border-border',
                  )}
                >
                  <EntityChip
                    entity={{ type: 'trigger', id: entry.trigger_id, name: entry.automation_name }}
                    size="inline"
                    onClick={() =>
                      navigation.openDock(DockPointer.forAutomations({ trigger: entry.trigger_id, ...context }))
                    }
                  />
                  <span className="float-end text-muted-foreground">{entry.status}</span>
                  {entry.tag && <div className="mt-1 text-muted-foreground">{entry.tag}</div>}
                  {entry.error && (
                    <p role="status" className="mt-1">
                      {entry.error}
                    </p>
                  )}
                  {entry.tag && FAILED.includes(entry.status) && (
                    <button
                      type="button"
                      className="me-3 mt-1 underline"
                      data-testid={`queue-rerun-${entry.id}`}
                      onClick={() =>
                        void message
                          .rerunAutomation(entry.id)
                          .then(() => setRerunError(null))
                          .catch((e) => setRerunError(errorMessage(e, t`Could not run it again`)))
                      }
                    >
                      <Trans>Run again</Trans>
                    </button>
                  )}
                  {hasRun(entry) && (
                    <button
                      type="button"
                      className="mt-1 underline"
                      data-testid={`queue-history-${entry.id}`}
                      onClick={() =>
                        navigation.openDock(DockPointer.forAutomations({ place: 'runs', run: entry.run_id, ...context }))
                      }
                    >
                      <Trans>Run history</Trans>
                    </button>
                  )}
                </li>
              ))}
            </ol>
          </PopoverContent>
        </Popover>
      )}
      {(error || rerunError) && (
        <span role="alert" className="text-xs text-destructive">
          {error || rerunError}
        </span>
      )}
    </span>
  );
}

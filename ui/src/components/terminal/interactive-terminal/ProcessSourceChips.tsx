import {
  forwardRef,
  useCallback,
  useState,
  useSyncExternalStore,
  type ComponentPropsWithoutRef,
  type ReactNode,
} from 'react';
import { ArrowRight, Forward, GitFork, Reply, type LucideIcon } from 'lucide-react';
import { msg } from '@lingui/core/macro';
import type { MessageDescriptor } from '@lingui/core';
import { useLingui } from '@lingui/react/macro';
import { dataManager, SessionRelation, type AgenticProcess, type AutomationSummary, type TypeId } from '@sdk';
import { sessionStatusLabel } from '@sdk/process/status-labels';
import { useEntity } from '@src/hooks/entity-hooks';
import { AutomationQuickCard } from '@src/components/automations/AutomationQuickCard';
import { useAutomationWords } from '@src/components/automations/automation-words';
import { ContextEntityChip, chipStyleFor, iconForEntity } from '@src/components/conversation/EntityChip';
import { DirectionMarker, MessageDirectionMarker, type MarkerTone } from '@src/components/conversation/DirectionMarker';
import { messageDirection } from '@src/components/conversation/message-direction';
import { useLocalUser } from '@src/components/conversation/useLocalUser';
import { statusLabel } from '@src/components/task-bar/constants';
import { resolveProcessDisplayName } from '@src/components/terminal/process-display-name';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { cn } from '@src/lib/utils';
import { formatMoment } from '@src/utils/format-time-ago';
import { buildDockPointer } from '@src/navigation/entity-pointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

/** What a session's header shows of its shared context, one chip per kind. */
const SHOWN = new Set(['conversation', 'flow_message', 'task', 'agentic_process', 'trigger']);

/**
 * What a session is linked to, from its shared context — one chip per kind, each opening its list:
 * messages (the conversations it answers and the messages it was started from or sent), tasks,
 * related sessions (forks, forwards) and the callbacks it set (`flow process schedule`).
 */
export function ProcessSourceChips({ process }: { process: AgenticProcess }) {
  const { t } = useLingui();
  // Own subscription: re-render when the session's links change, not on every toolbar tick.
  const key = useSyncExternalStore(
    useCallback((cb) => dataManager.subscribe(process.typeId, cb, false), [process]),
    () =>
      (process.sharedContextEntities ?? [])
        .filter((tid) => SHOWN.has(tid.type))
        .map(String)
        .join(','),
  );
  if (!key) return null;
  const of = (type: string) => process.contextOfType(type, 'shared');
  const conversations = of('conversation');
  // Newest first: the context list is append-ordered.
  const messages = of('flow_message').reverse();
  const tasks = of('task');
  const sessions = of('agentic_process').filter((tid) => String(tid.id) !== String(process.id));
  const triggers = of('trigger');
  return (
    <span className="inline-flex min-w-0 items-center gap-1" data-testid="process-source-chips">
      {(conversations.length > 0 || messages.length > 0) && (
        <ListChip
          type="flow_message"
          tone="conversation"
          slug="messages"
          label={messages.length === 1 ? t`1 message` : t`${messages.length} messages`}
          count={messages.length}
          className="w-[26rem]"
        >
          <MessagesList conversations={conversations} messages={messages} />
        </ListChip>
      )}
      {tasks.length === 1 && <TaskChip tid={tasks[0]} />}
      {tasks.length > 1 && (
        <ListChip type="task" slug="tasks" label={t`${tasks.length} tasks`} count={tasks.length} className="w-80">
          {tasks.map((tid) => (
            <TaskRow key={String(tid)} tid={tid} />
          ))}
        </ListChip>
      )}
      {sessions.length > 0 && (
        <ListChip
          type="agentic_process"
          slug="sessions"
          label={sessions.length === 1 ? t`1 related session` : t`${sessions.length} related sessions`}
          count={sessions.length}
          className="w-80"
        >
          {sessions.map((tid) => (
            <SessionRow
              key={String(tid)}
              tid={tid}
              relation={process.getContextEntryData(tid)?.relation as SessionRelation | undefined}
            />
          ))}
        </ListChip>
      )}
      {triggers.length === 1 && <AutomationChip key={String(triggers[0])} tid={triggers[0]} />}
      {triggers.length > 1 && (
        <ListChip
          type="trigger"
          slug="triggers"
          label={t`${triggers.length} callbacks`}
          count={triggers.length}
          className="w-80"
        >
          {triggers.map((tid) => (
            <CallbackRow key={String(tid)} tid={tid} />
          ))}
        </ListChip>
      )}
    </span>
  );
}

/** Opens what a list row or a chip stands for: the entity's own page, by URL. */
function useOpenLink() {
  const { navigation } = useDockNavigation();
  return (tid: TypeId, row?: object | null) => {
    const pointer = buildDockPointer({ ...row, type: tid.type, id: String(tid.id) }, undefined);
    if (pointer) navigation.openDock(pointer);
  };
}

/** A row of a chip's list — shared with every list that reads the same (the Calendar's automations of a day). */
export const ROW = 'flex w-full cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-xs focus:bg-muted';
export const ROW_NAME = 'min-w-0 flex-1 truncate text-start font-medium text-foreground';
export const ROW_END = 'shrink-0 text-[10px] tabular-nums text-muted-foreground';

/** The conversations a session answers, each followed by the session's messages in it. A message whose
 *  conversation the session does not hold comes first, under no title. */
function MessagesList({ conversations, messages }: { conversations: TypeId[]; messages: TypeId[] }) {
  const held = conversations.map((tid) => String(tid.id));
  return (
    <>
      {messages.map((tid) => (
        <MessageRow key={String(tid)} tid={tid} outside={held} />
      ))}
      {conversations.map((conversation) => (
        <div key={String(conversation)} className="flex flex-col gap-0.5">
          <ConversationRow tid={conversation} />
          {messages.map((tid) => (
            <MessageRow key={String(tid)} tid={tid} conversationId={String(conversation.id)} />
          ))}
        </div>
      ))}
    </>
  );
}

function ConversationRow({ tid }: { tid: TypeId }) {
  const { t } = useLingui();
  const open = useOpenLink();
  const { data } = useEntity(tid);
  const Icon = iconForEntity(tid.type);
  return (
    <DropdownMenuItem
      title={t`Open conversation`}
      onSelect={() => open(tid, data)}
      data-testid={`process-source-conversation-${tid.id}`}
      className={cn(ROW, 'border-b border-border')}
    >
      <Icon className="h-3 w-3 shrink-0 text-emerald-700 dark:text-emerald-300" />
      <span className={ROW_NAME}>{(data as { displayName?: string } | undefined)?.displayName ?? ''}</span>
      <ArrowRight className="h-3 w-3 shrink-0 text-muted-foreground" />
    </DropdownMenuItem>
  );
}

interface MessageRowData {
  conversation_id?: string | null;
  sender_id?: string | null;
  sender_name?: string | null;
  text?: string;
  created_date?: string | null;
}

/** One message of `conversationId` — or, with `outside`, one that belongs to none of those conversations. */
function MessageRow({ tid, conversationId, outside }: { tid: TypeId; conversationId?: string; outside?: string[] }) {
  const { t } = useLingui();
  const open = useOpenLink();
  const { localUser } = useLocalUser();
  const { data } = useEntity(tid);
  const message = data as MessageRowData | undefined;
  const mine = String(message?.conversation_id ?? '');
  if (!message || (outside ? outside.includes(mine) : mine !== conversationId)) return null;
  const direction = messageDirection(message, localUser?.id);
  return (
    <DropdownMenuItem onSelect={() => open(tid, data)} data-testid={`process-source-message-${tid.id}`} className={ROW}>
      <MessageDirectionMarker direction={direction} />
      <span className="max-w-[8rem] shrink-0 truncate font-medium text-foreground">
        {direction === 'sent' ? t`You` : (message.sender_name ?? '')}
      </span>
      <span className="min-w-0 flex-1 truncate text-start text-muted-foreground">{message.text ?? ''}</span>
      <span className={ROW_END}>{formatMoment(message.created_date) ?? ''}</span>
    </DropdownMenuItem>
  );
}

/** A task by its whole title: its display name keeps only the title's first words. */
function taskName(data: unknown): string {
  const task = data as { title?: string | null; displayName?: string } | undefined;
  return task?.title?.trim() || task?.displayName || '';
}

/** The one task of a session: its icon, and a click opens it. */
function TaskChip({ tid }: { tid: TypeId }) {
  const { t } = useLingui();
  const open = useOpenLink();
  const { data } = useEntity(tid);
  const name = taskName(data);
  return (
    <CountPill
      entityType={tid.type}
      label={t`Open task: ${name}`}
      count={false}
      onClick={() => open(tid, data)}
      data-testid="process-source-task"
      countTestId="process-source-task-count"
    />
  );
}

function TaskRow({ tid }: { tid: TypeId }) {
  const open = useOpenLink();
  const { data } = useEntity(tid);
  const task = data as { status?: string } | undefined;
  const Icon = iconForEntity(tid.type);
  return (
    <DropdownMenuItem onSelect={() => open(tid, data)} data-testid={`process-source-task-${tid.id}`} className={ROW}>
      <Icon className="h-3 w-3 shrink-0 text-muted-foreground" />
      <span className={ROW_NAME}>{taskName(data)}</span>
      <span className={ROW_END}>{task ? statusLabel(task.status) : ''}</span>
    </DropdownMenuItem>
  );
}

/** What a session held in this one's context is to it, as its row's marker. */
const RELATION_MARK: Record<
  SessionRelation,
  { icon: LucideIcon; tone: MarkerTone; label: MessageDescriptor; flip?: boolean }
> = {
  [SessionRelation.Fork]: { icon: GitFork, tone: 'out', label: msg`Fork` },
  [SessionRelation.ForkedFrom]: { icon: GitFork, tone: 'in', label: msg`Forked from`, flip: true },
  [SessionRelation.Forwarded]: { icon: Forward, tone: 'out', label: msg`Forwarded` },
  [SessionRelation.ForwardedFrom]: { icon: Reply, tone: 'in', label: msg`Forwarded from` },
};

/** An entry made before relations were saved is a session this one reviews. */
function SessionRow({ tid, relation }: { tid: TypeId; relation?: SessionRelation }) {
  const { t } = useLingui();
  const open = useOpenLink();
  const { data } = useEntity<AgenticProcess>(tid, { watch: true });
  const mark = (relation && RELATION_MARK[relation]) ?? RELATION_MARK[SessionRelation.ForwardedFrom];
  return (
    <DropdownMenuItem onSelect={() => open(tid, data)} data-testid={`process-source-session-${tid.id}`} className={ROW}>
      <DirectionMarker
        icon={mark.icon}
        tone={mark.tone}
        label={t(mark.label)}
        iconClassName={mark.flip ? 'rotate-180' : undefined}
      />
      <span className={ROW_NAME}>{data ? resolveProcessDisplayName(data) : ''}</span>
      <span className={ROW_END}>{data ? sessionStatusLabel(data.status, data) : ''}</span>
    </DropdownMenuItem>
  );
}

function SourceChip({ tid }: { tid: TypeId }) {
  return (
    // Opaque and on top: the expanded label covers the centered session title instead of mixing with it.
    <span data-testid={`process-source-${tid.type}`} className="relative z-10 rounded-full bg-background">
      <ContextEntityChip typeId={tid} collapsed />
    </span>
  );
}

interface CountPillProps extends ComponentPropsWithoutRef<'button'> {
  entityType: string;
  /** The entity type whose colours it wears, when not its icon's. */
  tone?: string;
  label?: string;
  /** Nothing to count yet: the icon alone. */
  count: string | number | false;
  countTestId: string;
}

/** A type's icon and a count, as one button — the trigger of a menu or a card, which hands it its ref and props. */
const CountPill = forwardRef<HTMLButtonElement, CountPillProps>(function CountPill(
  { entityType, tone, label, count, countTestId, className, ...props },
  ref,
) {
  const Icon = iconForEntity(entityType);
  return (
    <button
      ref={ref}
      type="button"
      title={label}
      aria-label={label}
      {...props}
      className={cn(
        'inline-flex h-6 items-center gap-1 rounded-full px-1.5 text-[11px] font-medium transition-colors',
        chipStyleFor(tone ?? entityType),
        className,
      )}
    >
      <Icon className="h-3 w-3 shrink-0" />
      {count !== false && (
        <span
          data-testid={countTestId}
          className="min-w-4 rounded-full bg-foreground/10 px-1 text-center text-[10px] tabular-nums leading-4"
        >
          {count}
        </span>
      )}
    </button>
  );
});

interface CallbackRule {
  name?: string;
  counter?: number;
  max_runs?: number | null;
  ended_reason?: AutomationSummary['ended_reason'];
}

/** A callback's standing in a few characters: how it ended ("Cancelled · 2/4"), else its runs ("3/48"), else nothing. */
function useCallbackStanding(rule: CallbackRule | undefined): { ended: string; text: string } {
  const ended = useAutomationWords().ended(rule?.ended_reason);
  const ran = rule?.counter ?? 0;
  const runs = ran > 0 ? (rule?.max_runs ? `${ran}/${rule.max_runs}` : `${ran}`) : '';
  return { ended, text: [ended, runs].filter(Boolean).join(' · ') };
}

/** One of a session's several callbacks: its name, and how it stands — an ended one dimmed. */
function CallbackRow({ tid }: { tid: TypeId }) {
  const open = useOpenLink();
  const { data, notFound } = useEntity(tid, { watch: true });
  const rule = data as CallbackRule | undefined;
  const { ended, text } = useCallbackStanding(rule);
  if (notFound) return <ContextEntityChip typeId={tid} />;
  const Icon = iconForEntity(tid.type);
  return (
    <DropdownMenuItem
      onSelect={() => open(tid, data)}
      data-testid={`process-source-trigger-${tid.id}`}
      data-ended={ended ? 'true' : undefined}
      className={ROW}
    >
      <Icon className="h-3 w-3 shrink-0 text-muted-foreground" />
      <span className={cn(ROW_NAME, ended && 'font-normal text-muted-foreground line-through')}>
        {rule?.name ?? ''}
      </span>
      <span className={ROW_END}>{text}</span>
    </DropdownMenuItem>
  );
}

/** The one callback this session set: its icon and how many times it ran, out of its limit ("3/48", once it
 *  ran), or how it ended ("Cancelled · 2/4", dimmed) — one button that opens its quick card. */
function AutomationChip({ tid }: { tid: TypeId }) {
  const [open, setOpen] = useState(false);
  const { data, notFound } = useEntity(tid, { watch: true });
  const rule = data as CallbackRule | undefined;
  const { ended, text } = useCallbackStanding(rule);
  // No row on this machine: the greyed "unavailable" chip, nothing to open.
  if (notFound) return <SourceChip tid={tid} />;
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <CountPill
          entityType={tid.type}
          label={rule?.name}
          count={text || false}
          data-testid="process-source-trigger"
          data-ended={ended ? 'true' : undefined}
          countTestId="process-source-trigger-runs"
          className={cn('data-[state=open]:bg-muted data-[state=open]:text-foreground', ended && 'opacity-60')}
        />
      </PopoverTrigger>
      <PopoverContent align="end" className="w-80 p-0">
        <AutomationQuickCard triggerId={String(tid.id)} onClose={() => setOpen(false)} />
      </PopoverContent>
    </Popover>
  );
}

/** One chip for a kind of link: the kind's icon and a count; a click lists them, each row opening its own. */
function ListChip({
  type,
  tone,
  slug,
  label,
  count,
  className,
  children,
}: {
  type: string;
  tone?: string;
  slug: string;
  label: string;
  count: number;
  className?: string;
  children: ReactNode;
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <CountPill
          entityType={type}
          tone={tone}
          label={label}
          count={count > 0 && count}
          data-testid={`process-source-${slug}`}
          countTestId={`process-source-${slug}-count`}
        />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className={cn('flex flex-col items-stretch gap-0.5 p-1.5', className)}>
        {children}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

import { forwardRef, useCallback, useState, useSyncExternalStore, type ComponentPropsWithoutRef } from 'react';
import { dataManager, type AgenticProcess, type TypeId } from '@sdk';
import { useEntity } from '@src/hooks/entity-hooks';
import { AutomationQuickCard } from '@src/components/automations/AutomationQuickCard';
import { ContextEntityChip, chipStyleFor, iconForEntity } from '@src/components/conversation/EntityChip';
import { DropdownMenu, DropdownMenuContent, DropdownMenuTrigger } from '@src/components/ui/dropdown-menu';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { cn } from '@src/lib/utils';

const isSource = (type: string) => type === 'conversation' || type === 'flow_message';
/** The callbacks this session set for later (`flow process schedule`) that still run — linked both ways
 *  in shared context; an ended one leaves this list (and keeps the session on its own page). */
const isCallback = (type: string) => type === 'trigger';
const COUNTED = {
  flow_message: { label: 'messages', slug: 'messages' },
  trigger: { label: 'callbacks', slug: 'triggers' },
};

/** The conversation and/or messages a session was started from or sent — one chip each; several messages
 *  fold into one chip with a count that opens their list. */
export function ProcessSourceChips({ process }: { process: AgenticProcess }) {
  // Own subscription: re-render when the session's attached sources change, not on every toolbar tick.
  const key = useSyncExternalStore(
    useCallback((cb) => dataManager.subscribe(process.typeId, cb, false), [process]),
    () =>
      (process.sharedContextEntities ?? [])
        .filter((tid) => isSource(tid.type) || isCallback(tid.type))
        .map(String)
        .join(','),
  );
  if (!key) return null;
  const context = process.sharedContextEntities ?? [];
  const triggers = context.filter((tid) => isCallback(tid.type));
  const conversations = context.filter((tid) => tid.type === 'conversation');
  // Newest first: the context list is append-ordered.
  const messages = context.filter((tid) => tid.type === 'flow_message').reverse();
  return (
    <span className="inline-flex min-w-0 items-center gap-1" data-testid="process-source-chips">
      {conversations.map((tid) => (
        <SourceChip key={String(tid)} tid={tid} />
      ))}
      {messages.length === 1 && <SourceChip tid={messages[0]} />}
      {messages.length > 1 && <CountChip type="flow_message" items={messages} />}
      {triggers.length === 1 && <AutomationChip key={String(triggers[0])} tid={triggers[0]} />}
      {triggers.length > 1 && <CountChip type="trigger" items={triggers} />}
    </span>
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
  label?: string;
  /** Nothing to count yet: the icon alone. */
  count: string | number | false;
  countTestId: string;
}

/** A type's icon and a count, as one button — the trigger of a menu or a card, which hands it its ref and props. */
const CountPill = forwardRef<HTMLButtonElement, CountPillProps>(function CountPill(
  { entityType, label, count, countTestId, className, ...props },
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
        chipStyleFor(entityType),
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

/** The one callback this session set: its icon and how many times it ran, out of its limit ("3/48", once it
 *  ran) — one button that opens its quick card. */
function AutomationChip({ tid }: { tid: TypeId }) {
  const [open, setOpen] = useState(false);
  const { data, notFound } = useEntity(tid, { watch: true });
  // No row on this machine: the greyed "unavailable" chip, nothing to open.
  if (notFound) return <SourceChip tid={tid} />;
  const rule = data as { name?: string; counter?: number; max_runs?: number | null } | undefined;
  const runs = rule?.counter ?? 0;
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <CountPill
          entityType={tid.type}
          label={rule?.name}
          count={runs > 0 && (rule?.max_runs ? `${runs}/${rule.max_runs}` : runs)}
          data-testid="process-source-trigger"
          countTestId="process-source-trigger-runs"
          className="data-[state=open]:bg-muted data-[state=open]:text-foreground"
        />
      </PopoverTrigger>
      <PopoverContent align="end" className="w-80 p-0">
        <AutomationQuickCard triggerId={String(tid.id)} onClose={() => setOpen(false)} />
      </PopoverContent>
    </Popover>
  );
}

/** One chip for several items of one type (messages, callbacks): the type's icon and a count; click lists
 *  them, each opening its own. */
function CountChip({ type, items }: { type: keyof typeof COUNTED; items: TypeId[] }) {
  const { label, slug } = COUNTED[type];
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <CountPill
          entityType={type}
          label={`${items.length} ${label}`}
          count={items.length}
          data-testid={`process-source-${slug}`}
          countTestId={`process-source-${slug}-count`}
        />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="flex max-w-[24rem] flex-col items-stretch gap-1 p-1.5">
        {items.map((tid) => (
          <ContextEntityChip key={String(tid)} typeId={tid} />
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

import type { ReactNode } from 'react';
import { useLingui } from '@lingui/react/macro';
import { Check, Ellipsis, ExternalLink, Loader2 } from 'lucide-react';
import type { AccessAct, AccessLook, AccessTone } from './access-look';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
import { cn } from '@src/lib/utils';

const DOT: Record<Exclude<AccessTone, 'busy'>, string> = {
  ok: 'bg-emerald-500',
  rest: 'bg-muted-foreground/50',
  ask: 'bg-amber-500',
  bad: 'bg-red-500',
  none: 'border border-dashed border-muted-foreground',
};

/** A state: its dot and its word. */
export function AccessWord({ tone, word, tip }: { tone: AccessTone; word: string; tip?: string }) {
  return (
    <span className="flex shrink-0 items-center gap-1.5" title={tip} data-tone={tone} role="status">
      {tone === 'busy' ? (
        <Loader2 className="h-3 w-3 shrink-0 animate-spin text-muted-foreground" aria-hidden />
      ) : (
        <span className={cn('h-2 w-2 shrink-0 rounded-full', DOT[tone])} aria-hidden />
      )}
      <span className={cn('whitespace-nowrap', tone === 'ask' && 'text-amber-600 dark:text-amber-400')}>{word}</span>
    </span>
  );
}

export interface AccessButton {
  label: string;
  main: boolean;
  run: () => void;
  disabled?: boolean;
  testId: string;
}

/** The button `look` asks for, when this row can `run` it. */
export function buttonOf(
  look: AccessLook,
  run: Partial<Record<AccessAct, () => void>>,
  testId: string,
): AccessButton | undefined {
  const does = look.button && run[look.button.act];
  return look.button && does
    ? { label: look.button.label, main: look.button.main, run: does, testId: `${testId}-${look.button.act}` }
    : undefined;
}

/** The second click of a double click is not one more press: Cancel takes the place of the button just pressed. */
export function AccessAction({ button, lg }: { button: AccessButton; lg?: boolean }) {
  return (
    <button
      type="button"
      disabled={button.disabled}
      onClick={(e) => e.detail < 2 && button.run()}
      data-testid={button.testId}
      className={cn(
        'shrink-0 rounded px-2 py-0.5 disabled:opacity-50',
        lg ? 'text-xs' : 'text-[11px]',
        button.main ? 'bg-primary text-primary-foreground' : 'border bg-background hover:bg-accent',
      )}
    >
      {button.label}
    </button>
  );
}

/**
 * A vault or a cloud account, the same on every screen: its mark, its name and place | its state | at most one
 * button | everything else behind ⋯ | the check of the one in use.
 */
export function AccessRow({
  testId,
  icon,
  name,
  place,
  placeTip,
  look,
  button,
  menu,
  check,
  lg,
}: {
  testId: string;
  icon: ReactNode;
  name: string;
  place?: string;
  placeTip?: string;
  look: AccessLook;
  button?: AccessButton;
  /** What ⋯ holds. */
  menu?: ReactNode;
  /** The row is one of a list with one in use; `pick` puts this one in use. Absent: no room is kept for a check. */
  check?: { on: boolean; pick?: () => void };
  /** The larger row, where it stands by itself on a page. */
  lg?: boolean;
}) {
  const { t } = useLingui();
  const bad = look.tone === 'bad';
  const what = (
    <>
      {icon}
      {/* `dir="auto"`: a name cut short on a right-to-left screen keeps its beginning. */}
      <span className="min-w-0 shrink truncate font-semibold" title={name} dir="auto">
        {name}
      </span>
      {/* The place gives way before the name loses a letter. */}
      {place && (
        <span
          className="flex min-w-0 shrink-[99999] overflow-hidden whitespace-pre text-muted-foreground"
          title={placeTip ?? place}
        >
          {'· '}
          <span className="min-w-0 truncate" dir="auto">
            {place}
          </span>
        </span>
      )}
    </>
  );
  // On a narrow page the state and its button move under the name: `min-w` is what the name keeps.
  const whatClass = cn(
    'flex flex-1 items-center gap-1.5 whitespace-nowrap text-start',
    check ? 'min-w-32' : 'min-w-44',
  );
  return (
    <div
      data-testid={testId}
      data-state={look.state}
      data-in-use={check?.on || undefined}
      className={cn(
        'relative',
        bad && 'bg-red-500/10 before:absolute before:inset-y-0 before:start-0 before:w-0.5 before:bg-red-500',
      )}
    >
      <div className={cn('flex flex-wrap items-center gap-x-2 gap-y-1 px-3', lg ? 'py-2 text-sm' : 'py-1.5 text-xs')}>
        {check?.pick ? (
          <button
            type="button"
            className={whatClass}
            aria-pressed={check.on}
            onClick={check.pick}
            data-testid={`${testId}-pick`}
          >
            {what}
          </button>
        ) : (
          <div className={whatClass}>{what}</div>
        )}
        <div className="ms-auto flex items-center gap-2">
          <AccessWord tone={look.tone} word={look.word} tip={look.tip} />
          {button && <AccessAction button={button} lg={lg} />}
          {menu && (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <button
                  type="button"
                  aria-label={t`More for ${name}`}
                  className="shrink-0 rounded p-0.5 text-muted-foreground hover:bg-accent hover:text-foreground data-[state=open]:bg-accent data-[state=open]:text-foreground"
                  data-testid={`${testId}-more`}
                >
                  <Ellipsis className="h-3.5 w-3.5" />
                </button>
              </DropdownMenuTrigger>
              <DropdownMenuContent side="top" align="end" className="w-[262px]" data-testid={`${testId}-menu`}>
                {menu}
              </DropdownMenuContent>
            </DropdownMenu>
          )}
          {check && (
            <span className="flex h-3.5 w-3.5 shrink-0">
              {check.on && <Check className="h-3.5 w-3.5 text-primary" aria-label={t`In use on this computer`} />}
            </span>
          )}
        </div>
      </div>
      {look.why && (
        <div className="px-3 pb-1.5 ps-8 text-[11px] text-muted-foreground" data-testid={`${testId}-why`}>
          {look.why}
        </div>
      )}
    </div>
  );
}

/** A ⋯ entry that opens a page of the manager. */
export function MenuLink({ children, onSelect, testId }: { children: ReactNode; onSelect: () => void; testId: string }) {
  return (
    <DropdownMenuItem onSelect={onSelect} data-testid={testId}>
      {children}
      <ExternalLink className="ms-auto !size-3.5 text-muted-foreground" />
    </DropdownMenuItem>
  );
}

export interface MenuChoice {
  value: string;
  label: string;
}

/** A ⋯ entry with a list to pick from, the current one checked; `choices` null while they are looked up. */
export function MenuPick({
  label,
  value,
  current,
  choices,
  note,
  blocked,
  onOpen,
  onPick,
  children,
  testId,
}: {
  label: ReactNode;
  /** Said beside the label: what is picked now. */
  value?: string;
  current: string;
  choices: MenuChoice[] | null;
  /** Said in place of the list, or under it. */
  note?: string;
  /** Why it cannot be used now, on hover. */
  blocked?: string;
  onOpen?: () => void;
  onPick: (value: string) => void;
  /** After the list. */
  children?: ReactNode;
  testId: string;
}) {
  return (
    <DropdownMenuSub onOpenChange={(open) => open && onOpen?.()}>
      <DropdownMenuSubTrigger
        disabled={!!blocked}
        title={blocked}
        className={cn(
          'data-[disabled]:opacity-50 [&>svg]:!size-3.5 [&>svg]:text-muted-foreground',
          value && '[&>svg]:!ms-0',
        )}
        data-testid={testId}
      >
        <span className="shrink-0">{label}</span>
        {value && (
          <span className="ms-auto min-w-0 truncate ps-6 text-xs text-muted-foreground" title={value}>
            {value}
          </span>
        )}
      </DropdownMenuSubTrigger>
      <DropdownMenuSubContent className="max-h-72 w-[190px] overflow-y-auto" data-testid={`${testId}-list`}>
        {choices === null && <Loader2 className="m-2 h-3.5 w-3.5 animate-spin text-muted-foreground" />}
        {choices?.map((one) => (
          <DropdownMenuItem
            key={one.value}
            role="menuitemradio"
            aria-checked={one.value === current}
            onSelect={() => one.value !== current && onPick(one.value)}
            data-testid={`${testId}-${one.value || 'default'}`}
          >
            <span className="flex h-3.5 w-3.5 shrink-0">
              {one.value === current && <Check className="h-3.5 w-3.5 text-primary" />}
            </span>
            <span className="min-w-0 truncate" title={one.label}>
              {one.label}
            </span>
          </DropdownMenuItem>
        ))}
        {note && <div className="px-2 py-1.5 text-xs text-muted-foreground">{note}</div>}
        {children}
      </DropdownMenuSubContent>
    </DropdownMenuSub>
  );
}

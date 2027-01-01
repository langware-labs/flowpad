import { cn } from '@src/lib/utils';
import { CHIP_LAYOUT } from './EntityChip';

export type StatusSwitchOption<T extends string> = { value: T; label: string; title?: string; disabled?: boolean };

/** A status as one row of pill buttons, the current one lit: a task's status and a help desk ticket's both wear it. */
export function StatusSwitchBar<T extends string>({
  options,
  value,
  litClassName,
  onPick,
  ariaLabel,
  testId,
}: {
  options: StatusSwitchOption<T>[];
  value: T;
  litClassName: string;
  /** Called for every click, the lit option's too: the caller decides whether that is a change. */
  onPick: (value: T) => void;
  ariaLabel: string;
  testId: string;
}) {
  return (
    <div
      className="inline-flex items-center gap-0.5 rounded-full border bg-muted/30 p-0.5"
      role="group"
      aria-label={ariaLabel}
      data-testid={testId}
      data-state-value={value}
    >
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          aria-pressed={o.value === value}
          disabled={o.disabled}
          title={o.title}
          onClick={() => onPick(o.value)}
          className={cn(
            CHIP_LAYOUT,
            'whitespace-nowrap disabled:cursor-not-allowed disabled:opacity-50',
            o.value === value ? litClassName : 'text-muted-foreground hover:text-foreground',
          )}
          data-testid={`${testId.replace(/-switch$/, '')}-${o.value}`}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

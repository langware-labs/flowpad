import { type ButtonHTMLAttributes, forwardRef, type ReactNode, type SyntheticEvent, useState } from 'react';
import { CircleAlert } from 'lucide-react';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { cn } from '@src/lib/utils';
import { detailsShown, useDetailsShown } from '@src/notifications/error-details-store';
import type { AppError, Shown } from './app-error';
import { ErrorCard } from './ErrorCard';

/** The words stay the text's own colour: red text on black does not read. */
const LOOK = {
  red: ['border-red-500/60 bg-red-500/10 text-foreground hover:bg-red-500/15', 'text-red-500'],
  yellow: ['border-yellow-500/60 bg-yellow-500/10 text-foreground hover:bg-yellow-500/15', 'text-yellow-500'],
  dismissed: ['border-border bg-muted/40 text-muted-foreground hover:bg-muted', 'text-muted-foreground'],
} as const;
const lookOf = (error: AppError) => LOOK[error.dismissed ? 'dismissed' : error.tone];

/** The mark of an error in a line. */
export function ErrorIcon({ error, className }: { error: AppError; className?: string }) {
  return <CircleAlert className={cn('shrink-0', lookOf(error)[1], className)} aria-hidden />;
}

/** THE chip: what is wrong here, in a word or two (its `children`). */
export const ErrorMark = forwardRef<
  HTMLButtonElement,
  { error: AppError; icon?: ReactNode } & ButtonHTMLAttributes<HTMLButtonElement>
>(function ErrorMark({ error, icon, className, children, ...rest }, ref) {
  return (
    <button
      ref={ref}
      type="button"
      data-testid="error-chip"
      data-error={error.key}
      data-tone={error.dismissed ? 'dismissed' : error.tone}
      className={cn(
        'inline-flex h-6 w-fit shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md border px-2 text-xs font-medium',
        lookOf(error)[0],
        className,
      )}
      {...rest}
    >
      {icon ?? <ErrorIcon error={error} className="size-3.5" />}
      {children}
    </button>
  );
});

const stop = (e: SyntheticEvent) => e.stopPropagation();

/** The chip with its card, for any place but a list (there the card opens under the line). A row it stands on is not
 *  pressed with it. */
export function ErrorChip({
  shown,
  icon,
  align = 'start',
}: {
  shown: Shown;
  icon?: ReactNode;
  align?: 'start' | 'end';
}) {
  const [open, setOpen] = useState(false);
  const covered = useDetailsShown();
  return (
    <span className="inline-flex shrink-0" onClick={stop} onKeyDown={stop}>
      <Popover open={open} onOpenChange={(next) => (next || !detailsShown()) && setOpen(next)}>
        <PopoverTrigger asChild>
          <ErrorMark error={shown.error} icon={icon}>
            {shown.words}
          </ErrorMark>
        </PopoverTrigger>
        <PopoverContent
          align={align}
          sideOffset={6}
          className={cn(
            'max-w-[calc(100vw-16px)] p-3',
            shown.error.fixes.length > 1 ? 'w-[380px]' : 'w-[340px]',
            covered && 'invisible',
          )}
          onOpenAutoFocus={(e) => e.preventDefault()}
        >
          <ErrorCard error={shown.error} onLeave={() => setOpen(false)} />
        </PopoverContent>
      </Popover>
    </span>
  );
}

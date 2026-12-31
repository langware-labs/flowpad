import { useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { AlertTriangle } from 'lucide-react';
import { ErrorsList } from '@src/components/errors/ErrorsList';
import { useErrors } from '@src/components/errors/ErrorsProvider';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { cn } from '@src/lib/utils';
import { detailsShown, useDetailsShown } from '@src/notifications/error-details-store';

/** The footer's mark: how many errors are open, and the list of them (`docs/errors.md`). Yellow and without a number
 *  when only an update waits; not there when nothing does. */
export function WarningsPopover() {
  const { t } = useLingui();
  const { errors: all, updates } = useErrors();
  const [open, setOpen] = useState(false);
  const covered = useDetailsShown();
  const errors = all.filter((error) => error.listed && !error.dismissed);
  const count = errors.length;
  if (count + updates.length === 0) return null;
  return (
    <Popover open={open} onOpenChange={(next) => (next || !detailsShown()) && setOpen(next)}>
      <PopoverTrigger asChild>
        <button
          className={cn(
            'relative flex h-6 w-6 items-center justify-center rounded-md transition-colors hover:bg-accent',
            count ? 'text-red-500' : 'text-yellow-500',
            open && 'bg-accent',
          )}
          aria-label={count ? t`Errors: ${count}` : t`Updates`}
          title={count ? t`Errors` : t`Updates`}
          data-testid="warnings-popover-trigger"
        >
          <AlertTriangle className="h-4 w-4" />
          {count > 0 && (
            <span className="absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-destructive px-0.5 text-[10px] text-destructive-foreground">
              {count}
            </span>
          )}
        </button>
      </PopoverTrigger>
      <PopoverContent
        side="top"
        align="start"
        sideOffset={6}
        className={cn('flex max-h-[70vh] w-[480px] max-w-[calc(100vw-16px)] flex-col p-0', covered && 'invisible')}
        onOpenAutoFocus={(e) => e.preventDefault()}
      >
        <ErrorsList errors={errors} updates={updates} onLeave={() => setOpen(false)} />
      </PopoverContent>
    </Popover>
  );
}

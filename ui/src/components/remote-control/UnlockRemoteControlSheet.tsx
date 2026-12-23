import { useEffect, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { REMOTE_ACCESS_HOURS } from '@sdk';
import { Button } from '@src/components/ui/button';
import { Sheet, SheetContent, SheetDescription, SheetTitle } from '@src/components/ui/sheet';
import { cn } from '@src/lib/utils';

/** A sheet from the bottom, the way a phone asks. */
export const PHONE_SHEET =
  'mx-auto max-w-md rounded-t-2xl border-t border-border bg-background px-5 pb-8 pt-5 text-foreground';

export interface UnlockRemoteControlSheetProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** The machine's name, as a sentence says it. */
  machine: string;
  /** The hours the machine offers; 1, 3, 10 and 24 when it named none. */
  hoursOptions?: number[] | null;
  /** Unlock pressed, for the chosen hours: the sheet closes and the browser's passkey prompt takes over. */
  onUnlock: (hours: number) => void;
}

/**
 * "Unlock <machine> — for how long?": the hours are picked here, at unlock, then the fingerprint is
 * asked by the browser's own passkey prompt. A sheet from the bottom, the way a phone asks.
 */
export function UnlockRemoteControlSheet({
  open,
  onOpenChange,
  machine,
  hoursOptions,
  onUnlock,
}: UnlockRemoteControlSheetProps) {
  const { t } = useLingui();
  const options = hoursOptions?.length ? hoursOptions : REMOTE_ACCESS_HOURS;
  const [hours, setHours] = useState(options[0]);
  // Each opening starts from the first option: the choice is made at every unlock.
  useEffect(() => {
    if (open) setHours(options[0]);
    // On opening only — `options` is a new array each render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side="bottom"
        className={`${PHONE_SHEET} [&>button.absolute]:hidden`}
        data-testid="unlock-remote-control-sheet"
      >
        <SheetTitle className="text-base font-semibold">
          <Trans>Unlock {machine}</Trans>
        </SheetTitle>
        <SheetDescription className="mt-1 text-sm text-muted-foreground">
          <Trans>For how long?</Trans>
        </SheetDescription>
        <div className="mt-4 flex gap-2" role="radiogroup" aria-label={t`For how long?`}>
          {options.map((option) => (
            <button
              key={option}
              type="button"
              role="radio"
              aria-checked={option === hours}
              onClick={() => setHours(option)}
              className={cn(
                'h-9 flex-1 rounded-md border text-sm tabular-nums',
                option === hours
                  ? 'border-primary bg-primary text-primary-foreground'
                  : 'border-input bg-background text-foreground',
              )}
              data-testid={`unlock-remote-control-hours-${option}`}
            >
              {t`${option} h`}
            </button>
          ))}
        </div>
        <div className="mt-5 flex flex-col gap-2">
          <Button
            type="button"
            className="h-11 w-full text-sm"
            onClick={() => {
              onOpenChange(false);
              onUnlock(hours);
            }}
            data-testid="unlock-remote-control-confirm"
          >
            <Trans>Unlock</Trans>
          </Button>
          <Button
            type="button"
            variant="outline"
            className="h-11 w-full text-sm"
            onClick={() => onOpenChange(false)}
            data-testid="unlock-remote-control-cancel"
          >
            <Trans>Cancel</Trans>
          </Button>
        </div>
      </SheetContent>
    </Sheet>
  );
}

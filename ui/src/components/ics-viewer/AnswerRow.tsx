import { useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { Check, Loader2 } from 'lucide-react';
import type { InviteAnswer } from '@sdk';
import type { Shown } from '@src/components/errors/app-error';
import { ErrorChip } from '@src/components/errors/ErrorChip';
import { Button } from '@src/components/ui/button';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@src/components/ui/dropdown-menu';
import { errorMessage } from '@src/lib/error-message';

/** "Going? Yes / No / Maybe" under an event card, the given answer marked. `onAnswer` sends one; what it throws is
 *  said below the buttons. On one of a repeating meeting's events (`repeats`) each answer asks which it is for:
 *  this event, or all of them. One its calendar did not take (`held`) stands in place of the buttons: its error, or
 *  nothing to press while it is on its way. */
export function AnswerRow({
  answer,
  onAnswer,
  mobile,
  repeats,
  held,
}: {
  mobile?: boolean;
  held?: { problem?: Shown } | null;
  repeats?: boolean;
  /** The answer given; anything else marks none. */
  answer: string;
  onAnswer: (answer: InviteAnswer, wholeSeries: boolean) => Promise<void>;
}) {
  const { t } = useLingui();
  const [sending, setSending] = useState<InviteAnswer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const answers: { value: InviteAnswer; label: string }[] = [
    { value: 'accepted', label: mobile ? t`Accept invitation` : t`Yes` },
    { value: 'declined', label: t`No` },
    { value: 'tentative', label: t`Maybe` },
  ];
  const send = async (value: InviteAnswer, wholeSeries = false) => {
    setSending(value);
    setError(null);
    try {
      await onAnswer(value, wholeSeries);
    } catch (err) {
      setError(errorMessage(err, String(err)));
    } finally {
      setSending(null);
    }
  };
  if (held)
    return (
      <div className="mt-2 flex items-center gap-2" role="group" aria-label={t`Your answer`} data-testid="calendar-invite-held">
        <span className="text-xs text-muted-foreground">
          <Trans>Going?</Trans>
        </span>
        {held.problem ? (
          <ErrorChip shown={held.problem} />
        ) : (
          <Loader2 className="size-3.5 animate-spin text-muted-foreground" aria-label={t`Your answer is on its way`} />
        )}
      </div>
    );
  return (
    <>
      <div className={mobile ? 'mt-4 grid grid-cols-2 gap-2' : 'mt-2 flex items-center gap-2'} role="group" aria-label={t`Your answer`}>
        {!mobile && <span className="text-xs text-muted-foreground">
          <Trans>Going?</Trans>
        </span>}
        {answers.map(({ value, label }) => {
          const button = (
            <Button
              key={value}
              size="sm"
              className={mobile && value === 'accepted' ? 'col-span-2' : undefined}
              variant={answer === value || (mobile && answer === 'needs-action' && value === 'accepted') ? 'default' : 'outline'}
              aria-pressed={answer === value}
              // The answer given can still be given for all of a repeating meeting's events.
              disabled={sending !== null || (mobile && answer === value && !repeats)}
              onClick={repeats ? undefined : () => void send(value)}
              data-testid={`calendar-invite-${value}`}
            >
              {sending === value ? <Loader2 className="animate-spin" /> : answer === value && <Check />}
              {mobile && value === 'accepted' && answer === value ? t`Accepted` : label}
            </Button>
          );
          if (!repeats) return button;
          return (
            <DropdownMenu key={value}>
              <DropdownMenuTrigger asChild>{button}</DropdownMenuTrigger>
              <DropdownMenuContent align="start">
                <DropdownMenuItem onSelect={() => void send(value)} data-testid={`calendar-invite-${value}-one`}>
                  <Trans>This event</Trans>
                </DropdownMenuItem>
                <DropdownMenuItem onSelect={() => void send(value, true)} data-testid={`calendar-invite-${value}-all`}>
                  <Trans>All events</Trans>
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          );
        })}
      </div>
      {error && (
        <p
          className="mt-2 rounded-md border border-destructive bg-destructive/10 p-2 text-xs text-foreground"
          role="alert"
          data-testid="calendar-invite-error"
        >
          {error}
        </p>
      )}
    </>
  );
}

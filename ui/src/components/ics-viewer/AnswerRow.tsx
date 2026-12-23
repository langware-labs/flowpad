import { useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { Check, Loader2 } from 'lucide-react';
import type { InviteAnswer } from '@sdk';
import { Button } from '@src/components/ui/button';
import { errorMessage } from '@src/lib/error-message';

/** "Going? Yes / No / Maybe" under an event card, the given answer marked. `onAnswer` sends one; what it throws is
 *  said below the buttons. */
export function AnswerRow({
  answer,
  onAnswer,
  mobile,
}: {
  mobile?: boolean;
  /** The answer given; anything else marks none. */
  answer: string;
  onAnswer: (answer: InviteAnswer) => Promise<void>;
}) {
  const { t } = useLingui();
  const [sending, setSending] = useState<InviteAnswer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const answers: { value: InviteAnswer; label: string }[] = [
    { value: 'accepted', label: mobile ? t`Accept invitation` : t`Yes` },
    { value: 'declined', label: t`No` },
    { value: 'tentative', label: t`Maybe` },
  ];
  const send = async (value: InviteAnswer) => {
    setSending(value);
    setError(null);
    try {
      await onAnswer(value);
    } catch (err) {
      setError(errorMessage(err, String(err)));
    } finally {
      setSending(null);
    }
  };
  return (
    <>
      <div className={mobile ? 'mt-4 grid grid-cols-2 gap-2' : 'mt-2 flex items-center gap-2'} role="group" aria-label={t`Your answer`}>
        {!mobile && <span className="text-xs text-muted-foreground">
          <Trans>Going?</Trans>
        </span>}
        {answers.map(({ value, label }) => (
          <Button
            key={value}
            size="sm"
            className={mobile && value === 'accepted' ? 'col-span-2' : undefined}
            variant={answer === value || (mobile && answer === 'needs-action' && value === 'accepted') ? 'default' : 'outline'}
            aria-pressed={answer === value}
            disabled={sending !== null || (mobile && answer === value)}
            onClick={() => void send(value)}
            data-testid={`calendar-invite-${value}`}
          >
            {sending === value ? <Loader2 className="animate-spin" /> : answer === value && <Check />}
            {mobile && value === 'accepted' && answer === value ? t`Accepted` : label}
          </Button>
        ))}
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

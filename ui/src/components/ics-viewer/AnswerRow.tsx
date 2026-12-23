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
}: {
  /** The answer given; anything else marks none. */
  answer: string;
  onAnswer: (answer: InviteAnswer) => Promise<void>;
}) {
  const { t } = useLingui();
  const [sending, setSending] = useState<InviteAnswer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const answers: { value: InviteAnswer; label: string }[] = [
    { value: 'accepted', label: t`Yes` },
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
      <div className="mt-2 flex items-center gap-2" role="group" aria-label={t`Your answer`}>
        <span className="text-xs text-muted-foreground">
          <Trans>Going?</Trans>
        </span>
        {answers.map(({ value, label }) => (
          <Button
            key={value}
            size="sm"
            variant={answer === value ? 'default' : 'outline'}
            aria-pressed={answer === value}
            disabled={sending !== null}
            onClick={() => void send(value)}
            data-testid={`calendar-invite-${value}`}
          >
            {sending === value ? <Loader2 className="animate-spin" /> : answer === value && <Check />}
            {label}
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

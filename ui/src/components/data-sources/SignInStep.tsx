import { useCallback, useEffect, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { DataSource, type SignInQuestion } from '@sdk';
import { AskChoiceBlock } from '@src/components/ask/AskChoiceBlock';
import { AskGuide } from '@src/components/ask/AskGuide';
import { errorMessage } from '@src/lib/error-message';

/**
 * What a way to connect signs in with, asked before its form: the form's lists (channels, people) are read with it.
 * Held already → straight on. What the provider refuses is asked again here, with its own words.
 */
export function SignInStep({
  provider,
  offer,
  owner,
  onDone,
}: {
  provider: string;
  /** The way picked (`DriverOffer.key`). */
  offer: string;
  /** Whose the source will be: an agent's sign-in is kept in its project. */
  owner: string | null;
  onDone: () => void;
}) {
  const { t } = useLingui();
  const [question, setQuestion] = useState<SignInQuestion | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');

  const ask = useCallback(
    async (answer = '') => {
      setBusy(true);
      setProblem('');
      try {
        const next = await DataSource.signIn(provider, offer, owner, answer);
        if (!next.ways.length) return onDone();
        setQuestion(next);
        setProblem(next.refused || (answer ? t`The sign-in did not finish.` : ''));
      } catch (e) {
        setProblem(errorMessage(e, String(e)));
      } finally {
        setBusy(false);
      }
    },
    [provider, offer, owner, onDone, t],
  );
  useEffect(() => {
    void ask();
    // Once per way picked: `ask` is rebuilt with the dialog's every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [provider, offer, owner]);

  return (
    <div className="flex flex-col gap-4" data-testid="ds-sign-in">
      {!question && busy && (
        <p className="text-sm text-muted-foreground">
          <Trans>Loading…</Trans>
        </p>
      )}
      {question && <AskChoiceBlock choices={question.ways} busy={busy} onAnswer={(value) => void ask(value)} />}
      {problem && (
        <p className="text-sm text-destructive" role="alert" data-testid="ds-sign-in-problem">
          {problem}
        </p>
      )}
      <AskGuide guide={question?.guide} />
    </div>
  );
}

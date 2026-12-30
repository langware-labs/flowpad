import { Trans } from '@lingui/react/macro';
import { Button } from '@src/components/ui/button';
import { useReadLongEnough } from '@src/components/conversation-app/focused-for';
import { type ReactNode, useState } from 'react';

type Answer = () => void | Promise<unknown>;

/**
 * THE question a page's permission is asked with, in the page's own place: a file a link named (`PageAllowGate`) and
 * a page on another port (`PageAccessCard`). A yes counts once the card was on screen for a moment, so a press meant
 * for something else is none.
 */
export function PageAllowCard({
  title,
  children,
  onAllow,
  onAlways,
  always,
  onDeny,
}: {
  title: ReactNode;
  /** What a yes gives away, and for how long. */
  children: ReactNode;
  onAllow: Answer;
  onAlways?: Answer;
  /** What an Always is said to, when it is more than this page. */
  always?: ReactNode;
  onDeny?: Answer;
}) {
  const ready = useReadLongEnough();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const take = async (give: Answer) => {
    setBusy(true);
    setFailed(false);
    try {
      await give();
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  };
  const answer = (give: Answer) => () => void take(give);
  return (
    <div className="flex h-full items-center justify-center p-6" data-testid="page-allow-card">
      <div className="max-w-md space-y-3 rounded-lg border bg-card p-5 text-card-foreground shadow-sm">
        <h2 className="text-base font-semibold [overflow-wrap:anywhere]" data-testid="page-allow-title">
          {title}
        </h2>
        <div className="space-y-2 text-sm text-muted-foreground">{children}</div>
        {failed && (
          <p className="rounded-md border border-destructive bg-destructive/10 px-3 py-2 text-xs" role="alert">
            <Trans>Flowpad did not take your answer. Try again.</Trans>
          </p>
        )}
        <div className="flex flex-wrap gap-2">
          <Button disabled={!ready || busy} onClick={answer(onAllow)} data-testid="page-allow-accept">
            <Trans>Allow</Trans>
          </Button>
          {onAlways && (
            <Button
              variant="outline"
              disabled={!ready || busy}
              onClick={answer(onAlways)}
              data-testid="page-allow-always"
            >
              {always ?? <Trans>Always allow this page</Trans>}
            </Button>
          )}
          {onDeny && (
            <Button variant="ghost" disabled={busy} onClick={answer(onDeny)} data-testid="page-allow-deny">
              <Trans>Don’t allow</Trans>
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}

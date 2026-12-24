import { Trans } from '@lingui/react/macro';
import { Loader2 } from 'lucide-react';

/** What a person sees while the hub makes, or wakes, the machine of their own that a link leads to. */
export function OpeningSandbox({ name, testId }: { name: string; testId: string }) {
  return (
    <div className="flex flex-col items-center gap-3 text-center" data-testid={testId}>
      <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
      <p className="text-sm font-medium">
        {name ? <Trans>Opening {name}…</Trans> : <Trans>Opening your sandbox…</Trans>}
      </p>
      <p className="text-xs text-muted-foreground">
        <Trans>A sandbox of your own, ready in about a minute.</Trans>
      </p>
    </div>
  );
}

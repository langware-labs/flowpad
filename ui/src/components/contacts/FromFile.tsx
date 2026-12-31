import { Trans } from '@lingui/react/macro';
import { FileText } from 'lucide-react';

/** Who wrote a message that was opened from a file: the file. The name in it is only what it says. `dotted`: on one
 *  line with other text, as in a list. */
export function FromFile({ says, dotted = false }: { says?: string | null; dotted?: boolean }) {
  const claimed = says?.trim();
  return (
    <span className="inline-flex min-w-0 max-w-full items-center gap-1.5" data-testid="from-a-file">
      <FileText className="size-3.5 shrink-0 text-muted-foreground" aria-hidden />
      <span className="shrink-0">
        <Trans>From a file</Trans>
      </span>
      {claimed && (
        <span title={claimed} className={`truncate font-normal text-muted-foreground ${dotted ? '' : 'text-xs'}`}>
          {dotted && '· '}
          <Trans>says {claimed}</Trans>
        </span>
      )}
    </span>
  );
}

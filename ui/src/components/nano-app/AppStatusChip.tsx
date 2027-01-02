import { useLingui } from '@lingui/react/macro';
import { Badge } from '@src/components/ui/badge';
import { cn } from '@src/lib/utils';

/** A square chip that holds a word: how it ended here, what an automation does in `AutomationPrefix`. */
export const WORD_CHIP =
  'gap-0.5 rounded border py-0 align-middle min-h-5 border-border bg-muted px-1.5 text-[10px] font-semibold';

// The tones the automation result card uses for the same words (`automation-result-viewer/viewer.js`).
const TONE: Record<string, string> = {
  done: 'border-green-500/50 bg-green-500/15',
  expired: 'border-yellow-500/50 bg-yellow-500/15',
  needs_review: 'border-yellow-500/50 bg-yellow-500/15',
  failed: 'border-red-500/60 bg-red-500/15',
  missed: 'border-amber-500/60 bg-amber-500/15',
};

/** How a run or an app message's work stands (`AutomationResultStatus`), in a word; '' for no status. */
export function useOutcomeWords(): Record<string, string> {
  const { t } = useLingui();
  return {
    done: t`Done`,
    expired: t`Expired`,
    cancelled: t`Cancelled`,
    needs_review: t`Needs review`,
    failed: t`Failed`,
    missed: t`Missed`,
  };
}

/** The same as a chip; nothing for no status. */
export function AppStatusChip({ status, className }: { status?: string | null; className?: string }) {
  const words = useOutcomeWords();
  if (!status) return null;
  return (
    <Badge
      variant="outline"
      data-testid="app-status-chip"
      data-status={status}
      className={cn(WORD_CHIP, TONE[status], className)}
    >
      {words[status] ?? status}
    </Badge>
  );
}

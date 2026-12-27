import { Plural, Trans } from '@lingui/react/macro';
import { ChevronDown, ChevronRight } from 'lucide-react';

/** Messages the conversation's app shows beside the chat, as one line where they are. A press opens them in place. */
export function FoldedLine({ count, open, onToggle }: { count: number; open: boolean; onToggle: () => void }) {
  const Chevron = open ? ChevronDown : ChevronRight;
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-expanded={open}
      data-testid="folded-messages"
      className="flex items-center gap-1 self-start rounded px-1 text-xs text-muted-foreground hover:text-foreground"
    >
      <Chevron className="h-3 w-3 rtl:-scale-x-100" />
      <Trans>
        <Plural value={count} one="# message" other="# messages" /> · in the panel
      </Trans>
    </button>
  );
}

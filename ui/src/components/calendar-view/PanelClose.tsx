import { X } from 'lucide-react';
import { useLingui } from '@lingui/react/macro';

/** Closes the card beside the calendar. */
export function PanelClose({ onClose }: { onClose: () => void }) {
  const { t } = useLingui();
  return (
    <button
      type="button"
      onClick={onClose}
      title={t`Close`}
      aria-label={t`Close`}
      className="grid size-6 shrink-0 place-items-center rounded text-muted-foreground hover:bg-accent hover:text-foreground"
      data-testid="calendar-entry-close"
    >
      <X className="size-4" />
    </button>
  );
}

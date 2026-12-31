import { Play } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { isWorking, type AgenticProcess } from '@sdk';
import { ProcessStatusIndicator } from '@src/components/agentic-progress/shared/status-indicator';
import { openAgenticProcess } from '@src/navigation/agentic-process-open';
import { useNavigationActions } from '@src/navigation/useDockNavigation';
import { cn } from '@src/lib/utils';

const SIZE = {
  /** Inside a list row's text line. */
  row: { button: 'me-1 h-[18px] gap-1 px-1 align-middle text-[10px] leading-tight', icon: 'size-2.5' },
  /** A menu row's end. */
  menu: { button: 'h-6 shrink-0 gap-1 px-1.5 text-[11px]', icon: 'size-3' },
};

/**
 * The session an automation started, as one button: where it stands, and "Open". The tag menu and a Stream
 * Inbox row show a run with it; it opens the session the way the footer's process list does.
 */
export function RunSessionButton({
  process,
  size,
  testId,
}: {
  process: AgenticProcess;
  size: keyof typeof SIZE;
  testId: string;
}) {
  const { t } = useLingui();
  // Click-only: no re-render on route changes.
  const navigation = useNavigationActions();
  const status = String(process.status ?? '');
  return (
    <button
      type="button"
      onClick={(e) => {
        e.stopPropagation();
        void openAgenticProcess(process.id, navigation);
      }}
      title={process.name ? t`Open the session: ${process.name}` : t`Open the session`}
      data-testid={testId}
      data-status={status}
      className={cn(
        'inline-flex items-center rounded border border-border font-medium text-foreground transition-colors hover:bg-muted',
        SIZE[size].button,
      )}
    >
      <ProcessStatusIndicator process={process} size="sm" showLabel={isWorking(status)} />
      <Play className={cn('shrink-0 text-orange-500', SIZE[size].icon)} />
      <Trans>Open</Trans>
    </button>
  );
}

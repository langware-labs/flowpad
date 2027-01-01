import { Select, SelectContent, SelectItem, SelectTrigger } from '@src/components/ui/select';
import { cn } from '@src/lib/utils';
import { LAUNCHABLE_WORKERS, normalizeWorkerType, type WorkerType } from './worker-types';
import { useHarnessAvailability } from './harness-availability';
import { OpenerWarningBadge } from '@src/components/terminal/openers/OpenerWarningBadge';
import { workerLabel } from '@src/components/lens-viewer/shared/transcript-features/transcript-utils';
import { providerMetaFor } from '@src/tabs/provider-meta';
import { useLingui } from '@lingui/react/macro';

export interface WorkerTypeSelectProps {
  value: string | null | undefined;
  onChange: (value: WorkerType) => void | Promise<void>;
  disabled?: boolean;
  className?: string;
  triggerClassName?: string;
  testId?: string;
  /** The agent this session runs enforces its worker: shown, not changeable. */
  setByAgent?: boolean;
}

/**
 * Shared worker selector used by Vibe settings and transcript recovery notices.
 *
 * A harness that failed its capability check is rendered exactly as the "+"
 * new-tab menu renders it — the vendor icon carrying an `OpenerWarningBadge`,
 * the check's own message in the row's tooltip — and picking it routes to the
 * Capabilities view instead of switching. Moving a chat onto a harness that
 * isn't installed used to succeed here and fail much later, at process
 * creation, by which point the user was on another page (FLOWPAD-1976).
 */
export function WorkerTypeSelect({
  value,
  onChange,
  disabled = false,
  className,
  triggerClassName,
  testId = 'vibe-worker-select',
  setByAgent = false,
}: WorkerTypeSelectProps) {
  const { t } = useLingui();
  const { warnings } = useHarnessAvailability();
  const selected = normalizeWorkerType(value);
  const { Icon: SelectedIcon, iconClassName: selectedTint } = providerMetaFor(selected);

  // A warned harness stays pickable: its launch is refused with the launch-failure card, which installs it.
  const handleValueChange = (next: string) => {
    const worker = normalizeWorkerType(next);
    void onChange(worker);
  };

  return (
    <Select value={selected} onValueChange={handleValueChange} disabled={disabled || setByAgent}>
      <SelectTrigger
        aria-label={t`Worker`}
        title={setByAgent ? t`Set by the agent` : workerLabel(selected)}
        data-testid={testId}
        className={cn(
          'h-7 w-auto min-w-[146px] shrink-0 rounded-md border-input bg-background px-2 text-xs shadow-none',
          triggerClassName,
          className,
        )}
      >
        <div className="flex min-w-0 items-center gap-1.5">
          <span className="text-muted-foreground">{t`Worker`}:</span>
          <SelectedIcon className={cn('h-3.5 w-3.5 shrink-0', selectedTint)} />
          <span className="truncate">{workerLabel(selected)}</span>
        </div>
      </SelectTrigger>
      <SelectContent align="start" className="min-w-[7.75rem]">
        {LAUNCHABLE_WORKERS.map((worker) => {
          const { Icon, iconClassName } = providerMetaFor(worker);
          const warning = warnings[worker];
          return (
            <SelectItem
              key={worker}
              value={worker}
              data-testid={`vibe-worker-option-${worker}`}
              data-warning={warning ? 'true' : undefined}
              title={warning ?? undefined}
              className="py-1 text-xs"
            >
              <span className="flex items-center gap-1.5">
                <span className="relative inline-flex">
                  <Icon className={cn('h-3.5 w-3.5 shrink-0', iconClassName)} />
                  {warning && <OpenerWarningBadge id={worker} />}
                </span>
                {workerLabel(worker)}
              </span>
            </SelectItem>
          );
        })}
      </SelectContent>
    </Select>
  );
}

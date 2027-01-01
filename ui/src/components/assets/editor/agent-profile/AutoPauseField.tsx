import { Trans, useLingui } from '@lingui/react/macro';
import { Label } from '@src/components/ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@src/components/ui/select';

/** The idle windows offered; 15 minutes is the default. */
const IDLE_CHOICES = [300, 900, 1800, 3600] as const;
export const DEFAULT_IDLE_SECONDS = 900;

/** How long an hourly machine waits idle before it pauses: fixed when the machine is created. */
export function AutoPauseField({ value, onChange }: { value: number; onChange: (seconds: number) => void }) {
  const { t } = useLingui();
  return (
    <div className="flex items-center gap-3">
      <Label htmlFor="new-deployment-idle" className="w-20 text-xs text-muted-foreground">
        <Trans>Auto-pause</Trans>
      </Label>
      <Select value={String(value)} onValueChange={(next) => onChange(Number(next))}>
        <SelectTrigger id="new-deployment-idle" className="h-8 w-44 text-xs" data-testid="new-deployment-idle">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {IDLE_CHOICES.map((seconds) => (
            <SelectItem key={seconds} value={String(seconds)} className="text-xs">
              {t`After ${seconds / 60} min idle`}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
}

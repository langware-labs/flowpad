import type { LucideIcon } from 'lucide-react';
import { ArrowDownLeft, ArrowUpRight } from 'lucide-react';
import { useLingui } from '@lingui/react/macro';
import { cn } from '@src/lib/utils';
import type { MessageDirection } from './message-direction';

/** Which way a link points from where the user stands: `in` came to them (green), `out` went from them (blue). */
export type MarkerTone = 'in' | 'out';

const TONE: Record<MarkerTone, string> = {
  in: 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-300',
  out: 'bg-sky-500/10 text-sky-700 dark:text-sky-300',
};

/** A list row's marker: a tinted disc with a heavier glyph. The shape says the direction, the tint
 *  repeats it, and `label` says it in words on hover — never colour alone. */
export function DirectionMarker({
  icon: Icon,
  tone,
  label,
  iconClassName,
}: {
  icon: LucideIcon;
  tone: MarkerTone;
  label: string;
  iconClassName?: string;
}) {
  return (
    <span
      title={label}
      aria-label={label}
      data-marker={label}
      className={cn('inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full', TONE[tone])}
    >
      <Icon className={cn('h-3.5 w-3.5', iconClassName)} strokeWidth={2.5} />
    </span>
  );
}

/** A message's marker: received (down-left, green) or sent (up-right, blue). Nothing while unknown. */
export function MessageDirectionMarker({ direction }: { direction: MessageDirection | null }) {
  const { t } = useLingui();
  if (!direction) return <span className="h-5 w-5 shrink-0" />;
  return direction === 'sent' ? (
    <DirectionMarker icon={ArrowUpRight} tone="out" label={t`Sent`} />
  ) : (
    <DirectionMarker icon={ArrowDownLeft} tone="in" label={t`Received`} />
  );
}

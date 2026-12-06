import { useState } from 'react';
import { Check } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { cn } from '@src/lib/utils';

// A label, not a control: tinted and outlined, so it never reads as something to press.
const YELLOW =
  'inline-flex shrink-0 cursor-default items-center whitespace-nowrap rounded-full border border-yellow-400/50 bg-yellow-400/10 font-medium text-yellow-600 dark:text-yellow-400';

/** A trusted contact's mark: the green check, wherever a person is listed. */
export function TrustedCheck({ className }: { className?: string }) {
  const { t } = useLingui();
  return (
    <Check
      className={cn('inline size-3.5 shrink-0 text-emerald-500', className)}
      strokeWidth={3}
      aria-label={t`Trusted`}
      data-testid="trusted-check"
    />
  );
}

/** "untrusted", a yellow chip: automations do not run on this person's messages. With `onTrust`,
 *  hovering the chip turns it into the green Trust button. */
export function UntrustedBadge({
  count,
  className,
  onTrust,
}: {
  count?: number;
  className?: string;
  onTrust?: () => Promise<void>;
}) {
  const { t } = useLingui();
  if (onTrust) {
    return (
      <span className={cn('group/untrusted relative inline-flex shrink-0', className)}>
        <UntrustedBadge count={count} className="group-hover/untrusted:invisible" />
        <TrustButton
          onTrust={onTrust}
          className="absolute inset-0 hidden justify-center group-hover/untrusted:inline-flex"
        />
      </span>
    );
  }
  return (
    <span
      className={cn(YELLOW, count == null ? 'px-1.5 text-[10px]' : 'px-2 py-0.5 text-xs', className)}
      title={
        count == null ? t`Not trusted: automations are blocked` : t`Automations are blocked: ${count} untrusted senders`
      }
      data-testid="untrusted-badge"
    >
      {count == null ? <Trans>untrusted</Trans> : <Trans>{count} untrusted</Trans>}
    </span>
  );
}

/** "Automation blocked", the label over a held message's Run once / Run always. */
export function AutomationBlockedLabel() {
  return (
    <span className={cn(YELLOW, 'px-1 text-[10px]')} data-testid="automation-blocked">
      <Trans>Automation blocked</Trans>
    </span>
  );
}

/** The green "Trust": beside an untrusted person, or over an untrusted chip on hover. */
export function TrustButton({ onTrust, className }: { onTrust: () => Promise<void>; className?: string }) {
  const { t } = useLingui();
  const [busy, setBusy] = useState(false);
  return (
    <button
      type="button"
      className={cn(
        'inline-flex shrink-0 items-center rounded bg-emerald-600 px-1.5 text-[10px] font-semibold text-white hover:bg-emerald-500 disabled:opacity-50',
        className,
      )}
      title={t`Automations run only on trusted contacts`}
      disabled={busy}
      data-testid="trust-button"
      onClick={(e) => {
        // Inside a list row: pressing Trust is not opening the row.
        e.stopPropagation();
        e.preventDefault();
        setBusy(true);
        void onTrust().finally(() => setBusy(false));
      }}
    >
      <Trans>Trust</Trans>
    </button>
  );
}
